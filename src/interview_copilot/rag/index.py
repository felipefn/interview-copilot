"""Transactional SQLite storage for the local knowledge index."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import struct
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path

from .embeddings import EmbeddingConfiguration, EmbeddingError, EmbeddingProvider
from .ingestion import Document, IngestionResult

DEFAULT_INDEX_PATH = Path(".cache/rag/index.sqlite3")

_SCHEMA_VERSION = 1
_SCHEMA = (
    """CREATE TABLE documents (
        path TEXT PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL,
        source TEXT NOT NULL, version TEXT, profiles TEXT NOT NULL
    )""",
    """CREATE TABLE chunks (
        path TEXT NOT NULL REFERENCES documents(path) ON DELETE CASCADE,
        position INTEGER NOT NULL, id TEXT NOT NULL UNIQUE,
        section TEXT NOT NULL, content TEXT NOT NULL, input_hash TEXT NOT NULL,
        model TEXT NOT NULL, configuration TEXT NOT NULL, dimension INTEGER, vector BLOB,
        PRIMARY KEY (path, position),
        CHECK ((dimension IS NULL AND vector IS NULL) OR
               (dimension IS NOT NULL AND dimension > 0 AND vector IS NOT NULL AND length(vector) = 4 * dimension))
    )""",
    "CREATE INDEX chunks_embedding ON chunks (configuration, input_hash) WHERE vector IS NOT NULL",
)


@dataclass(frozen=True, slots=True)
class IndexStatus:
    documents: int = 0
    chunks: int = 0
    embeddings: int = 0
    models: tuple[str, ...] = ()
    size_bytes: int = 0


@dataclass(frozen=True, slots=True)
class IndexUpdate:
    new: int
    changed: int
    reused: int
    removed: int
    generated: int
    embeddings: tuple[tuple[float, ...], ...]


@dataclass(frozen=True, slots=True)
class _Vector:
    dimension: int
    data: bytes

    @classmethod
    def encode(cls, values: Sequence[float]) -> _Vector:
        try:
            data = struct.pack(f"<{len(values)}f", *values)
        except (OverflowError, TypeError, struct.error) as error:
            raise EmbeddingError("Document embedding cannot be represented as float32") from error
        vector = cls(len(values), data)
        rounded = vector.decode()
        if not all(map(isfinite, rounded)) or not any(rounded):
            raise EmbeddingError("Document embedding must be finite and nonzero in float32")
        return vector

    def decode(self) -> tuple[float, ...]:
        return struct.unpack(f"<{self.dimension}f", self.data)


class SQLiteIndexStore:
    """Keep one corpus for all profiles, with atomically updated embeddings."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def from_env(cls) -> SQLiteIndexStore:
        configured = os.environ.get("IC_RAG_INDEX_PATH", "").strip()
        return cls(Path(configured).expanduser() if configured else DEFAULT_INDEX_PATH)

    def status(self) -> IndexStatus:
        if not self.path.exists():
            return IndexStatus()
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db, db:
            db.execute("BEGIN")
            if not _has_schema(db):
                return IndexStatus(size_bytes=self.path.stat().st_size)
            documents, = db.execute("SELECT COUNT(*) FROM documents").fetchone()
            chunks, embeddings = db.execute("SELECT COUNT(*), COUNT(vector) FROM chunks").fetchone()
            models = tuple(model for model, in db.execute(
                "SELECT DISTINCT model FROM chunks WHERE vector IS NOT NULL ORDER BY model"
            ))
            return IndexStatus(documents, chunks, embeddings, models, self.path.stat().st_size)

    def update(
        self,
        corpus: IngestionResult,
        provider: EmbeddingProvider,
        configuration: EmbeddingConfiguration,
        *,
        scoped: bool = False,
        rebuild: bool = False,
        expected_dimension: int | None = None,
    ) -> IndexUpdate:
        """Synchronize the corpus and return embeddings in chunk order, skipping blank inputs."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        signature = json.dumps(asdict(configuration), sort_keys=True)
        positions: Counter[str] = Counter()
        pending = {}
        texts: dict[str, str] = {}
        for chunk in corpus.chunks:
            text = chunk.embedding_text()
            input_hash = hashlib.sha256((configuration.document_prefix + text).encode("utf-8")).hexdigest()
            key = (chunk.path, positions[chunk.path])
            positions[chunk.path] += 1
            pending[key] = (chunk.id, chunk.section, chunk.content, input_hash)
            if text:
                texts[input_hash] = text

        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            # Keep competing writers from updating the snapshot while embeddings are being generated.
            db.execute("BEGIN IMMEDIATE")
            if not _has_schema(db):
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")

            old_documents = {
                row["path"]: row for row in db.execute("SELECT * FROM documents")
                if not scoped or row["category"] in corpus.categories
            }
            old_chunks = _read_chunks(db, corpus.categories if scoped else None)
            cached = {}
            if texts and not rebuild:
                cached = {
                    row["input_hash"]: _Vector(row["dimension"], row["vector"])
                    for row in db.execute(
                        "SELECT input_hash, dimension, vector FROM chunks "
                        "WHERE configuration = ? AND vector IS NOT NULL", (signature,),
                    )
                    if row["input_hash"] in texts and (
                        expected_dimension is None or row["dimension"] == expected_dimension
                    )
                }
            vectors, generated, dimension = _fill_vectors(texts, cached, provider, expected_dimension)

            documents = {document.path: _document_fields(document) for document in corpus.documents}
            new = changed = reused = 0
            for path, fields in documents.items():
                previous = old_documents.get(path)
                if previous is None or tuple(previous)[1:] != fields:
                    db.execute(
                        """INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?)
                           ON CONFLICT(path) DO UPDATE SET title=excluded.title, category=excluded.category,
                           source=excluded.source, version=excluded.version, profiles=excluded.profiles""",
                        (path, *fields),
                    )

            for path in old_documents.keys() - documents.keys():
                db.execute("DELETE FROM documents WHERE path = ?", (path,))
            removed = old_chunks.keys() - pending.keys()
            db.executemany("DELETE FROM chunks WHERE path = ? AND position = ?", removed)
            if dimension is not None:
                # Other profiles retain their chunks but must refresh vectors from the old dimensional space.
                db.execute(
                    "UPDATE chunks SET dimension = NULL, vector = NULL "
                    "WHERE configuration = ? AND vector IS NOT NULL AND dimension != ?",
                    (signature, dimension),
                )

            for key, fields in pending.items():
                path, _ = key
                vector = vectors.get(fields[-1])
                values = (*key, *fields, configuration.model, signature,
                          vector.dimension if vector else None, vector.data if vector else None)
                previous = old_chunks.get(key)
                if previous is None:
                    new += 1
                elif not rebuild and tuple(previous) == values and tuple(old_documents[path])[1:] == documents[path]:
                    reused += 1
                    continue
                else:
                    changed += 1
                db.execute(
                    """INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(path, position) DO UPDATE SET id=excluded.id, section=excluded.section,
                       content=excluded.content, input_hash=excluded.input_hash, model=excluded.model,
                       configuration=excluded.configuration, dimension=excluded.dimension, vector=excluded.vector""",
                    values,
                )

            return IndexUpdate(
                new, changed, reused, len(removed), generated,
                tuple(vectors[fields[-1]].decode() for fields in pending.values() if fields[-1] in vectors),
            )


def _has_schema(db: sqlite3.Connection) -> bool:
    version, = db.execute("PRAGMA user_version").fetchone()
    if version not in (0, _SCHEMA_VERSION):
        raise sqlite3.DatabaseError(f"Unsupported RAG index schema version: {version}")
    return version == _SCHEMA_VERSION


def _document_fields(document: Document) -> tuple[str, str, str, str | None, str]:
    return document.title, document.category, document.source, document.version, json.dumps(document.profiles)


def _read_chunks(
    db: sqlite3.Connection, categories: tuple[str, ...] | None,
) -> dict[tuple[str, int], sqlite3.Row]:
    sql = "SELECT chunks.* FROM chunks JOIN documents USING (path)"
    if categories is None:
        rows = db.execute(sql)
    elif categories:
        placeholders = ", ".join("?" for _ in categories)
        rows = db.execute(f"{sql} WHERE documents.category IN ({placeholders})", categories)
    else:
        return {}
    return {(row["path"], row["position"]): row for row in rows}


def _fill_vectors(
    texts: dict[str, str],
    cached: dict[str, _Vector],
    provider: EmbeddingProvider,
    expected_dimension: int | None,
) -> tuple[dict[str, _Vector], int, int | None]:
    missing = tuple(key for key in texts if key not in cached)
    if not missing:
        dimension = next(iter(cached.values())).dimension if cached else expected_dimension
        return cached, 0, dimension

    fresh, dimension = _generate_vectors(missing, texts, provider, expected_dimension)
    compatible = {key: vector for key, vector in cached.items() if vector.dimension == dimension}
    stale = tuple(key for key in cached if key not in compatible)
    if stale:
        refreshed, _ = _generate_vectors(stale, texts, provider, dimension)
        fresh.update(refreshed)
    return compatible | fresh, len(fresh), dimension


def _generate_vectors(
    keys: tuple[str, ...],
    texts: dict[str, str],
    provider: EmbeddingProvider,
    expected_dimension: int | None,
) -> tuple[dict[str, _Vector], int]:
    response = provider.embed_documents([texts[key] for key in keys])
    if len(response) != len(keys):
        raise EmbeddingError(f"Expected {len(keys)} document embedding vectors")
    vectors = {key: _Vector.encode(vector) for key, vector in zip(keys, response, strict=True)}
    dimension = expected_dimension if expected_dimension is not None else next(iter(vectors.values())).dimension
    if any(vector.dimension != dimension for vector in vectors.values()):
        raise EmbeddingError(f"Document embeddings must all have {dimension} dimensions")
    return vectors, dimension
