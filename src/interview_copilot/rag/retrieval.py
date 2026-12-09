"""In-memory lexical search over the local interview knowledge base."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from math import log1p
from typing import Protocol

from .ingestion import Chunk

DEFAULT_TOP_K = 5

_WORD = re.compile(r"\b_*[^\W_]\w*")
_COMPOUND_BOUNDARY = re.compile(r"_+|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def tokenize(text: str) -> tuple[str, ...]:
    """Case-fold words while keeping identifier spellings such as bloc_concurrency."""
    return tuple(word.casefold() for word in _WORD.findall(text))


def _index_terms(text: str) -> Iterator[str]:
    for word in _WORD.findall(text):
        yield word.casefold()
        # A query like "method channel" can also find an exact MethodChannel identifier.
        parts = _COMPOUND_BOUNDARY.split(word)
        if len(parts) > 1:
            yield from (part.casefold() for part in parts if part)


@dataclass(frozen=True, slots=True)
class SearchHit:
    chunk: Chunk
    score: float


@dataclass(frozen=True, slots=True)
class SearchResults:
    hits: tuple[SearchHit, ...]
    searched_chunks: int


class Retriever(Protocol):
    def search(self, query: str, *, profile: str | None = None, top_k: int = DEFAULT_TOP_K) -> SearchResults:
        """Return the highest-ranked hits among the chunks eligible for the profile."""
        ...


class BM25Retriever:
    """Rank chunks using BM25 over tokens from their title, section, and content."""

    def __init__(self, chunks: Iterable[Chunk]) -> None:
        self._chunks = tuple(chunks)
        self._lengths: list[int] = []
        self._postings: dict[str, dict[int, int]] = defaultdict(dict)
        self._members: dict[str, set[int]] = defaultdict(set)
        self._profile_lengths: Counter[str] = Counter()

        for index, chunk in enumerate(self._chunks):
            terms = Counter(_index_terms(" ".join((chunk.title, chunk.section, chunk.content))))
            length = sum(terms.values())
            self._lengths.append(length)
            for term, frequency in terms.items():
                self._postings[term][index] = frequency
            for profile in set(chunk.profiles):
                self._members[profile].add(index)
                self._profile_lengths[profile] += length

        self._total_length = sum(self._lengths)

    def search(self, query: str, *, profile: str | None = None, top_k: int = DEFAULT_TOP_K) -> SearchResults:
        if type(top_k) is not int or top_k <= 0:
            raise ValueError("top_k must be a positive integer")

        members = None if profile is None else self._members.get(profile, set())
        searched_chunks = len(self._chunks) if members is None else len(members)
        terms = sorted(set(tokenize(query)))
        if not searched_chunks or not terms:
            return SearchResults((), searched_chunks)

        total_length = self._total_length if profile is None else self._profile_lengths[profile]
        if not total_length:
            return SearchResults((), searched_chunks)
        average_length = total_length / searched_chunks
        scores: dict[int, float] = defaultdict(float)
        k1 = 1.5
        b = 0.75

        for term in terms:
            postings = self._postings.get(term, {})
            if members is not None:
                postings = {index: frequency for index, frequency in postings.items() if index in members}
            doc_frequency = len(postings)
            if not doc_frequency:
                continue
            idf = log1p((searched_chunks - doc_frequency + 0.5) / (doc_frequency + 0.5))
            for index, frequency in postings.items():
                length_weight = 1 - b + b * self._lengths[index] / average_length
                scores[index] += idf * frequency * (k1 + 1) / (frequency + k1 * length_weight)

        ranked = sorted(scores, key=lambda index: (-scores[index], self._chunks[index].path, self._chunks[index].id))
        hits = tuple(SearchHit(self._chunks[index], scores[index]) for index in ranked[:top_k])
        return SearchResults(hits, searched_chunks)
