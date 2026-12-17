"""Opt-in observations from one generation. No retriever or model calls originate here."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from functools import wraps
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

from ..llm.provider import MetricSource

if TYPE_CHECKING:
    from ..llm.prompts import Message
    from ..llm.streaming import StreamMetrics
    from .adaptive_selection import Selection
    from .answer import PreparedAnswerPrompt
    from .professional_grounding import ProfessionalGrounding
    from .retrieval import SearchHit
    from .search import RetrievalResult

EXPORT_WARNING = "Answer Inspector exports can contain private questions, evidence, prompts, and answers. Store the file privately."
_INSPECTION: ContextVar[GenerationInspection | None] = ContextVar("generation_inspection", default=None)
_JSON_ESCAPE = re.compile(r'\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt])')


def current_inspection() -> GenerationInspection | None:
    return _INSPECTION.get()


@contextmanager
def observe(inspection: GenerationInspection | None) -> Iterator[None]:
    if inspection is None:
        yield
        return
    token = _INSPECTION.set(inspection)
    try:
        yield
    finally:
        _INSPECTION.reset(token)


def _cost(method):
    @wraps(method)
    def measured(self, *args, **kwargs):
        started = perf_counter()
        try:
            return method(self, *args, **kwargs)
        finally:
            self.collection_ms += (perf_counter() - started) * 1000
    return measured


@dataclass
class GenerationInspection:
    session_id: str | None
    question_id: str
    generation_id: str
    question: dict
    profile: str
    style: str | None
    secret: str = field(repr=False)
    requested_strategy: str | None = None
    queries: list[dict] = field(default_factory=list)
    fusion: tuple[SearchHit, ...] = ()
    renderings: list[tuple[tuple[Message, ...], str]] = field(default_factory=list)
    model: dict = field(default_factory=dict)
    prompt: dict = field(default_factory=dict)
    retrieval: dict = field(default_factory=dict)
    latencies: dict = field(default_factory=dict)
    usage: dict = field(default_factory=dict)
    raw: list[str] = field(default_factory=list)
    visible: list[str] = field(default_factory=list)
    cited: tuple[str, ...] = ()
    status: str = "interrupted"
    collection_ms: float = 0.0
    citation_removed: bool = False
    thinking_filtered: bool = False
    format_change: str | None = None
    english_level: str | None = None
    technical_depth: str | None = None
    interview_type: str | None = None
    professional_grounding: dict | None = None

    @_cost
    def rendered(self, messages: Sequence[Message], value: str) -> None:
        self.renderings.append((tuple(messages), value))
        if len(self.renderings) > 16:
            del self.renderings[0]

    @_cost
    def record_query(self, query: str, result: RetrievalResult) -> None:
        fused, self.fusion = self.fusion, ()
        returned = {hit.chunk.id for hit in result.hits}
        ranking = fused or result.hits
        self.queries.append({
            "text": query, "strategy": result.strategy,
            "fallback": result.fallback_reason is not None, "candidates": [
                _candidate(hit, rank, hit.chunk.id in returned, result.strategy, bool(fused))
                for rank, hit in enumerate(ranking, 1)
            ],
            "empty_reason": _empty_reason(result),
        })

    @_cost
    def record_prompt(
        self, prepared: PreparedAnswerPrompt, retrieved: RetrievalResult, selected: RetrievalResult,
        *, requested: str | None, professional_query: str | None, selection: Selection | None = None,
        search_reason: str | None = None,
    ) -> None:
        grounding = getattr(prepared, "grounding", None)
        if grounding is not None:
            self.professional_grounding = grounding.diagnostics()
        context = prepared.technical
        entries = {item.label: item for item in context.entries} if context else {}
        decisions = {}
        if context is not None:
            for index, (hit, decision) in enumerate(zip(selected.hits, context.decisions, strict=True), 1):
                item = entries.get(decision.label)
                decisions[hit.chunk.id] = {
                    "selected_rank": index, "label": decision.label, "context_reason": decision.reason,
                    "included_text": item.text if item else None, "partial": item.partial if item else None,
                }
        empty_reason = _empty_reason(retrieved) or (
            "adaptive_selection_empty" if not selected.hits else
            "context_excluded_all" if not entries else None
        )
        self.retrieval = {
            "requested_strategy": requested, "strategy": retrieved.strategy,
            "fallback": retrieved.fallback_reason is not None,
            "empty_reason": empty_reason,
            "technical_context_tokens": context.tokens if context else 0,
            "professional_context_tokens": prepared.professional.tokens if prepared.professional else 0,
            "queries": self.queries,
            "chunks": [
                {"id": hit.chunk.id, "retrieved_rank": rank, "selected": hit.chunk.id in decisions,
                 **decisions.get(hit.chunk.id, {"label": None, "context_reason": "not_selected_by_adaptive_policy"})}
                for rank, hit in enumerate(retrieved.hits, 1)
            ],
            "professional_query": professional_query,
            "professional_records_included": [
                json.loads(line) for line in prepared.professional.block.splitlines()[1:-1]
            ] if prepared.professional else [],
        }
        if search_reason is not None:
            self.retrieval["decision"] = {
                "policy": "adaptive_v2",
                "searched": retrieved.strategy not in {"disabled", "skipped"},
                "used": bool(entries),
                "search_reason": search_reason,
                "context_reason": empty_reason or "question_support_included",
            }
        if selection is not None:
            for chunk in self.retrieval["chunks"]:
                chunk_id = chunk["id"]
                reason = selection.reasons.get(chunk_id)
                chunk["selection_reason"] = reason
                chunk["matched_intent_indices"] = selection.matches.get(chunk_id, ())
                if reason == "duplicate_text":
                    chunk["context_reason"] = reason
            self.retrieval["intent_coverage"] = [
                {
                    "index": target.index, "kind": target.kind,
                    "matched_candidates": [chunk_id for chunk_id, indices in selection.matches.items()
                                           if target.index in indices],
                    "included_support": [
                        {"chunk_id": item.chunk.id, "matched_terms": sorted(terms)}
                        for item in entries.values()
                        if target.index in selection.matches.get(item.chunk.id, ())
                        and (terms := target.coverage(item.text))
                    ],
                }
                for target in selection.targets
            ]
        rendered = next((value for messages, value in reversed(self.renderings) if messages == prepared.messages), None)
        self.renderings.clear()
        self.prompt = {
            "system_prompt": prepared.messages[0]["content"],
            "messages": prepared.messages,
            "technical_context": context.block if context else None,
            "professional_context": prepared.professional.block if prepared.professional else None,
            "rendered_prompt": rendered,
            "rendered_prompt_source": "local_sdk_template_for_exact_messages" if rendered is not None else None,
        }
        method = prepared.runtime.counter.method
        self.usage = {
            "budget_input": {"tokens": prepared.prompt_tokens, "method": method,
                             "quality": "estimated" if method.startswith("estimate") else "local_tokenizer"},
            "context_window": prepared.runtime.context_window,
        }

    @_cost
    def record_request(self, request: dict, endpoint: str, backend: str, *, provider_id: str) -> None:
        url = urlsplit(endpoint)
        host = url.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        netloc = f"{host}:{url.port}" if url.port is not None else host
        self.model = {
            "requested_model": request["model"], "provider": provider_id, "backend": backend,
            "endpoint": urlunsplit((url.scheme, netloc, url.path, "", "")),
            "temperature": request.get("temperature"),
            "max_output_tokens": request.get("max_output_tokens", request.get("max_tokens")),
            "reasoning": request.get("reasoning"), "chat_template_kwargs": request.get("chat_template_kwargs"),
            "reasoning_policy": "explicit" if "reasoning" in request or "chat_template_kwargs" in request else "backend_default",
        }
        self.prompt["request_input"] = {
            key: request[key] for key in ("system_prompt", "input", "messages") if key in request
        }

    @_cost
    def record_stream(
        self, metrics: StreamMetrics, *, started: float, first_visible: float | None,
        final_ms: float | None, ended: float,
    ) -> None:
        total = metrics.total * 1000 if metrics.total is not None else None
        completion = metrics.completion
        if completion is not None:
            self.model.setdefault("provider", completion.model.provider_id)
            self.model.setdefault("requested_model", completion.model.model_id)
        self.model["reported_model"] = metrics.model_instance
        for key, count in (("input", metrics.input_tokens), ("output", metrics.output_tokens),
                           ("reasoning", metrics.reasoning_tokens)):
            quality = "backend_reported" if count is not None else "unavailable"
            if completion is not None and getattr(completion.usage, key).source is MetricSource.ESTIMATED:
                quality = "estimated"
            self.usage[key] = {"tokens": count, "quality": quality}
        self.thinking_filtered = metrics.inline_thinking_filtered
        self.latencies.update({
            "request_preparation": metrics.request_preparation_ms,
            "first_visible": first_visible,
            "remaining_generation": max(0.0, total - first_visible) if total is not None and first_visible is not None else None,
            "final_processing": final_ms,
            "end_to_end": (ended - started) * 1000,
            "backend_ttft": metrics.backend_ttft_ms, "prefill": None, "decoding": None,
        })

    @_cost
    def record_grounding_output(self, grounding: ProfessionalGrounding | None, disclosure_emitted: bool) -> None:
        if grounding is not None:
            if self.professional_grounding is None:
                self.professional_grounding = grounding.diagnostics()
            self.professional_grounding["alerts"] = grounding.alerts("".join(self.visible))
            self.professional_grounding["disclosure_emitted"] = disclosure_emitted

    def to_json(self) -> str:
        started = perf_counter()
        raw, visible = "".join(self.raw), "".join(self.visible)
        transforms = []
        if self.thinking_filtered:
            transforms.append("inline_thinking_filtered_before_raw_capture")
        if self.format_change is not None:
            transforms.append(self.format_change)
        if self.citation_removed:
            transforms.append("citation_metadata_removed_from_visible_answer")
        report = {
            "schema_version": 1, "session_id": self.session_id, "question_id": self.question_id,
            "generation_id": self.generation_id, "status": self.status,
            "question": self.question, "profile": self.profile, "answer_style": self.style,
            "english_level": self.english_level, "technical_depth": self.technical_depth,
            "interview_type": self.interview_type,
            "retrieval": self.retrieval | {"cited_chunk_ids": self.cited},
            "professional_grounding": self.professional_grounding,
            "model": self.model, "prompt": self.prompt, "tokens": self.usage,
            "latency_ms": self.latencies, "output": {
                "raw_visible_model_text": raw, "processed_text": visible,
                "transformations": transforms,
            },
        }
        encoded = json.dumps(self.secret, ensure_ascii=False)[1:-1]
        prompt_encoded = encoded.replace("<", r"\u003c").replace(">", r"\u003e")
        ascii_encoded = json.dumps(self.secret, ensure_ascii=True)[1:-1]
        secrets = tuple(sorted({self.secret, encoded, prompt_encoded, ascii_encoded} - {""}, key=len, reverse=True))
        report = _redact(report, secrets)
        safe_raw = report["output"]["raw_visible_model_text"]
        if self.secret and "\\" in safe_raw:
            decoded = _JSON_ESCAPE.sub(lambda match: json.loads('"' + match[0] + '"'), safe_raw)
            if self.secret in decoded:
                report["output"]["raw_visible_model_text"] = "[redacted: encoded secret in raw model output]"
        report["observer_collection_ms"] = self.collection_ms + (perf_counter() - started) * 1000
        return json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _empty_reason(result: RetrievalResult) -> str | None:
    if result.strategy == "disabled":
        return "technical_retrieval_disabled"
    if result.strategy == "skipped":
        return "technical_retrieval_skipped"
    if result.strategy == "unavailable":
        return "technical_retrieval_unavailable"
    return None if result.hits else "no_ranked_results"


def _candidate(hit: SearchHit, rank: int, returned: bool, strategy: str, fused: bool) -> dict:
    chunk = hit.chunk
    lexical = getattr(hit, "bm25", None)
    semantic = getattr(hit, "semantic", None)
    return {
        "id": chunk.id, "document": chunk.path, "title": chunk.title,
        "section": chunk.section, "category": chunk.category, "source": chunk.source, "version": chunk.version,
        "profiles": chunk.profiles,
        "rank": rank, "score": hit.score,
        "score_kind": "rrf" if fused else "cosine_similarity" if strategy == "semantic" else "bm25",
        "bm25": asdict(lexical) if lexical is not None else None,
        "semantic": asdict(semantic) if semantic is not None else None,
        "rrf_rank": rank if fused else None, "returned": returned,
        "discard_reason": None if returned else "outside_query_top_k",
    }


def _redact(value, secrets: tuple[str, ...]):
    if not secrets:
        return value
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[redacted]")
        return value
    if isinstance(value, dict):
        return {key: _redact(item, secrets) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item, secrets) for item in value]
    return value


def export_inspection(path: Path, data: str) -> None:
    # Exclusive creation protects existing inputs and prevents writing through a symlink.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(data + "\n")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
