"""Section-level retrieval evaluation against manually labeled questions."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import islice
from math import log2
from pathlib import Path
from statistics import fmean, median
from time import perf_counter

from .ingestion import Chunk
from .retrieval import Retriever

DEFAULT_DATASET = Path("evaluation/retrieval_golden.jsonl")
STRATEGIES = ("bm25", "semantic", "hybrid")
SPLITS = ("dev", "final", "all")

type SectionKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class SectionJudgment:
    path: str
    section: str
    relevance: int

    @property
    def key(self) -> SectionKey:
        return self.path, self.section


@dataclass(frozen=True, slots=True)
class GoldenQuestion:
    id: str
    profile: str
    split: str
    question: str
    difficulty: str
    query_type: str
    expected: tuple[SectionJudgment, ...]
    unanswerable: bool


def load_golden_dataset(path: Path) -> tuple[GoldenQuestion, ...]:
    questions = []
    seen = set()
    with path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                question = _decode_question(json.loads(line))
                if question.id in seen:
                    raise ValueError(f"duplicate question ID {question.id!r}")
            except ValueError as error:
                raise ValueError(f"{path}:{line_number}: {error}") from error
            seen.add(question.id)
            questions.append(question)
    if not questions:
        raise ValueError(f"{path}: no evaluation questions")
    return tuple(questions)


def _decode_question(record: object) -> GoldenQuestion:
    fields = ("id", "profile", "split", "question", "difficulty", "query_type")
    values = _strings(record, fields)
    assert isinstance(record, dict)
    if record["split"] not in ("dev", "final"):
        raise ValueError("split must be 'dev' or 'final'")
    if record["difficulty"] not in ("easy", "medium", "hard"):
        raise ValueError("difficulty must be 'easy', 'medium', or 'hard'")
    if record["query_type"] not in ("conceptual", "scenario", "term", "paraphrase", "complex", "out_of_scope"):
        raise ValueError("invalid query_type")
    labels = record.get("expected")
    unanswerable = record.get("unanswerable")
    if not isinstance(labels, list) or type(unanswerable) is not bool or bool(labels) == unanswerable:
        raise ValueError("expected must be a nonempty list for covered questions and empty for unanswerable ones")
    expected = []
    seen = set()
    for label in labels:
        key = _strings(label, ("path", "section"))
        relevance = label.get("relevance", 2)
        if type(relevance) is not int or relevance not in (1, 2):
            raise ValueError("relevance must be 1 (supporting) or 2 (direct)")
        if key in seen:
            raise ValueError(f"duplicate expected section {key!r}")
        seen.add(key)
        expected.append(SectionJudgment(*key, relevance))
    return GoldenQuestion(*values, tuple(expected), unanswerable)


def _strings(record: object, fields: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(record, dict):
        raise ValueError("expected a JSON object")
    for field in fields:
        value = record.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a nonempty string")
    return tuple(record[field] for field in fields)


def validate_references(questions: Iterable[GoldenQuestion], chunks: Iterable[Chunk]) -> None:
    eligible = {(profile, chunk.path, chunk.section) for chunk in chunks for profile in chunk.profiles}
    for question in questions:
        for judgment in question.expected:
            if (question.profile, *judgment.key) not in eligible:
                raise ValueError(
                    f"{question.id}: {judgment.path!r} / {judgment.section!r} "
                    f"is absent or unavailable for profile {question.profile!r}"
                )


@dataclass(frozen=True, slots=True)
class RankingMetrics:
    hit_rate: float
    precision: float
    recall: float
    mrr: float
    ndcg: float


def score_ranking(
    ranking: Iterable[SectionKey], relevance: Mapping[SectionKey, int], top_k: int,
) -> RankingMetrics:
    """Score ranks through K. Repeated sections consume slots and earn credit once."""
    if type(top_k) is not int or top_k < 1:
        raise ValueError("top_k must be a positive integer")
    if not relevance:
        raise ValueError("ranking metrics require at least one labeled relevant section")
    seen = set()
    gains = []
    for key in islice(ranking, top_k):
        gains.append(relevance.get(key, 0) if key not in seen else 0)
        seen.add(key)

    matches = sum(gain > 0 for gain in gains)
    first = next((rank for rank, gain in enumerate(gains, start=1) if gain > 0), None)
    ideal = sorted(relevance.values(), reverse=True)[:top_k]
    return RankingMetrics(
        float(matches > 0), matches / top_k, matches / len(relevance),
        1 / first if first is not None else 0.0, _dcg(gains) / _dcg(ideal),
    )


def _dcg(gains: Iterable[int]) -> float:
    return sum((2 ** gain - 1) / log2(rank + 1) for rank, gain in enumerate(gains, start=1))


@dataclass(frozen=True, slots=True)
class RankedChunk:
    rank: int
    chunk_id: str
    path: str
    section: str
    score: float
    relevance: int | None


@dataclass(frozen=True, slots=True)
class QuestionResult:
    question: GoldenQuestion
    latency_ms: float
    ranking: tuple[RankedChunk, ...]
    metrics_at_k: dict[int, RankingMetrics]


@dataclass(frozen=True, slots=True)
class LatencySummary:
    mean_ms: float
    p50_ms: float
    p95_ms: float


@dataclass(frozen=True, slots=True)
class StrategyResult:
    metrics_at_k: dict[int, RankingMetrics | None]
    latency: LatencySummary
    covered_questions: int
    uncovered_questions: int
    uncovered_with_results: int
    questions: tuple[QuestionResult, ...]

    def worst(self, top_k: int, limit: int = 3) -> tuple[QuestionResult, ...]:
        covered = (result for result in self.questions if result.metrics_at_k)

        def rank(result: QuestionResult) -> tuple[float, float, str]:
            metrics = result.metrics_at_k[top_k]
            return metrics.recall, metrics.ndcg, result.question.id

        return tuple(sorted(covered, key=rank)[:limit])


def evaluate_retrievers(
    questions: Iterable[GoldenQuestion],
    retrievers: Mapping[str, Retriever],
    *,
    profile: str,
    split: str,
    top_ks: Sequence[int],
) -> dict[str, StrategyResult]:
    if not top_ks or any(type(k) is not int or k < 1 for k in top_ks):
        raise ValueError("top-k values must be positive integers")
    if split not in SPLITS:
        raise ValueError(f"Unknown evaluation split {split!r}")
    if not retrievers:
        raise ValueError("Select at least one retrieval strategy")
    selected = tuple(
        question for question in questions if question.profile == profile and (split == "all" or question.split == split)
    )
    if not selected:
        raise ValueError(f"No evaluation questions for profile {profile!r} and split {split!r}")

    top_ks = sorted(set(top_ks))
    strategies = tuple(retrievers)
    by_strategy: dict[str, list[QuestionResult]] = {name: [] for name in strategies}
    for index, question in enumerate(selected):
        # Rotate request order so one embedding strategy does not always run first.
        offset = index % len(strategies)
        for name in strategies[offset:] + strategies[:offset]:
            by_strategy[name].append(_evaluate_question(question, retrievers[name], top_ks))
    return {name: _summarize(results, top_ks) for name, results in by_strategy.items()}


def _evaluate_question(question: GoldenQuestion, retriever: Retriever, top_ks: Sequence[int]) -> QuestionResult:
    started = perf_counter()
    results = retriever.search(question.question, profile=question.profile, top_k=top_ks[-1])
    latency_ms = (perf_counter() - started) * 1000
    relevance = {label.key: label.relevance for label in question.expected}
    remaining = relevance.copy()
    ranking = tuple(
        RankedChunk(
            rank, hit.chunk.id, hit.chunk.path, hit.chunk.section, hit.score,
            None if question.unanswerable else remaining.pop((hit.chunk.path, hit.chunk.section), 0),
        )
        for rank, hit in enumerate(results.hits[:top_ks[-1]], start=1)
    )
    sections = tuple((hit.path, hit.section) for hit in ranking)
    metrics = {k: score_ranking(sections, relevance, k) for k in top_ks} if not question.unanswerable else {}
    return QuestionResult(question, latency_ms, ranking, metrics)


def _summarize(results: list[QuestionResult], top_ks: Sequence[int]) -> StrategyResult:
    covered = [result for result in results if not result.question.unanswerable]
    uncovered = [result for result in results if result.question.unanswerable]
    metrics = {}
    for k in top_ks:
        per_question = [result.metrics_at_k[k] for result in covered]
        metrics[k] = RankingMetrics(
            fmean(result.hit_rate for result in per_question),
            fmean(result.precision for result in per_question),
            fmean(result.recall for result in per_question),
            fmean(result.mrr for result in per_question),
            fmean(result.ndcg for result in per_question),
        ) if per_question else None
    times = sorted(result.latency_ms for result in results)
    position = (len(times) - 1) * 0.95
    lower = int(position)
    p95 = times[lower] + (times[min(lower + 1, len(times) - 1)] - times[lower]) * (position - lower)
    return StrategyResult(
        metrics, LatencySummary(fmean(times), median(times), p95), len(covered), len(uncovered),
        sum(bool(result.ranking) for result in uncovered), tuple(results),
    )
