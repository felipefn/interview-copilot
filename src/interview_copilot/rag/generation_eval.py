"""Run a fixed local generation matrix and prepare rubric-based blind review."""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Iterator
from contextlib import closing, redirect_stdout
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import fmean, median
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from ..config import Settings
from ..llm.client import LLMClient
from .answer import run_answer
from .context import DEFAULT_CONTEXT_BUDGET
from .ingestion import ingest_knowledge
from .retrieval import DEFAULT_TOP_K

GENERATION_DATASET = Path("evaluation/generation_golden.jsonl")
_PROFILES = ("mobile", "ai", "hybrid")
_MODELS = (("9b", "qwen3.5-9b-mlx", False), ("27b", "qwen/qwen3.8-27b", True))
_CRITERIA = ("required_points", "technical_errors", "expected_tradeoffs")
_RATINGS = ("met_required_points", "present_technical_errors", "met_tradeoffs")
_TIMINGS = ("first_visible_token", "generation_total", "end_to_end")


@dataclass(frozen=True, slots=True)
class GenerationQuestion:
    id: str
    profile: str
    split: str
    record: dict


def _jsonl(path: Path) -> Iterator[tuple[int, dict]]:
    with path.open(encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("expected an object")
            except ValueError as error:
                raise ValueError(f"{path}:{line_number}: {error}") from error
            yield line_number, row


def load_generation_questions(path: Path, knowledge: Path) -> tuple[GenerationQuestion, ...]:
    eligible = {
        (profile, chunk.path, chunk.section, chunk.source)
        for chunk in ingest_knowledge(knowledge).chunks for profile in chunk.profiles
    }
    questions = []
    seen = set()
    for line, row in _jsonl(path):
        label = f"{path}:{line}"
        for field in ("id", "profile", "split", "question", "difficulty", "category", "coverage"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"{label}: {field} must be a nonempty string")
        if row["id"] in seen:
            raise ValueError(f"{label}: duplicate question ID {row['id']!r}")
        if row["profile"] not in _PROFILES or row["split"] not in ("dev", "final"):
            raise ValueError(f"{label}: invalid profile or split")
        if row["difficulty"] not in ("easy", "medium", "hard") or row["coverage"] not in ("sufficient", "partial", "absent"):
            raise ValueError(f"{label}: invalid difficulty or coverage")
        for field in _CRITERIA:
            values = row.get(field)
            if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
                raise ValueError(f"{label}: {field} must be an array of nonempty strings")
            if field != "expected_tradeoffs" and not values:
                raise ValueError(f"{label}: {field} must include at least one criterion")
        references = row.get("references")
        if not isinstance(references, list) or not references:
            raise ValueError(f"{label}: include at least one reference")
        local = False
        for reference in references:
            url = reference.get("url") if isinstance(reference, dict) else None
            if not isinstance(url, str) or not url.startswith("https://") or not urlsplit(url).hostname:
                raise ValueError(f"{label}: references must include a verifiable HTTPS URL")
            if "path" in reference or "section" in reference:
                if not all(isinstance(reference.get(field), str) for field in ("path", "section")):
                    raise ValueError(f"{label}: local references must include a path and section")
                key = (row["profile"], reference.get("path"), reference.get("section"), url)
                if key not in eligible:
                    raise ValueError(f"{label}: invalid local reference {reference!r}")
                local = True
        if local != (row["coverage"] != "absent"):
            raise ValueError(f"{label}: local references must match the stated coverage")
        seen.add(row["id"])
        questions.append(GenerationQuestion(row["id"], row["profile"], row["split"], row))
    if not questions:
        raise ValueError(f"{path}: no generation questions")
    return tuple(questions)


def run_generation_evaluation(dataset: Path, output: Path, split: str) -> int:
    questions = [
        question for question in load_generation_questions(dataset, Path("knowledge"))
        if split == "all" or question.split == split
    ]
    if not questions:
        raise ValueError(f"No generation questions for split {split!r}")
    sha = hashlib.sha256(dataset.read_bytes()).hexdigest()
    base = Settings.from_env()
    manifest = {
        "dataset_sha256": sha, "split": split, "models": [list(model) for model in _MODELS],
        "temperature": 0.0, "max_output_tokens": 384, "thinking": "off", "backend": "native",
        "top_k": DEFAULT_TOP_K, "context_budget": DEFAULT_CONTEXT_BUDGET, "embedding_model": base.embedding_model,
    }
    output.mkdir(parents=True, exist_ok=True)
    manifest_path = output / "manifest.json"
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
        raise ValueError("The output directory belongs to a different generation matrix or dataset")
    _write_json(manifest_path, manifest)
    cases = output / "runs"
    cases.mkdir(exist_ok=True)
    completed = []
    with TemporaryDirectory(prefix="generation-eval-", dir=output) as temp:
        scratch = Path(temp) / "answer.json"
        for model_label, model, disable_thinking in _MODELS:
            settings = replace(base, model=model, backend="native", temperature=0.0, max_tokens=384,
                               disable_thinking=disable_thinking)
            plan = [
                (question, rag, _review_id(sha, question.id, f"{model_label}-{'rag' if rag else 'plain'}"))
                for index, question in enumerate(questions) for rag in ((False, True) if index % 2 == 0 else (True, False))
            ]
            if any(not (cases / f"{review_id}.json").exists() for _, _, review_id in plan):
                with closing(LLMClient(settings)) as client:
                    settings = replace(settings, model=client.warm_model())
            for question, rag, review_id in plan:
                path = cases / f"{review_id}.json"
                if path.exists():
                    completed.append(json.loads(path.read_text(encoding="utf-8")))
                    continue
                condition = f"{model_label}-{'rag' if rag else 'plain'}"
                print(f"{condition} | {question.id}", flush=True)
                with redirect_stdout(io.StringIO()):
                    status = run_answer(
                        question.record["question"], profile=question.profile, strategy=None, top_k=DEFAULT_TOP_K,
                        budget=DEFAULT_CONTEXT_BUDGET, no_rag=not rag, output_json=scratch, settings=settings,
                    )
                if status:
                    raise ValueError(f"{condition} / {question.id}: generation failed with exit code {status}")
                answer = json.loads(scratch.read_text(encoding="utf-8"))
                usage = answer["model_usage"]
                if type(usage["reasoning_tokens"]) is not int or usage["reasoning_tokens"] != 0:
                    raise ValueError(f"{condition} / {question.id}: cannot verify zero reasoning tokens")
                if type(usage.get("output_tokens")) is not int or not 1 <= usage["output_tokens"] <= settings.max_tokens:
                    raise ValueError(f"{condition} / {question.id}: invalid output token count")
                if answer["retrieval_fallback"]:
                    raise ValueError(f"{condition} / {question.id}: {answer['retrieval_fallback']}")
                row = {
                    "review_id": review_id, "question_id": question.id, "split": question.split,
                    "condition": condition, "rag": rag, "generation": answer,
                }
                _write_json(path, row)
                completed.append(row)
    _write_json(output / "summary.json", _summarize(completed))
    _write_review(output / "review.jsonl", completed, questions)
    print(f"{len(completed)} generations | Results: {output / 'summary.json'} | Blind review: {output / 'review.jsonl'}")
    return 0


def _review_id(sha: str, question_id: str, condition: str) -> str:
    return hashlib.sha256(f"{sha}:{question_id}:{condition}".encode()).hexdigest()[:16]


def _write_json(path: Path, value: object) -> None:
    _write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _write_text(path: Path, text: str) -> None:
    # A completed run is restartable even if the process stops during another generation.
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _summarize(completed: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in completed:
        groups.setdefault((row["split"], row["condition"]), []).append(row["generation"])
    return [{
        "split": split, "condition": condition, "generations": len(rows),
        "median_ms": {
            metric: median(valid) if (valid := [row["timings_ms"][metric] for row in rows
                                                if row["timings_ms"][metric] is not None]) else None
            for metric in _TIMINGS
        },
        "median_output_tokens": median(row["model_usage"]["output_tokens"] for row in rows),
    } for (split, condition), rows in sorted(groups.items())]


def _write_review(path: Path, completed: list[dict], questions: list[GenerationQuestion]) -> None:
    if path.exists():
        return  # Keep ratings the reviewer may already have entered.
    by_id = {question.id: question for question in questions}
    lines = []
    for row in sorted(completed, key=lambda row: row["review_id"]):
        review = {
            "review_id": row["review_id"], "rubric": by_id[row["question_id"]].record,
            "answer": row["generation"]["answer"], **dict.fromkeys(_RATINGS),
        }
        lines.append(json.dumps(review, ensure_ascii=False))
    _write_text(path, "\n".join(lines) + "\n")


def score_generation_evaluation(dataset: Path, output: Path, ratings: Path) -> int:
    questions = {question.id: question for question in load_generation_questions(dataset, Path("knowledge"))}
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    if manifest["dataset_sha256"] != hashlib.sha256(dataset.read_bytes()).hexdigest():
        raise ValueError("Ratings must use the original dataset and rubric")
    runs = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in (output / "runs").glob("*.json")}
    scores = []
    seen = set()
    for line, review in _jsonl(ratings):
        review_id = review.get("review_id")
        if not isinstance(review_id, str) or review_id not in runs or review_id in seen:
            raise ValueError(f"{ratings}:{line}: unknown or duplicate review ID")
        seen.add(review_id)
        if all(review.get(field) is None for field in _RATINGS):
            continue
        run = runs[review_id]
        question = questions[run["question_id"]]
        expected = tuple(len(question.record[field]) for field in _CRITERIA)
        met, errors, tradeoffs = (
            _review_marks(review.get(field), size, field) for field, size in zip(_RATINGS, expected, strict=True)
        )
        scores.append({
            "review_id": review_id, "question_id": question.id, "split": question.split, "condition": run["condition"],
            "technical_score": max(0, met - errors) / expected[0],
            "required_points_met": met, "technical_errors_present": errors, "tradeoffs_met": tradeoffs,
        })
    groups: dict[tuple[str, str], list[dict]] = {}
    for score in scores:
        groups.setdefault((score["split"], score["condition"]), []).append(score)
    summary = [{
        "split": split, "condition": condition, "reviewed": len(graded),
        "mean_technical_score": fmean(score["technical_score"] for score in graded),
    } for (split, condition), graded in sorted(groups.items())]
    _write_json(output / "scores.json", {
        "reviewed": len(scores), "pending": len(runs) - len(scores), "summary": summary, "scores": scores,
    })
    print(f"Reviewed: {len(scores)}/{len(runs)} | Scores: {output / 'scores.json'}")
    return 0


def _review_marks(values: object, size: int, field: str) -> int:
    if not isinstance(values, list) or any(type(value) is not int or not 1 <= value <= size for value in values):
        raise ValueError(f"{field} must list 1-based rubric items from 1 to {size}, or be empty")
    if len(set(values)) != len(values):
        raise ValueError(f"{field} contains repeated rubric items")
    return len(values)
