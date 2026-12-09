"""Split Markdown into searchable chunks with their heading context."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

DEFAULT_CHUNK_SIZE = 1200
DEFAULT_OVERLAP = 150

_ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})(?=[ \t]|$)[ \t]*(.*)$")
_CLOSING_HASHES = re.compile(r"(?:^|[ \t])#+[ \t]*$")
_SETEXT_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_INDENTED = re.compile(r"^(?: {4}| {0,3}\t)")
_LIST_OR_QUOTE = re.compile(r"^ {0,3}(?:>|(?:[-+*]|\d{1,9}[.)])(?:[ \t]|$))")
_THEMATIC_BREAK = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")


@dataclass(frozen=True)
class MarkdownChunk:
    content: str
    title: str
    section: str


def validate_chunk_options(chunk_size: int, overlap: int) -> None:
    if chunk_size <= 0:
        raise ValueError("chunk size must be greater than zero")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must be nonnegative and smaller than chunk size")


@dataclass(frozen=True)
class _Block:
    content: str
    heading: tuple[int, str] | None = None
    code: bool = False


def chunk_markdown(
    text: str,
    *,
    fallback_title: str,
    title: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> tuple[MarkdownChunk, ...]:
    """Use character limits and keep each code block intact, even if it exceeds the limit."""
    validate_chunk_options(chunk_size, overlap)
    headings: list[tuple[int, str]] = []
    first_h1 = None
    sections: list[tuple[str, list[_Block]]] = []
    section = ""
    blocks: list[_Block] = []
    for block in _markdown_blocks(text):
        if block.heading is not None:
            level, heading = block.heading
            if blocks:
                is_parent_heading = headings and level > headings[-1][0]
                has_body = any(item.heading is None and item.content.strip() for item in blocks)
                if not is_parent_heading or has_body:
                    sections.append((section, blocks))
                blocks = []
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, heading))
            section = " > ".join(name for _, name in headings if name)
            if level == 1 and first_h1 is None and heading:
                first_h1 = heading
        blocks.append(block)
    if blocks:
        sections.append((section, blocks))

    document_title = title or first_h1 or fallback_title
    return tuple(
        MarkdownChunk(content, document_title, section)
        for section, blocks in sections
        for content in _section_chunks(blocks, chunk_size, overlap)
    )


def _markdown_blocks(text: str) -> Iterator[_Block]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = 0
    while start < len(lines):
        line = lines[start]
        end = start + 1
        heading = None
        code = False
        fence = _FENCE.match(line)
        atx = _ATX_HEADING.match(line)
        if fence and (fence[1][0] == "~" or "`" not in fence[2]):
            closer = re.compile(rf"^ {{0,3}}{fence[1][0]}{{{len(fence[1])},}}[ \t]*$")
            while end < len(lines):
                end += 1
                if closer.match(lines[end - 1]):
                    break
            code = True
        elif atx:
            heading = (len(atx[1]), _CLOSING_HASHES.sub("", atx[2]).strip())
        elif line.strip() and _INDENTED.match(line):
            next_line = end
            while next_line < len(lines):
                if lines[next_line].strip():
                    if not _INDENTED.match(lines[next_line]):
                        break
                    end = next_line + 1
                next_line += 1
            code = True
        elif _can_form_setext_title(line):
            while end < len(lines):
                underline = _SETEXT_UNDERLINE.match(lines[end])
                if underline:
                    level = 1 if underline[1][0] == "=" else 2
                    heading = (level, " ".join(item.strip() for item in lines[start:end]))
                    end += 1
                    break
                if not _can_form_setext_title(lines[end]):
                    break
                end += 1

        content = "\n".join(lines[start:end])
        if end < len(lines):
            content += "\n"
        yield _Block(content, heading, code)
        start = end


def _can_form_setext_title(line: str) -> bool:
    return bool(line.strip()) and not any(
        pattern.match(line)
        for pattern in (_ATX_HEADING, _FENCE, _INDENTED, _LIST_OR_QUOTE, _THEMATIC_BREAK)
    )


def _section_chunks(blocks: list[_Block], chunk_size: int, overlap: int) -> Iterator[str]:
    text = "".join(block.content for block in blocks).rstrip("\n")
    heading_end = len(blocks[0].content.rstrip("\n")) if blocks[0].heading else 0
    code_spans: list[tuple[int, int]] = []
    offset = 0
    for block in blocks:
        if block.code:
            code_spans.append((offset, offset + len(block.content.rstrip("\n"))))
        offset += len(block.content)

    start = 0
    code_index = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        while code_index < len(code_spans) and code_spans[code_index][1] <= end:
            code_index += 1
        last_code_end = code_spans[code_index - 1][1] if code_index else 0
        next_code = code_spans[code_index] if code_index < len(code_spans) else None
        if next_code is not None and next_code[0] < end:
            code_start, code_end = next_code
            end = code_start if start < code_start else code_end
            next_start = end
        elif end < len(text):
            protected_end = max(last_code_end, min(heading_end, end))
            minimum = max(start + overlap + 1, start + chunk_size // 2, protected_end)
            end = _prose_break(text, minimum, end)
            next_start = _overlap_start(text, max(end - overlap, protected_end), end)
        else:
            next_start = end

        content = text[start:end].strip("\n")
        if content.strip():
            yield content
        start = next_start


def _prose_break(text: str, minimum: int, end: int) -> int:
    for separator in ("\n\n", "\n", " ", "\t"):
        position = text.rfind(separator, max(0, minimum - len(separator)), end)
        if position != -1:
            return position + len(separator)
    return end


def _overlap_start(text: str, start: int, end: int) -> int:
    if 0 < start < end and not text[start - 1].isspace():
        boundary = re.search(r"\s+", text[start:end])
        if boundary:
            return start + boundary.end()
    return start
