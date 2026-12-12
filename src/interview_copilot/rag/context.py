"""Fit distinct retrieved excerpts and their provenance into an evidence budget."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .chunking import DEFAULT_OVERLAP, _markdown_blocks
from .ingestion import Chunk
from .retrieval import SearchHit
from .token_count import EstimatedTokenCounter, TokenCounter

DEFAULT_CONTEXT_BUDGET = 2_000
EVIDENCE_START = "<retrieved_evidence>"
EVIDENCE_END = "</retrieved_evidence>"
_QUALIFIER = re.compile(
    r"^(?:[-*>]\s*)?(?:however|unless|except|only|provided that|but|caveat|warning|limitation|"
    r"important|note|if|otherwise)\b", re.I
)


def quote_data(value: object) -> str:
    """Encode untrusted values without literal prompt delimiters or role markers."""
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (data.replace("<", r"\u003c").replace(">", r"\u003e")
            .replace("[INST]", r"\u005bINST]").replace("[/INST]", r"\u005b/INST]"))


@dataclass(frozen=True, slots=True)
class Evidence:
    label: str
    chunk: Chunk
    text: str
    partial: bool = False

    def as_record(self) -> str:
        return quote_data({
            "id": self.label, "chunk_id": self.chunk.id, "title": self.chunk.title, "section": self.chunk.section,
            "category": self.chunk.category, "source": self.chunk.source, "version": self.chunk.version,
            "text": self.text, "partial": self.partial,
        })


@dataclass(frozen=True, slots=True)
class ContextDecision:
    label: str | None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceContext:
    entries: tuple[Evidence, ...]
    block: str
    tokens: int
    budget: int
    count_method: str
    decisions: tuple[ContextDecision, ...]
    prompt_tokens: int | None


def build_context(
    hits: Iterable[SearchHit], *, budget: int = DEFAULT_CONTEXT_BUDGET,
    counter: TokenCounter = EstimatedTokenCounter(),
    count_prompt: Callable[[str], int] | None = None, prompt_limit: int | None = None,
    preserve_qualifiers: bool = False,
) -> EvidenceContext:
    """Pack in retrieval order, trimming only at complete Markdown block boundaries."""
    if type(budget) is not int or budget < 1:
        raise ValueError("context budget must be a positive integer")
    if (count_prompt is None) != (prompt_limit is None):
        raise ValueError("provide both a full prompt counter and an input limit")
    prompt_tokens = count_prompt("") if count_prompt is not None else None
    if prompt_limit is not None and prompt_tokens is not None and prompt_tokens > prompt_limit:
        raise ValueError("Base prompt and output reservation exceed the model's context window")
    entries: list[Evidence] = []
    records: list[str] = []
    decisions: list[ContextDecision] = []
    seen_ids: set[str] = set()
    seen_text: set[str] = set()
    block, size = "", 0
    for hit in hits:
        chunk = hit.chunk
        text = chunk.content.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        reason = _skip_reason(chunk, text, seen_ids, seen_text)
        if reason is not None:
            decisions.append(ContextDecision(None, reason))
            continue
        seen_ids.add(chunk.id)
        original = text
        for earlier in entries:
            if (earlier.chunk.path, earlier.chunk.section) == (chunk.path, chunk.section):
                text = _remove_overlap(earlier.text, text)
                if not text:
                    break
        if not text:
            decisions.append(ContextDecision(None, "redundant_overlap"))
            continue
        label = f"E{len(entries) + 1}"
        limited_by = None
        for excerpt in _markdown_prefixes(text, preserve_qualifiers=preserve_qualifiers):
            evidence = Evidence(label, chunk, excerpt, partial=excerpt != text)
            record = evidence.as_record()
            candidate = "\n".join((EVIDENCE_START, *records, record, EVIDENCE_END))
            candidate_size = counter.count_text(candidate)
            if candidate_size > budget:
                limited_by = limited_by or "context_budget"
                continue
            full_size = count_prompt(candidate) if count_prompt is not None else None
            if prompt_limit is not None and full_size is not None and full_size > prompt_limit:
                limited_by = "context_window"
                continue
            entries.append(evidence)
            decisions.append(ContextDecision(label, limited_by))
            seen_text.update((original, excerpt))
            records.append(record)
            block, size, prompt_tokens = candidate, candidate_size, full_size
            break
        else:
            decisions.append(ContextDecision(None, limited_by or "no_body"))
    return EvidenceContext(tuple(entries), block, size, budget, counter.method, tuple(decisions), prompt_tokens)


def _skip_reason(chunk: Chunk, text: str, seen_ids: set[str], seen_text: set[str]) -> str | None:
    if not text.strip():
        return "empty"
    if chunk.category == "professional" and chunk.source.strip().casefold() == "blank template":
        return "blank_professional_template"
    if chunk.id in seen_ids:
        return "duplicate_id"
    if text in seen_text:
        return "duplicate_text"
    return None


def _markdown_prefixes(text: str, *, preserve_qualifiers: bool = False) -> Iterable[str]:
    """Prefer whole chunks, then complete paragraphs or code blocks from their start."""
    blocks = tuple(_markdown_blocks(text))
    ends = []
    offset = 0
    has_body = False
    for index, block in enumerate(blocks):
        offset += len(block.content)
        if block.heading:
            has_body = False
        elif block.content.strip():
            has_body = True
        # A heading without its body and a lead-in ending in a colon are incomplete.
        following = blocks[index + 1] if index + 1 < len(blocks) else None
        if has_body and following and (not following.content.strip() or following.heading):
            if preserve_qualifiers:
                next_body = next((part.content.strip() for part in blocks[index + 1:] if part.content.strip()), "")
                if _QUALIFIER.match(next_body):
                    continue
            prefix = text[:offset].rstrip("\n")
            if prefix and not prefix.rstrip().endswith(":") and len(prefix) < len(text):
                ends.append(len(prefix))
    if not any(block.content.strip() and block.heading is None for block in blocks):
        return
    yield text
    for end in reversed(dict.fromkeys(ends)):
        yield text[:end]


def _remove_overlap(previous: str, text: str) -> str:
    if text in previous:
        return ""
    # Ingestion overlaps adjacent prose at a word boundary. Preserve fenced examples.
    if any(fence in text or fence in previous for fence in ("```", "~~~")):
        return text
    prefix_size = _overlap_size(previous.rstrip(), text)
    if prefix_size:
        text = text[prefix_size:].lstrip()
    suffix_size = _overlap_size(text.rstrip(), previous)
    if suffix_size:
        return text.rstrip()[:-suffix_size].rstrip()
    return text


def _overlap_size(left: str, right: str) -> int:
    for size in range(min(len(left), len(right), DEFAULT_OVERLAP), 15, -1):
        if left.endswith(right[:size]) and (size == len(right) or not right[size].isalnum()):
            if size == len(left) or not left[-size - 1].isalnum():
                return size
    return 0
