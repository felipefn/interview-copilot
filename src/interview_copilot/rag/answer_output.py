"""Normalize streamed answers before publishing any visible deltas."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Literal

from ..llm.client import LLMOutputFormatError
from .answer_prompt import CitationStream

_PREFIX_LIMIT = 1024
_WRAPPER_LIMIT = 65536
_JSON_SPACE = " \t\r\n"
_ANSWER_KEY = '"answer"'
_FENCE = re.compile(r"(?P<marker>`{3,}|~{3,})[ \t]*json[ \t]*\r?\n", re.I)
_FENCE_PREFIX = re.compile(r"(?P<marker>`+|~+)(?P<label>[ \t]*[^\n]*)\Z")
_DECODER = json.JSONDecoder(object_pairs_hook=list)
_CITATION_SUFFIX = re.compile(r"\s*<citations>[^<>]*</citations>\s*")
_FORMAT = r"(?:json|(?:http )?(?:request |response )?(?:payload|body)|config(?:uration)?(?: file)?)"
_REQUESTS_STRUCTURED = re.compile(
    rf"\b(?:show|give|provide|write|generate|emit|return|output|include|produce|format)\b"
    rf"\s+(?:(?:me|us|only|the|an?|valid|raw|strict|example|sample|of)\s+)*{_FORMAT}\b"
    rf"|\b(?:in|as)\s+(?:valid\s+|raw\s+|strict\s+)?json\b"
    rf"|\bjson\s+(?:only|example|sample|snippet)\b", re.I,
)


def _prefix_kind(text: str) -> Literal["possible", "ordinary", "wrapper"]:
    text = text.lstrip()
    if not text:
        return "possible"
    if text.startswith(("`", "~")):
        fence = _FENCE.match(text)
        if fence is None:
            prefix = _FENCE_PREFIX.fullmatch(text)
            if prefix:
                label = prefix["label"].strip().casefold()
                if not label or (len(prefix["marker"]) >= 3 and "json".startswith(label)):
                    return "possible"
            return "ordinary"
        text = text[fence.end():].lstrip(_JSON_SPACE)
        if not text:
            return "possible"
    if not text.startswith("{"):
        return "ordinary"
    key = text[1:].lstrip(_JSON_SPACE)
    if key.startswith(_ANSWER_KEY):
        return "wrapper"
    return "possible" if _ANSWER_KEY.startswith(key) else "ordinary"


def _unwrap(text: str, *, citations: bool) -> tuple[str, str, str] | None:
    candidate = text.lstrip()
    fence = _FENCE.match(candidate)
    start = fence.end() if fence else 0
    body = candidate[start:].lstrip(_JSON_SPACE)
    value, end = _DECODER.raw_decode(body)
    suffix = body[end:]
    if fence:
        marker = fence["marker"]
        closing = re.match(r"[ \t]*(?:\r?\n[ \t]*)+" + re.escape(marker[0])
                           + r"{%d,}[ \t]*(?=\r?\n|\Z)" % len(marker), suffix)
        if closing is None:
            raise ValueError("unclosed JSON fence")
        suffix = suffix[closing.end():]
    if len(value) != 1:
        if sum(key == "answer" for key, _ in value) > 1:
            raise ValueError("ambiguous answer properties")
        return None
    if value[0][0] != "answer" or not isinstance(value[0][1], str):
        return None
    if suffix.strip() and not (citations and _CITATION_SUFFIX.fullmatch(suffix)):
        return None
    answer = value[0][1]
    if not answer.strip():
        raise ValueError("empty answer")
    answer.encode("utf-8")  # JSON permits escaped lone surrogates that cannot cross IPC.
    return answer, suffix if suffix.strip() else "", "markdown_json_answer_unwrapped" if fence else "json_answer_unwrapped"


class AnswerOutput:
    """Hold only ambiguous prefixes and possible wrappers until they can be validated."""

    def __init__(self, question: str, labels: Iterable[str] = (), *, disclosure: str = "", spoken: bool = False) -> None:
        self._labels = tuple(labels)
        explicit_format = bool(_REQUESTS_STRUCTURED.search(question))
        self._citations = CitationStream(standalone=explicit_format) if self._labels else None
        self._ordinary = explicit_format
        self._prefix = ""
        self._wrapper: list[str] = []
        self._size = 0
        self._disclosure = disclosure
        self._spoken = spoken
        self.disclosure_emitted = False
        self.format_change: str | None = None

    @property
    def citation_removed(self) -> bool:
        return self._citations is not None and self._citations.removed_metadata

    def feed(self, delta: str) -> str:
        return self._model_text(self._feed(delta))

    def publish_excerpt(self, text: str) -> str:
        """Publish local source text without interpreting it as model formatting."""
        return self._with_disclosure(text)

    def _feed(self, delta: str) -> str:
        if self._ordinary:
            return self._visible(delta)
        if not self._wrapper:
            available = _PREFIX_LIMIT - len(self._prefix)
            preview = self._prefix + delta[:available]
            kind = _prefix_kind(preview)
            if kind == "ordinary":
                self._ordinary = True
                text, self._prefix = self._prefix + delta, ""
                return self._visible(text)
            if kind == "possible":
                if len(delta) > available:
                    self._reject("ambiguous_output_prefix_limit_exceeded")
                self._prefix = preview
                return ""
            delta, self._prefix = self._prefix + delta, ""
        self._size += len(delta)
        if self._size > _WRAPPER_LIMIT:
            self._reject("json_answer_wrapper_limit_exceeded")
        self._wrapper.append(delta)
        return ""

    def finish(self) -> tuple[str, tuple[str, ...]]:
        visible = ""
        if self._wrapper:
            text = "".join(self._wrapper)
            self._wrapper.clear()
            try:
                normalized = _unwrap(text, citations=self._citations is not None)
            except (ValueError, RecursionError):
                self._reject("malformed_json_answer_wrapper_suppressed")
            if normalized is None:
                visible = self._visible(text)
            else:
                visible, suffix, self.format_change = normalized
                if suffix:
                    self._visible(suffix.lstrip())
        elif self._prefix:
            # At EOF, blank text alone is harmless. An ambiguous nonblank
            # prefix could be a truncated wrapper and is never published.
            if self._prefix.strip():
                self._reject("incomplete_answer_prefix_suppressed")
            visible, self._prefix = self._prefix, ""
        if self._citations is None:
            return self._model_text(visible), ()
        tail, cited = self._citations.finish(self._labels)
        return self._model_text(visible + tail), cited

    def _model_text(self, text: str) -> str:
        if self._spoken and "`" in text:
            self.format_change = self.format_change or "spoken_backticks_removed"
            text = text.replace("`", "")
        return self._with_disclosure(text)

    def _with_disclosure(self, text: str) -> str:
        if self._disclosure and text.strip() and not self.disclosure_emitted:
            self.disclosure_emitted = True
            return self._disclosure + text.lstrip()
        return text

    def interrupt(self) -> None:
        if self._wrapper or self._prefix.strip():
            self.format_change = "interrupted_answer_prefix_suppressed"
        self._prefix = ""
        self._wrapper.clear()

    def _visible(self, text: str) -> str:
        return self._citations.feed(text) if self._citations is not None else text

    def _reject(self, reason: str) -> None:
        self.format_change = reason
        self._prefix = ""
        self._wrapper.clear()
        raise LLMOutputFormatError("The model returned an incomplete or invalid answer format. Request another answer.")
