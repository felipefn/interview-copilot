"""Retrieve evidence and stream a standalone profile-specific answer."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from ..adaptive_question import AnswerStyle, QuestionPlan, understand_question
from ..answer_presentation import AnswerPresentation, PresentedQuestion
from ..config import Settings, is_http_loopback
from ..llm.client import LLMClient, LLMError
from ..llm.cloud import CloudSharing
from ..llm.cloud import cloud_provider
from ..llm.prompts import Message
from ..llm.streaming import StreamMetrics
from .answer_output import AnswerOutput
from .answer_prompt import format_answer_messages
from .context import EvidenceContext, build_context
from .embeddings import EmbeddingError
from .hybrid import HybridOptions
from .ingestion import Chunk, ingest_knowledge
from .profiles import InterviewProfile, load_profiles
from ..job_description import read_job_description
from .inspection import GenerationInspection, export_inspection, observe
from .professional import (
    CandidateProfile,
    BROAD_PROFESSIONAL_BUDGET,
    DEFAULT_PROFESSIONAL_BUDGET,
    ProfessionalContext,
    ProfessionalRecord,
    build_professional_context,
    load_candidate,
)
from .professional_grounding import (
    ProfessionalGrounding, ProfessionalIntent, admissible_records, broad_professional, hr_background_topic, prepare_grounding, professional_intent, profile_query,
)
from .retrieval import BM25Retriever
from .search import RetrievalResult as AnswerRetrieval
from .search import search_embedded, technical_corpus
from .token_count import (
    DEFAULT_ESTIMATE_BYTES_PER_TOKEN,
    EstimatedTokenCounter,
    TokenizerUnavailable,
    TokenRuntime,
    token_runtime,
)

_PROFILE_STRATEGIES = {"mobile": "bm25", "ai": "bm25", "hybrid": "hybrid"}


def answer_strategy(profile: str, override: str | None) -> str:
    return override or _PROFILE_STRATEGIES.get(profile, "bm25")


def load_professional_inputs(
    settings: Settings, candidate_path: Path | None, job_path: Path | None,
) -> tuple[CandidateProfile | None, str]:
    if candidate_path is None:
        return None, ""
    if not settings.uses_cloud and not is_http_loopback(settings.generation_base_url):
        raise ValueError("Professional context requires an LM Studio endpoint on local HTTP loopback")
    candidate = load_candidate(candidate_path)
    vacancy = read_job_description(job_path) if job_path is not None else ""
    return candidate, vacancy


@dataclass(frozen=True, slots=True)
class PreparedAnswerPrompt:
    messages: tuple[Message, Message]
    technical: EvidenceContext | None
    professional: ProfessionalContext | None
    prompt_tokens: int
    runtime: TokenRuntime
    grounding: ProfessionalGrounding | None = None


def retrieve_for_answer(
    root: Path, question: str, profile: str, strategy: str, top_k: int, settings: Settings,
) -> AnswerRetrieval:
    try:
        corpus = technical_corpus(ingest_knowledge(root, profile=profile))
    except (OSError, ValueError) as error:
        return AnswerRetrieval("unavailable", fallback_reason=str(error))
    fallback = None
    if strategy in ("semantic", "hybrid"):
        options = HybridOptions() if strategy == "hybrid" else None
        try:
            results, _ = search_embedded(corpus, question, profile, top_k, options, settings=settings)
            return AnswerRetrieval(strategy, results.hits)
        except (EmbeddingError, OSError, sqlite3.Error) as error:
            fallback = str(error)
    results = BM25Retriever(corpus.chunks).search(question, profile=profile, top_k=top_k)
    return AnswerRetrieval("bm25", results.hits, fallback)


def run_answer(
    question: str, *, profile: str, strategy: str | None, top_k: int, budget: int, no_rag: bool,
    context_window: int | None = None, estimate_bytes_per_token: float = DEFAULT_ESTIMATE_BYTES_PER_TOKEN,
    output_json: Path | None = None, settings: Settings | None = None,
    candidate_path: Path | None = None, job_path: Path | None = None,
    professional_budget: int = DEFAULT_PROFESSIONAL_BUDGET, inspect: bool = False,
    inspect_json: Path | None = None, presentation: AnswerPresentation = AnswerPresentation(),
    sharing: CloudSharing = CloudSharing(),
) -> int:
    started = perf_counter()
    if not question.strip():
        raise ValueError("Provide a nonempty interview question")
    if top_k < 1:
        raise ValueError("top-k must be positive")
    if budget < 1:
        raise ValueError("context budget must be positive")
    if professional_budget < 1:
        raise ValueError("professional budget must be positive")
    if output_json is not None and any(
        source is not None and source.resolve() == output_json.resolve() for source in (candidate_path, job_path)
    ):
        raise ValueError("Use a report path separate from the candidate and job files")
    if inspect_json is not None and (
        inspect_json.exists() or inspect_json.is_symlink() or
        any(path is not None and path.resolve() == inspect_json.resolve()
            for path in (output_json, candidate_path, job_path))
    ):
        raise ValueError("Choose a new diagnostic export path separate from other inputs and reports")
    root = Path("knowledge")
    profiles = load_profiles(root)
    if profile not in profiles:
        raise ValueError(f"Unknown interview profile {profile!r}. Available profiles: {', '.join(sorted(profiles))}")
    selected_profile = profiles[profile]
    settings = settings or Settings.from_env()
    cloud = settings.uses_cloud
    if cloud:
        sharing.require_question()
        question = understand_question(question).question
        if not no_rag and answer_strategy(profile, strategy) in ("hybrid", "semantic") and not is_http_loopback(settings.base_url):
            raise ValueError("Cloud sessions require a local HTTP embeddings endpoint")
        if not sharing.professional_records:
            candidate_path = job_path = None
    inspector = None
    if inspect or inspect_json is not None:
        if not cloud and not is_http_loopback(settings.generation_base_url):
            raise ValueError("Answer Inspector requires a local HTTP loopback endpoint")
        inspector = GenerationInspection(None, uuid4().hex, uuid4().hex, {
            "original": question, "interpreted": None, "corrections": None, "intents": None,
            "classification": None, "estimated_complexity": None,
        }, profile, presentation.style.value, settings.api_key,
        english_level=presentation.english_level.value, technical_depth=presentation.technical_depth.value,
        interview_type=presentation.interview_type.value)
        if cloud:
            inspector.model.update(provider=settings.generation_provider, requested_model=settings.model)

    candidate, vacancy = load_professional_inputs(settings, candidate_path, job_path)
    professional_started = perf_counter() if inspector is not None and candidate is not None else None
    plan = understand_question(question, for_technical_retrieval=True)
    professional_records, professional_query = profile_query(candidate, plan, profile, vacancy, interview_type=presentation.interview_type)
    professional_ms = (perf_counter() - professional_started) * 1000 if professional_started is not None else None
    requested = answer_strategy(profile, strategy)
    with observe(inspector):
        if no_rag:
            retrieval, retrieval_ms = AnswerRetrieval("disabled"), None
        elif hr_background_topic(plan, presentation.interview_type):
            retrieval, retrieval_ms = AnswerRetrieval("skipped"), None
        else:
            retrieval_started = perf_counter()
            retrieval = retrieve_for_answer(root, question, profile, requested, top_k, settings)
            retrieval_ms = (perf_counter() - retrieval_started) * 1000
            if inspector is not None:
                inspector.record_query(question, retrieval)

        prompt_started = perf_counter()
        with token_runtime(settings, window_cap=context_window, estimate_bytes_per_token=estimate_bytes_per_token) as runtime:
            packed = pack_answer_prompt(
                question, selected_profile, retrieval, runtime, budget=budget, reserve=settings.max_tokens,
                no_rag=no_rag or (cloud and not sharing.technical_evidence), professional_records=professional_records, professional_budget=professional_budget,
                estimate_bytes_per_token=estimate_bytes_per_token,
                live_instructions=PresentedQuestion(
                    plan, presentation, standalone=True),
                vacancy_used_for_ranking=bool(vacancy and professional_query),
            )
    messages, context, prompt_tokens, private_context, runtime = (
        packed.messages, packed.technical, packed.prompt_tokens, packed.professional, packed.runtime,
    )
    settings = replace(settings, model=runtime.model_id)
    prompt_ms = (perf_counter() - prompt_started) * 1000

    if inspector is not None:
        inspector.record_prompt(packed, retrieval, retrieval, requested=None if no_rag else requested,
                                professional_query=professional_query)
        inspector.latencies.update(question_understanding=None, technical_retrieval=retrieval_ms,
                                   professional_retrieval=professional_ms, context_builder=prompt_ms)

    print(f"Profile: {selected_profile.name} ({profile})")
    print(f"Model: {settings.model} | Backend: {settings.generation_provider if cloud else settings.backend}")
    actual = retrieval.strategy
    print(f"Strategy: {actual}" + (f" (requested {requested})" if not no_rag and actual != requested else ""))
    if retrieval.fallback_reason is not None:
        print(f"Retrieval fallback: {_display(retrieval.fallback_reason)}")
    _print_context_summary(context, retrieval)
    if private_context is not None:
        print(f"Professional records: {private_context.used}/{private_context.retrieved} used | "
              f"Budget: {private_context.tokens}/{private_context.budget} tokens")
    print(f"Token counting: {runtime.counter.method}")
    if runtime.fallback_reason:
        print(f"Tokenizer fallback: {runtime.fallback_reason}")
    print(f"Prompt tokens: {prompt_tokens} | Output reserved: {settings.max_tokens} | Context window: {runtime.context_window}")
    print("\nSpoken answer:", flush=True)

    disclosure = packed.grounding.disclosure(presentation.style) if packed.grounding else ""
    output = AnswerOutput(question, (entry.label for entry in context.entries) if context else (), disclosure=disclosure,
                          spoken=presentation.style is AnswerStyle.NATURAL)
    spoken: list[str] = []
    metrics = StreamMetrics(inspector=inspector)
    first_visible = final_ms = None
    cited: tuple[str, ...] = ()
    status = "failed"

    def publish(text: str) -> None:
        nonlocal first_visible
        if not text:
            return
        if first_visible is None and text.strip():
            first_visible = (perf_counter() - metrics.started_at) * 1000
        spoken.append(text)
        print(text, end="", flush=True)

    excerpt = packed.grounding.structured_answer() if packed.grounding else None
    try:
        with ExitStack() as stack:
            if excerpt is None:
                provider = (cloud_provider(settings, sharing) if cloud
                            else LLMClient(settings, context_window=runtime.context_window))
                client = stack.enter_context(closing(provider))
                stream = stack.enter_context(closing(client.stream_messages(messages, metrics)))
            else:
                stream = iter((excerpt,))
            for piece in stream:
                if inspector is not None and excerpt is None:
                    inspector.raw.append(piece)
                publish(output.feed(piece) if excerpt is None else output.publish_excerpt(piece))
            final_started = perf_counter()
            tail, cited = output.finish()
            final_ms = (perf_counter() - final_started) * 1000
            publish(tail)
        print()
        if first_visible is None:
            raise LLMError("The provider completed the stream without a spoken answer.")
        status = "completed"
    except KeyboardInterrupt:
        status = "cancelled"
        raise
    finally:
        output.interrupt()
        ended = perf_counter()
        if inspector is not None:
            inspector.visible = spoken
            inspector.format_change = output.format_change
            inspector.record_grounding_output(packed.grounding, output.disclosure_emitted)
            inspector.citation_removed = output.citation_removed
            inspector.cited = tuple(entry.chunk.id for entry in context.entries if entry.label in cited) if context else ()
            inspector.status = status
            inspector.record_stream(metrics, started=started, first_visible=first_visible, final_ms=final_ms, ended=ended)
            if inspect_json is not None:
                export_inspection(inspect_json, inspector.to_json())
        if metrics.cloud is not None:
            print(f"\n[OpenAI] {metrics.cloud.summary()}  first visible={_duration(first_visible)}"
                  f"  total={_duration(metrics.total * 1000 if metrics.total is not None else None)}")

    answer_text = "".join(spoken)
    end_to_end_ms = (ended - started) * 1000
    _print_sources(retrieval, context, cited)
    timings = {
        "retrieval": retrieval_ms, "prompt_construction": prompt_ms,
        "first_visible_token": None if metrics.visible is None else metrics.visible * 1000,
        "first_displayed_content": first_visible,
        "generation_total": None if metrics.total is None else metrics.total * 1000, "end_to_end": end_to_end_ms,
    }
    for label, value in timings.items():
        print(f"{label.replace('_', ' ').capitalize()}: {_duration(value)}")
    if not cloud and metrics.input_tokens is not None:
        print(f"Prompt tokens reported by LM Studio: {metrics.input_tokens}")
    if output_json is not None:
        report = {
            "profile": profile, "interview_type": presentation.interview_type.value,
            "question": question, "model": settings.model, "backend": settings.generation_provider if cloud else settings.backend,
            "temperature": None if cloud else settings.temperature, "strategy": retrieval.strategy, "top_k": top_k,
            "answer": answer_text, "timings_ms": timings, "model_usage": {
                "input_tokens": metrics.input_tokens, "output_tokens": metrics.output_tokens,
                "reasoning_tokens": metrics.reasoning_tokens,
            },
            "budget": {
                "context_budget": context.budget if context else None, "context_tokens": context.tokens if context else 0,
                "prompt_tokens": prompt_tokens, "output_reserved": settings.max_tokens,
                "window": runtime.context_window, "count_method": runtime.counter.method,
                "fallback_reason": runtime.fallback_reason,
            },
            "retrieval_fallback": retrieval.fallback_reason,
            "chunks": {
                "retrieved": len(retrieval.hits), "used": len(context.entries) if context else 0,
                "discarded": len(retrieval.hits) - (len(context.entries) if context else 0),
            },
            "sources": _source_records(retrieval, context),
            "model_cited_ids_unverified": list(cited),
        }
        if metrics.cloud is not None:
            report["openai_usage"] = asdict(metrics.cloud)
        if private_context is not None:
            report["professional_context"] = {
                "retrieved": private_context.retrieved, "used": private_context.used,
                "tokens": private_context.tokens, "budget": private_context.budget,
            }
        output_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


def pack_answer_prompt(
    question: str, profile: InterviewProfile, retrieval: AnswerRetrieval, runtime: TokenRuntime, *,
    budget: int, reserve: int, no_rag: bool, history: Sequence[Message] = (),
    professional_records: Sequence[ProfessionalRecord] | None = None,
    professional_budget: int = DEFAULT_PROFESSIONAL_BUDGET,
    estimate_bytes_per_token: float = DEFAULT_ESTIMATE_BYTES_PER_TOKEN,
    live_instructions: str | QuestionPlan | PresentedQuestion | None = None, preserve_qualifiers: bool = False,
    vacancy_used_for_ranking: bool = False,
) -> PreparedAnswerPrompt:
    plan = live_instructions.plan if isinstance(live_instructions, PresentedQuestion) else None
    interview_type = live_instructions.presentation.interview_type if isinstance(live_instructions, PresentedQuestion) else None
    intent = professional_intent(plan, interview_type) if plan is not None else None
    hr_topic = hr_background_topic(plan, interview_type) if plan is not None else None
    broad = plan is not None and broad_professional(plan)
    max_records = None if broad else 1 if intent is ProfessionalIntent.PAST else 2 if hr_topic == "overview" else None
    if broad:
        professional_budget = max(professional_budget, BROAD_PROFESSIONAL_BUDGET)
    eligible = (admissible_records(tuple(professional_records or ()), intent)
                if intent is not None else professional_records)

    def pack(active: TokenRuntime) -> PreparedAnswerPrompt:
        recent = history
        empty_technical = None if no_rag else ""
        empty_professional = None if professional_records is None else ""
        while recent:
            messages = format_answer_messages(
                question, profile, empty_technical, history=recent, professional_block=empty_professional,
                live_instructions=live_instructions,
            )
            if active.counter.count_messages(messages) + reserve <= active.context_window:
                break
            recent = recent[1:]
        private_context = None
        if professional_records is not None:
            private_context = _pack_professional(
                eligible or (), question, profile, active, budget=professional_budget,
                reserve=reserve, no_rag=no_rag, history=recent,
                live_instructions=live_instructions, max_records=max_records,
            )
            private_context = replace(private_context, retrieved=len(professional_records))
        messages, context, prompt_tokens = prepare_answer_prompt(
            question, profile, retrieval, active, budget=budget, reserve=reserve, no_rag=no_rag, history=recent,
            professional_block=private_context.block if private_context is not None else None,
            live_instructions=live_instructions, preserve_qualifiers=preserve_qualifiers,
        )
        grounding = (prepare_grounding(plan, professional_records or (),
                                       private_context.included if private_context else (), vacancy_used_for_ranking,
                                       live_instructions.presentation.style, interview_type)
                     if plan is not None else None)
        return PreparedAnswerPrompt(messages, context, private_context, prompt_tokens, active, grounding)

    try:
        return pack(runtime)
    except TokenizerUnavailable as error:
        fallback = replace(runtime, counter=EstimatedTokenCounter(estimate_bytes_per_token), fallback_reason=str(error))
        return pack(fallback)


def prepare_answer_prompt(
    question: str, profile: InterviewProfile, retrieval: AnswerRetrieval, runtime: TokenRuntime, *,
    budget: int, reserve: int, no_rag: bool, history: Sequence[Message] = (), professional_block: str | None = None,
    live_instructions: str | QuestionPlan | PresentedQuestion | None = None, preserve_qualifiers: bool = False,
) -> tuple[tuple[Message, Message], EvidenceContext | None, int]:
    if reserve < 1:
        raise ValueError("output token reservation must be positive")
    limit = runtime.context_window - reserve

    def format_messages(block: str | None) -> tuple[Message, Message]:
        return format_answer_messages(question, profile, block, history=history, professional_block=professional_block,
                                      live_instructions=live_instructions)

    if no_rag:
        messages = format_messages(None)
        total = runtime.counter.count_messages(messages)
        if total > limit:
            raise ValueError("Base prompt and output reservation exceed the model's context window")
        return messages, None, total
    context = build_context(
        retrieval.hits, budget=budget, counter=runtime.counter, prompt_limit=limit,
        preserve_qualifiers=preserve_qualifiers,
        count_prompt=lambda block: runtime.counter.count_messages(format_messages(block)),
    )
    assert context.prompt_tokens is not None
    return format_messages(context.block), context, context.prompt_tokens


def _pack_professional(
    records: Sequence[ProfessionalRecord], question: str, profile: InterviewProfile, runtime: TokenRuntime, *,
    budget: int, reserve: int, no_rag: bool, history: Sequence[Message] = (),
    live_instructions: str | QuestionPlan | PresentedQuestion | None = None, max_records: int | None = None,
) -> ProfessionalContext:
    def fits_prompt(block: str) -> bool:
        messages = format_answer_messages(
            question, profile, None if no_rag else "", history=history, professional_block=block,
            live_instructions=live_instructions,
        )
        return runtime.counter.count_messages(messages) + reserve <= runtime.context_window

    return build_professional_context(records, budget=budget, counter=runtime.counter, fits_prompt=fits_prompt,
                                      max_records=max_records)


def _print_context_summary(context: EvidenceContext | None, retrieval: AnswerRetrieval) -> None:
    if context is None:
        print("Chunks retrieved: 0 | Chunks used: 0")
        print("Context budget: n/a (RAG disabled)")
        return
    print(f"Chunks retrieved: {len(retrieval.hits)} | Chunks used: {len(context.entries)}")
    print(f"Context budget: {context.budget} tokens | Used: {context.tokens} ({context.count_method})")
    if not retrieval.hits:
        print("Evidence: no results available")
    elif not context.entries:
        print("Evidence: no usable excerpts fit the prompt")


def _print_sources(retrieval: AnswerRetrieval, context: EvidenceContext | None, cited: tuple[str, ...]) -> None:
    entries = context.entries if context is not None else ()
    print("\nRetrieved sources:")
    if not retrieval.hits:
        print("  (none)")
    if context is not None:
        for rank, (hit, decision) in enumerate(zip(retrieval.hits, context.decisions, strict=True), start=1):
            reason = decision.reason.replace("_", " ") if decision.reason else None
            if decision.label is None:
                status = f"omitted: {reason}"
            else:
                status = f"sent as {decision.label}" + (f", excerpt limited by {reason}" if reason else "")
            print(f"  {rank}. [{status}] {_source(hit.chunk)}")

    print("Model-cited sources (support unverified):")
    if not cited:
        print("  (none)")
    by_label = {entry.label: entry.chunk for entry in entries}
    for label in cited:
        print(f"  {label}. {_source(by_label[label])}")


def _source_records(retrieval: AnswerRetrieval, context: EvidenceContext | None) -> list[dict[str, object]]:
    if context is None:
        return []
    sent = {entry.label: entry for entry in context.entries}
    records = []
    for rank, (hit, decision) in enumerate(zip(retrieval.hits, context.decisions, strict=True), start=1):
        chunk = hit.chunk
        excerpt = sent.get(decision.label) if decision.label is not None else None
        records.append({
            "rank": rank, "chunk_id": chunk.id, "path": chunk.path, "title": chunk.title,
            "section": chunk.section, "category": chunk.category, "source": chunk.source, "version": chunk.version,
            "score": hit.score, "sent_as": decision.label, "reason": decision.reason,
            "partial": excerpt.partial if excerpt else None, "text_sent": excerpt.text if excerpt else None,
        })
    return records


def _source(chunk: Chunk) -> str:
    return _display(
        f"{chunk.title} | Section: {chunk.section or '(none)'} | Category: {chunk.category} | "
        f"Source: {chunk.source} | Version: {chunk.version or '(unspecified)'} | Chunk: {chunk.id}"
    )


def _display(value: str) -> str:
    return "".join(char if char.isprintable() else " " for char in value)


def _duration(milliseconds: float | None) -> str:
    return f"{milliseconds:.3f} ms" if milliseconds is not None else "n/a"
