"""Prepare and stream profile-specific answers from a live transcript snapshot."""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncGenerator, Callable, Iterator, Sequence
from contextlib import ExitStack, aclosing, closing, contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import Literal

from ..adaptive_question import AnswerStyle, QuestionPlan, understand_question
from ..answer_presentation import AnswerPresentation, EnglishLevel, InterviewType, PresentedQuestion, TechnicalDepth
from ..config import Settings, is_http_loopback
from ..llm.client import LLMClient, LLMError
from ..llm.cloud import CloudSharing
from ..llm.metrics import CloudMetrics
from ..llm.anthropic_provider import AnthropicProvider
from ..llm.openai_provider import OpenAIProvider
from ..llm.prompts import Message
from ..llm.streaming import StreamMetrics
from ..question_understanding import (
    DEFAULT_VOCABULARY,
    InterpretedQuestion,
    TechnicalVocabulary,
    interpretation_lines,
    is_follow_up,
)
from ..transcription.source import TranscriptionEvent
from .adaptive import select_evidence, technical_queries
from .adaptive_selection import QueryRank, select_adaptive_evidence, technical_search_reason
from .answer import (
    AnswerRetrieval,
    PreparedAnswerPrompt,
    _display,
    answer_strategy,
    load_professional_inputs,
    pack_answer_prompt,
)
from .answer_output import AnswerOutput
from .embeddings import EmbeddingError
from .inspection import GenerationInspection, observe
from .professional import CandidateProfile
from ..question_detection import CONTEXT_REFERENCE
from .professional_grounding import ProfessionalIntent, hr_background_topic, professional_intent, profile_query
from .profiles import InterviewProfile, load_profiles
from .retrieval import DEFAULT_TOP_K
from .search import ingest_technical_knowledge, open_retrieval_session
from .token_count import DEFAULT_ESTIMATE_BYTES_PER_TOKEN, TokenRuntime, token_runtime

LIVE_TECHNICAL_BUDGET = 1500
# The previous suggested answer is shared only to resolve a follow-up such as "those projects".
RECENT_ANSWER_CHARS = 1500


def professional_chain(question: str, previous: str | None, interview_type: InterviewType) -> str | None:
    """Return the earlier professional question when this turn refers back to it."""
    if not previous or not CONTEXT_REFERENCE.search(question):
        return None
    earlier = professional_intent(understand_question(previous), interview_type)
    return previous if earlier in {ProfessionalIntent.PAST, ProfessionalIntent.BACKGROUND} else None


def _bounded_answer(text: str) -> str:
    if len(text) <= RECENT_ANSWER_CHARS:
        return text
    cut = text[:RECENT_ANSWER_CHARS]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[:end + 1] if end > 0 else cut


def select_live_question(snapshot: Sequence[TranscriptionEvent]) -> tuple[str, tuple[Message, ...]]:
    audible = tuple(event for event in snapshot if event.text.strip())
    if not audible:
        raise ValueError("Waiting for recent speech.")
    history = tuple({"role": "user", "content": event.text} for event in audible[:-1])
    return audible[-1].text, history


@dataclass(frozen=True, slots=True)
class PreparedLiveAnswer:
    question: str
    retrieval: AnswerRetrieval
    prompt: PreparedAnswerPrompt
    technical_ms: float | None
    professional_ms: float | None
    context_ms: float
    interpretation: InterpretedQuestion | None = None
    history_interpretation: InterpretedQuestion | None = None
    understanding_ms: float | None = None
    intent_kinds: tuple[str, ...] = ()
    style: AnswerStyle = AnswerStyle.NATURAL


class LiveAnswerSession:
    def __init__(
        self, settings: Settings, profile: InterviewProfile, runtime: TokenRuntime,
        technical: Callable[[str], AnswerRetrieval] | None, *, candidate: CandidateProfile | None = None,
        job_description: str = "", top_k: int = DEFAULT_TOP_K, vocabulary: TechnicalVocabulary | None = None,
        style: AnswerStyle = AnswerStyle.NATURAL,
        english_level: EnglishLevel = EnglishLevel.C1, technical_depth: TechnicalDepth = TechnicalDepth.ADAPTIVE,
        interview_type: InterviewType = InterviewType.MIXED, sharing: CloudSharing = CloudSharing(),
    ) -> None:
        self.settings = settings
        self.profile = profile
        self.runtime = runtime
        self._technical = technical
        self._candidate = candidate
        self._job_description = job_description
        self._top_k = top_k
        self._vocabulary = vocabulary
        self._sharing = sharing
        self._presentation = AnswerPresentation(style, english_level, technical_depth, interview_type)

    def prepare(
        self, snapshot: Sequence[TranscriptionEvent], *, inspector: GenerationInspection | None = None,
        policy_version: Literal[1, 2] = 2, fixed_question: str | None = None, recent_question: str | None = None,
        recent_answer: str | None = None,
    ) -> PreparedLiveAnswer:
        with observe(inspector):
            return self._prepare(snapshot, inspector, policy_version, fixed_question, recent_question, recent_answer)

    def _prepare(
        self, snapshot: Sequence[TranscriptionEvent], inspector: GenerationInspection | None,
        policy_version: Literal[1, 2], fixed_question: str | None, recent_question: str | None,
        recent_answer: str | None,
    ) -> PreparedLiveAnswer:
        cloud = self.settings.uses_cloud
        if cloud:
            self._sharing.require_question()
        question, history = select_live_question(snapshot)
        original = question
        started = perf_counter()
        interpretation = history_interpretation = None
        earlier = tuple(message["content"] for message in history)
        if fixed_question is not None:
            question = fixed_question
        elif self._vocabulary is not None:
            interpretation = self._vocabulary.interpret(question, earlier)
            question = interpretation.interpreted
        plan = understand_question(question)
        question = plan.question if fixed_question is None else fixed_question
        # Detection is local: the earlier raw turn may be used here even when it is not shared.
        chain = professional_chain(question, recent_question or (earlier[-1] if earlier else None),
                                   self._presentation.interview_type)
        if chain is not None:
            plan = understand_question(question, professional_context=chain)
        follow_up = None
        if earlier and is_follow_up(question):
            context_turn = earlier[-1]
            if self._vocabulary is not None:
                history_interpretation = self._vocabulary.interpret(context_turn, earlier[:-1])
                context_turn = history_interpretation.interpreted
                if context_turn != history_interpretation.original:
                    history = (*history[:-1], history[-1] | {"technical_interpretation": context_turn})
            follow_up = f"{question}\n{context_turn}"
        understanding_ms = (perf_counter() - started) * 1000
        technical_ms = professional_ms = search_ms = selection_ms = None
        selection = None
        technical_plan = (understand_question(question, for_technical_retrieval=True, professional_context=chain)
                          if policy_version == 2 and plan.personal else plan)
        search_reason = technical_search_reason(technical_plan, follow_up, enabled=self._technical is not None)
        if self._technical is not None and follow_up is None and hr_background_topic(plan, self._presentation.interview_type):
            search_reason = "hr_background"
        if self._technical is None:
            retrieval = evidence = AnswerRetrieval("disabled")
        elif search_reason == "hr_background" or (policy_version == 2 and search_reason != "technical_target"):
            retrieval = evidence = AnswerRetrieval("skipped")
        else:
            started = perf_counter()
            retrieval, ranks = self._retrieve(technical_plan, follow_up, inspector, record_ordinals=policy_version == 2)
            selection_started = perf_counter()
            if policy_version == 1:
                hits = select_evidence(retrieval.hits, plan, top_k=self._top_k, follow_up=follow_up)
            else:
                selection = select_adaptive_evidence(
                    retrieval.hits, technical_plan, top_k=self._top_k, follow_up=follow_up, rankings=ranks,
                )
                hits = selection.hits
            evidence = replace(retrieval, hits=hits)
            finished = perf_counter()
            technical_ms = (finished - started) * 1000
            search_ms = (selection_started - started) * 1000
            selection_ms = (finished - selection_started) * 1000
        started = perf_counter()
        professional_records, professional_query = profile_query(
            self._candidate, technical_plan, self.profile.id, self._job_description, follow_up,
            interview_type=self._presentation.interview_type,
        )
        if professional_query is not None or professional_records:
            professional_ms = (perf_counter() - started) * 1000

        started = perf_counter()
        if cloud:
            # Raw recent segments are used for local interpretation and retrieval only.
            shared = self._sharing.recent_context and recent_question and (is_follow_up(question) or chain is not None)
            history = (
                {"role": "user", "content": recent_question},
                *(({"role": "assistant", "content": _bounded_answer(recent_answer)},) if recent_answer else ()),
            ) if shared else ()
        share_technical = not cloud or self._sharing.technical_evidence
        prompt = pack_answer_prompt(
            question, self.profile, evidence, self.runtime, budget=LIVE_TECHNICAL_BUDGET,
            reserve=self.settings.max_tokens, no_rag=self._technical is None or not share_technical, history=history,
            professional_records=(professional_records if not cloud or self._sharing.professional_records else ()),
            preserve_qualifiers=policy_version == 2,
            live_instructions=PresentedQuestion(technical_plan, self._presentation),
            vacancy_used_for_ranking=bool(self._job_description and professional_query),
        )
        context_ms = (perf_counter() - started) * 1000
        if inspector is not None:
            inspector.style = self._presentation.style.value
            inspector.english_level = self._presentation.english_level.value
            inspector.technical_depth = self._presentation.technical_depth.value
            inspector.interview_type = self._presentation.interview_type.value
            inspector.question.update(
                original=original, interpreted=question, normalized_before_planning=interpretation.interpreted if interpretation else None,
                corrections=[asdict(item) for item in interpretation.corrections] if interpretation else None,
                intents=[asdict(item) for item in plan.intents], related=plan.related, personal=plan.personal,
                asks_about_experience=plan.asks_about_experience,
            )
            inspector.latencies.update(question_understanding=understanding_ms, technical_retrieval=technical_ms,
                                       technical_search=search_ms, adaptive_selection=selection_ms,
                                       professional_retrieval=professional_ms, context_builder=context_ms)
            inspector.record_prompt(prompt, retrieval, evidence, requested=inspector.requested_strategy,
                                    professional_query=professional_query, selection=selection,
                                    search_reason=search_reason if policy_version == 2 else None)
        return PreparedLiveAnswer(
            question, retrieval, prompt, technical_ms, professional_ms, context_ms,
            interpretation, history_interpretation, understanding_ms, tuple(intent.kind for intent in plan.intents),
            self._presentation.style,
        )

    def _retrieve(
        self, plan: QuestionPlan, follow_up: str | None, inspector: GenerationInspection | None,
        *, record_ordinals: bool,
    ) -> tuple[AnswerRetrieval, dict[str, list[QueryRank]]]:
        assert self._technical is not None
        rankings: dict[str, list[QueryRank]] = {}

        def record_ranks(result: AnswerRetrieval) -> None:
            for index, hit in enumerate(result.hits, 1):
                rankings.setdefault(hit.chunk.id, []).append(QueryRank(result.strategy, index))

        try:
            primary = self._technical(plan.question)
        except (EmbeddingError, OSError, sqlite3.Error) as error:
            primary = AnswerRetrieval("unavailable", fallback_reason=str(error))
        if inspector is not None:
            inspector.record_query(plan.question, primary)
        if primary.strategy == "unavailable":
            return primary, rankings
        if record_ordinals:
            record_ranks(primary)
        reason = primary.fallback_reason
        results = {hit.chunk.id: hit for hit in primary.hits}
        for query in technical_queries(plan, follow_up)[1:]:
            try:
                secondary = self._technical(query)
            except (EmbeddingError, OSError, sqlite3.Error) as error:
                reason = reason or str(error)
                if inspector is not None:
                    inspector.record_query(query, AnswerRetrieval("unavailable", fallback_reason=str(error)))
                continue
            if inspector is not None:
                inspector.record_query(query, secondary)
            reason = reason or secondary.fallback_reason
            if record_ordinals:
                record_ranks(secondary)
            for hit in secondary.hits:
                results.setdefault(hit.chunk.id, hit)
        return AnswerRetrieval(primary.strategy, tuple(results.values()), reason), rankings


@contextmanager
def open_live_answer_session(
    root: Path, settings: Settings, *, profile: str, strategy: str | None, top_k: int, no_rag: bool,
    candidate_path: Path | None, job_path: Path | None,
    vocabulary_dir: Path = DEFAULT_VOCABULARY, normalize: bool = True,
    style: AnswerStyle = AnswerStyle.NATURAL,
    english_level: EnglishLevel = EnglishLevel.C1, technical_depth: TechnicalDepth = TechnicalDepth.ADAPTIVE,
    interview_type: InterviewType = InterviewType.MIXED, sharing: CloudSharing = CloudSharing(),
) -> Iterator[LiveAnswerSession]:
    if settings.uses_cloud:
        sharing.require_question()
        if not sharing.professional_records:
            candidate_path = job_path = None
    elif not is_http_loopback(settings.generation_base_url):
        raise ValueError("Live answers require a generation endpoint on local HTTP loopback")
    retrieval_strategy = answer_strategy(profile, strategy)
    if not no_rag and retrieval_strategy in ("semantic", "hybrid") and not is_http_loopback(settings.base_url):
        raise ValueError("Live semantic retrieval requires an embeddings endpoint on local HTTP loopback")
    profiles = load_profiles(root)
    if profile not in profiles:
        raise ValueError(f"Unknown interview profile {profile!r}")
    selected_profile = profiles[profile]
    vocabulary = TechnicalVocabulary.load(vocabulary_dir, selected_profile) if normalize else None
    candidate, job_description = load_professional_inputs(settings, candidate_path, job_path)

    with ExitStack() as stack:
        technical = None
        if not no_rag:
            try:
                corpus = ingest_technical_knowledge(root, profile=profile)
            except (OSError, ValueError) as error:
                unavailable = AnswerRetrieval("unavailable", fallback_reason=str(error))

                def technical(query: str) -> AnswerRetrieval:
                    return unavailable
            else:
                session = stack.enter_context(open_retrieval_session(
                    corpus, profile=profile, strategy=retrieval_strategy, settings=settings,
                ))

                def technical(query: str) -> AnswerRetrieval:
                    return session.search(query, top_k=top_k)

        if not settings.uses_cloud:
            with closing(LLMClient(settings)) as client:
                settings = replace(settings, model=client.warm_model())
        runtime = stack.enter_context(token_runtime(
            settings, window_cap=None, estimate_bytes_per_token=DEFAULT_ESTIMATE_BYTES_PER_TOKEN,
        ))
        yield LiveAnswerSession(replace(settings, model=runtime.model_id), selected_profile, runtime, technical,
                                candidate=candidate, job_description=job_description, top_k=top_k, vocabulary=vocabulary,
                                style=style, english_level=english_level, technical_depth=technical_depth,
                                interview_type=interview_type, sharing=sharing)


@dataclass(frozen=True, slots=True)
class LiveAnswerTiming:
    first_visible_ms: float | None
    generation_ms: float | None
    end_to_end_ms: float
    cited_source_ids: tuple[str, ...] = ()
    cloud: CloudMetrics | None = None


async def stream_live_answer(
    prepared: PreparedLiveAnswer, client: LLMClient | OpenAIProvider | AnthropicProvider, triggered_at: float, report: Callable[[str], None] | None,
    *, on_timing: Callable[[LiveAnswerTiming], None] | None = None, inspector: GenerationInspection | None = None,
) -> AsyncGenerator[str, None]:
    if report is not None:
        if prepared.interpretation is not None:
            for line in interpretation_lines(prepared.interpretation):
                report(line)
        if prepared.history_interpretation is not None:
            for line in interpretation_lines(prepared.history_interpretation, label="previous turn for retrieval"):
                report(line)
        if prepared.retrieval.fallback_reason:
            reason = _display(" ".join(prepared.retrieval.fallback_reason.split()))
            report(f"[live] Technical retrieval ({prepared.retrieval.strategy}): {reason}")
        if prepared.prompt.runtime.fallback_reason:
            report(f"[live] Token counting: {prepared.prompt.runtime.counter.method}")

    technical = prepared.prompt.technical
    professional = prepared.prompt.professional
    entries = technical.entries if technical is not None else ()
    grounding = getattr(prepared.prompt, "grounding", None)
    disclosure = grounding.disclosure(grounding.style) if grounding else ""
    output = AnswerOutput(prepared.question, (entry.label for entry in entries), disclosure=disclosure,
                          spoken=getattr(prepared, "style", AnswerStyle.NATURAL) is AnswerStyle.NATURAL)
    metrics = StreamMetrics(inspector=inspector)
    if inspector is not None and isinstance(client, (OpenAIProvider, AnthropicProvider)):
        inspector.model.update(provider=client.model.provider_id, requested_model=client.model.model_id)
    first_visible = final_ms = None
    cited = cited_sources = ()
    timing_published = False
    excerpt = grounding.structured_answer() if grounding else None

    async def deltas() -> AsyncGenerator[str, None]:
        if excerpt is not None:
            yield excerpt
            return
        async with aclosing(client.astream_messages(prepared.prompt.messages, metrics)) as stream:
            async for delta in stream:
                yield delta

    try:
        async with aclosing(deltas()) as stream:
            async for piece in stream:
                if inspector is not None and excerpt is None:
                    inspector.raw.append(piece)
                visible = output.feed(piece) if excerpt is None else output.publish_excerpt(piece)
                if visible:
                    if visible.strip() and first_visible is None:
                        first_visible = (perf_counter() - metrics.started_at) * 1000
                    if inspector is not None:
                        inspector.visible.append(visible)
                    yield visible
        final_started = perf_counter() if inspector is not None else None
        tail, cited = output.finish()
        if final_started is not None:
            final_ms = (perf_counter() - final_started) * 1000
        if tail:
            if tail.strip() and first_visible is None:
                first_visible = (perf_counter() - metrics.started_at) * 1000
            if inspector is not None:
                inspector.visible.append(tail)
            yield tail
        if first_visible is None:
            raise LLMError("The provider completed the stream without a spoken answer.")
        if excerpt is not None:
            total_ms = None
        else:
            total_ms = (metrics.total * 1000) if metrics.total is not None else (perf_counter() - metrics.started_at) * 1000
        end_to_end = (perf_counter() - triggered_at) * 1000
        if on_timing is not None or inspector is not None:
            cited_sources = tuple(entry.chunk.id for entry in entries if entry.label in cited)
        if on_timing is not None:
            on_timing(LiveAnswerTiming(first_visible, total_ms, end_to_end, cited_sources, metrics.cloud))
            timing_published = True
    finally:
        output.interrupt()
        if metrics.cloud is not None:
            ended = perf_counter()
            if on_timing is not None and not timing_published:
                on_timing(LiveAnswerTiming(first_visible, metrics.total * 1000 if metrics.total is not None else None,
                                           (ended - triggered_at) * 1000, cloud=metrics.cloud))
            if report is not None:
                report(f"[OpenAI] {metrics.cloud.summary()}  first visible={_duration(first_visible)}"
                       f"  total={_duration(metrics.total * 1000 if metrics.total is not None else None)}")
        if inspector is not None:
            inspector.format_change = output.format_change
            inspector.record_grounding_output(grounding, output.disclosure_emitted)
            inspector.citation_removed = output.citation_removed
            inspector.cited = cited_sources
            inspector.record_stream(metrics, started=triggered_at, first_visible=first_visible,
                                    final_ms=final_ms, ended=perf_counter())
    if report is None:
        return
    if cited:
        sources = ", ".join(entry.chunk.title for entry in entries if entry.label in cited)
        report(f"[sources cited by model, support unverified] {_display(' '.join(sources.split()))}")
    report(
        f"[timing] technical retrieval={_duration(prepared.technical_ms)}"
        f"  professional retrieval={_duration(prepared.professional_ms)}"
        f"  context={_duration(prepared.context_ms)}  first visible={_duration(first_visible)}"
        f"  generation={_duration(total_ms)}  end-to-end={_duration(end_to_end)}"
        f"  chunks retrieved={len(prepared.retrieval.hits)}  chunks used={len(entries)}"
        f"  professional records retrieved={professional.retrieved if professional else 0}"
        f"  professional records used={professional.used if professional else 0}"
        + (f"  question understanding={_duration(prepared.understanding_ms)}" if prepared.understanding_ms is not None else "")
    )


def _duration(value: float | None) -> str:
    return f"{value:.1f} ms" if value is not None else "n/a"
