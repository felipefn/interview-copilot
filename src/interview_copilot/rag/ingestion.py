"""Read Markdown from the profile's allowed knowledge directories."""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .chunking import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP, chunk_markdown, validate_chunk_options
from .profiles import CATEGORY_DIRS, load_profiles


@dataclass(frozen=True, slots=True)
class Document:
    path: str
    title: str
    category: str
    source: str
    version: str | None
    profiles: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Chunk(Document):
    id: str
    content: str
    section: str

    def embedding_text(self) -> str:
        return "\n\n".join(part for part in (self.title, self.section, self.content) if part.strip())


@dataclass(frozen=True, slots=True)
class IngestionResult:
    documents: tuple[Document, ...]
    chunks: tuple[Chunk, ...]
    categories: tuple[str, ...]


def ingest_knowledge(
    root: Path,
    *,
    profile: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> IngestionResult:
    """Prepare one copy of each selected document and retain all compatible profile IDs."""
    validate_chunk_options(chunk_size, overlap)
    root = root.resolve()
    profiles = load_profiles(root)
    if profile is not None and profile not in profiles:
        raise ValueError(f"Unknown interview profile {profile!r}. Available profiles: {', '.join(sorted(profiles))}")
    selected = (profiles[profile],) if profile is not None else profiles.values()
    allowed = {directory for settings in selected for directory in settings.knowledge_dirs}

    documents: list[Document] = []
    chunks: list[Chunk] = []
    categories: list[str] = []
    for category, directory in CATEGORY_DIRS.items():
        if directory not in allowed:
            continue
        categories.append(category)
        compatible = tuple(sorted(settings.id for settings in profiles.values() if directory in settings.knowledge_dirs))
        base = root / directory
        if base.resolve() != base:
            raise ValueError(f"Knowledge directory must resolve to its configured path: {base}")
        if base.exists() and not base.is_dir():
            raise ValueError(f"Expected a knowledge directory at {base}")
        paths = sorted(path for path in base.rglob("*") if path.suffix.lower() in {".md", ".markdown"})
        for path in paths:
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            body, metadata = _load_markdown(path, relative)
            title = metadata.get("title")
            prepared = chunk_markdown(body, fallback_title=path.stem, title=title, chunk_size=chunk_size, overlap=overlap)
            fields = {
                "path": relative,
                "title": prepared[0].title if prepared else title or path.stem,
                "category": category,
                "source": metadata.get("source", relative),
                "version": metadata.get("version"),
                "profiles": compatible,
            }
            documents.append(Document(**fields))
            for index, chunk in enumerate(prepared):
                payload = json.dumps([relative, index, chunk.section, chunk.content], ensure_ascii=False)
                chunk_id = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                chunks.append(Chunk(**fields, id=chunk_id, content=chunk.content, section=chunk.section))

    return IngestionResult(tuple(documents), tuple(chunks), tuple(categories))


def _load_markdown(path: Path, relative: str) -> tuple[str, dict[str, str]]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"{relative}: Markdown must be UTF-8") from error

    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip() != "+++":
        return text, {}

    end = next((index for index in range(1, len(lines)) if lines[index].rstrip() == "+++"), None)
    if end is None:
        raise ValueError(f"{relative}: missing closing +++ for TOML front matter")
    try:
        raw = tomllib.loads("".join(lines[1:end]))
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"{relative}: invalid TOML front matter ({error})") from error

    metadata = {}
    for key in ("title", "source", "version"):
        if key in raw:
            value = raw[key]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{relative}: front matter {key!r} must be a non-empty string")
            metadata[key] = value.strip()
    return "".join(lines[end + 1:]), metadata
