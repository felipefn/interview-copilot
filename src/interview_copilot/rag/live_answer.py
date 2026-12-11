"""Prepare and stream profile-specific answers from a live transcript snapshot."""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncGenerator, Callable, Iterator, Sequence
from contextlib import ExitStack, aclosing, closing, contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter

from ..adaptive_question import AnswerStyle, QuestionPlan, understand_question
from ..config import Settings
from ..llm.client import LLMClient, LLMError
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
from .answer import (
    AnswerRetrieval,
    PreparedAnswerPrompt,
    _display,
    answer_strategy,
    load_professional_inputs,
    pack_answer_prompt,
)
from .answer_prompt import CitationStream
from .embeddings import EmbeddingError
from .inspection import GenerationInspection, observe
from .professional import CandidateProfile, retrieve_professional
from .profiles import InterviewProfile, load_profiles
from .retrieval import DEFAULT_TOP_K
from .search import ingest_technical_knowledge, open_retrieval_session
from .token_count import DEFAULT_ESTIMATE_BYTES_PER_TOKEN, TokenRuntime, token_runtime

LIVE_TECHNICAL_BUDGET = 1500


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


class LiveAnswerSession:
    def __init__(
        self, settings: Settings, profile: InterviewProfile, runtime: TokenRuntime,
        technical: Callable[[str], AnswerRetrieval] | None, *, candidate: CandidateProfile | None = None,
        job_description: str = "", top_k: int = DEFAULT_TOP_K, vocabulary: TechnicalVocabulary | None = None,
        style: AnswerStyle = AnswerStyle.NATURAL,
    ) -> None:
        self.settings = settings
        self.profile = profile
        self.runtime = runtime
        self._technical = technical
        self._candidate = candidate
        self._job_description = job_description
        self._top_k = top_k
        self._vocabulary = vocabulary
        self._style = style

    def prepare(
        self, snapshot: Sequence[TranscriptionEvent], *, inspector: GenerationInspection | None = None,
    ) -> PreparedLiveAnswer:
        with observe(inspector):
            return self._prepare(snapshot, inspector)

    def _prepare(
        self, snapshot: Sequence[TranscriptionEvent], inspector: GenerationInspection | None,
    ) -> PreparedLiveAnswer:
        question, history = select_live_question(snapshot)
        original = question
        started = perf_counter()
        interpretation = history_interpretation = None
        earlier = tuple(message["content"] for message in history)
        if self._vocabulary is not None:
            interpretation = self._vocabulary.interpret(question, earlier)
            question = interpretation.interpreted
        plan = understand_question(question)
        question = plan.question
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
        technical_ms = professional_ms = None
        if self._technical is None:
            retrieval = evidence = AnswerRetrieval("disabled")
        else:
            started = perf_counter()
            retrieval = self._retrieve(plan, follow_up, inspector)
            evidence = replace(retrieval, hits=select_evidence(
                retrieval.hits, plan, top_k=self._top_k, follow_up=follow_up,
            ))
            technical_ms = (perf_counter() - started) * 1000
        professional_records = None
        professional_query = None
        if self._candidate is not None:
            professional_query = question
            started = perf_counter()
            professional_records = retrieve_professional(self._candidate, question, self.profile.id, self._job_description)
            if not professional_records and follow_up is not None:
                professional_query = follow_up
                professional_records = retrieve_professional(
                    self._candidate, follow_up, self.profile.id, self._job_description,
                )
            professional_ms = (perf_counter() - started) * 1000

        started = perf_counter()
        prompt = pack_answer_prompt(
            question, self.profile, evidence, self.runtime, budget=LIVE_TECHNICAL_BUDGET,
            reserve=self.settings.max_tokens, no_rag=self._technical is None, history=history,
            professional_records=professional_records,
            live_instructions=plan if self._style is AnswerStyle.NATURAL else plan.instructions(
                self._style, has_professional_evidence=bool(professional_records)),
        )
        context_ms = (perf_counter() - started) * 1000
        if inspector is not None:
            inspector.question.update(
                original=original, interpreted=question, normalized_before_planning=interpretation.interpreted if interpretation else None,
                corrections=[asdict(item) for item in interpretation.corrections] if interpretation else None,
                intents=[asdict(item) for item in plan.intents], related=plan.related, personal=plan.personal,
                asks_about_experience=plan.asks_about_experience,
            )
            inspector.latencies.update(question_understanding=understanding_ms, technical_retrieval=technical_ms,
                                       professional_retrieval=professional_ms, context_builder=context_ms)
            inspector.record_prompt(prompt, retrieval, evidence,
                                    requested=inspector.requested_strategy, professional_query=professional_query)
        return PreparedLiveAnswer(
            question, retrieval, prompt, technical_ms, professional_ms, context_ms,
            interpretation, history_interpretation, understanding_ms, tuple(intent.kind for intent in plan.intents),
        )

    def _retrieve(
        self, plan: QuestionPlan, follow_up: str | None, inspector: GenerationInspection | None,
    ) -> AnswerRetrieval:
        assert self._technical is not None
        try:
            primary = self._technical(plan.question)
        except (EmbeddingError, OSError, sqlite3.Error) as error:
            primary = AnswerRetrieval("unavailable", fallback_reason=str(error))
        if inspector is not None:
            inspector.record_query(plan.question, primary)
        if primary.strategy == "unavailable":
            return primary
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
            for hit in secondary.hits:
                results.setdefault(hit.chunk.id, hit)
        return AnswerRetrieval(primary.strategy, tuple(results.values()), reason)


@contextmanager
def open_live_answer_session(
    root: Path, settings: Settings, *, profile: str, strategy: str | None, top_k: int, no_rag: bool,
    candidate_path: Path | None, job_path: Path | None,
    vocabulary_dir: Path = DEFAULT_VOCABULARY, normalize: bool = True,
    style: AnswerStyle = AnswerStyle.NATURAL,
) -> Iterator[LiveAnswerSession]:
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
                    corpus, profile=profile, strategy=answer_strategy(profile, strategy), settings=settings,
                ))

                def technical(query: str) -> AnswerRetrieval:
                    return session.search(query, top_k=top_k)

        with closing(LLMClient(settings)) as client:
            settings = replace(settings, model=client.warm_model())
        runtime = stack.enter_context(token_runtime(
            settings, window_cap=None, estimate_bytes_per_token=DEFAULT_ESTIMATE_BYTES_PER_TOKEN,
        ))
        yield LiveAnswerSession(replace(settings, model=runtime.model_id), selected_profile, runtime, technical,
                                candidate=candidate, job_description=job_description, top_k=top_k, vocabulary=vocabulary,
                                style=style)


@dataclass(frozen=True, slots=True)
class LiveAnswerTiming:
    first_visible_ms: float
    generation_ms: float
    end_to_end_ms: float
    cited_source_ids: tuple[str, ...] = ()


async def stream_live_answer(
    prepared: PreparedLiveAnswer, client: LLMClient, triggered_at: float, report: Callable[[str], None] | None,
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
    citations = CitationStream() if entries else None
    metrics = StreamMetrics(inspector=inspector)
    first_visible = final_ms = None
    cited = cited_sources = ()
    try:
        async with aclosing(client.astream_messages(prepared.prompt.messages, metrics)) as stream:
            async for piece in stream:
                if inspector is not None:
                    inspector.raw.append(piece)
                visible = citations.feed(piece) if citations else piece
                if visible:
                    if visible.strip() and first_visible is None:
                        first_visible = (perf_counter() - metrics.started_at) * 1000
                    if inspector is not None:
                        inspector.visible.append(visible)
                    yield visible
        final_started = perf_counter() if inspector is not None else None
        if citations is not None:
            tail, cited = citations.finish(entry.label for entry in entries)
            if final_started is not None:
                final_ms = (perf_counter() - final_started) * 1000
            if tail:
                if tail.strip() and first_visible is None:
                    first_visible = (perf_counter() - metrics.started_at) * 1000
                if inspector is not None:
                    inspector.visible.append(tail)
                yield tail
        if first_visible is None:
            raise LLMError("LM Studio completed the stream without a spoken answer.")
        total_ms = (metrics.total * 1000) if metrics.total is not None else (perf_counter() - metrics.started_at) * 1000
        end_to_end = (perf_counter() - triggered_at) * 1000
        if on_timing is not None or inspector is not None:
            cited_sources = tuple(entry.chunk.id for entry in entries if entry.label in cited)
        if on_timing is not None:
            on_timing(LiveAnswerTiming(first_visible, total_ms, end_to_end, cited_sources))
    finally:
        if inspector is not None:
            inspector.citation_filter = citations is not None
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
