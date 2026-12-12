"""Reproduce the corpus gate and formatting probes, then join reviews to Inspector measurements."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import Counter, defaultdict
from contextlib import aclosing
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

import httpx2

from interview_copilot.adaptive_question import understand_question
from interview_copilot.llm.client import LLMClient
from interview_copilot.rag.adaptive import _BROAD, _SCAFFOLD, _matches, _terms, select_evidence
from interview_copilot.rag.inspection import GenerationInspection, export_inspection
from interview_copilot.rag.live_answer import LiveAnswerSession, stream_live_answer
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.retrieval import DEFAULT_TOP_K, SearchHit
from interview_copilot.rag.search import RetrievalResult, ingest_technical_knowledge
from interview_copilot.rag.token_count import DEFAULT_ESTIMATE_BYTES_PER_TOKEN, EstimatedTokenCounter, TokenRuntime, token_runtime
from interview_copilot.transcription.source import TranscriptionEvent

from run import HERE, PRIOR, ROOT, assert_model_ready, dataset, digest, manual_hits, settings

FENCE = re.compile(r"```(?:json)?[ \t]*\n(.*?)\n```", re.I | re.S)


def whole_json(text: str) -> str | None:
    text = text.strip()
    if match := FENCE.fullmatch(text):
        text = match[1]
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    return None


def gate_trace() -> dict:
    corpus = ingest_technical_knowledge(ROOT / "knowledge", profile="mobile")
    by_id = {chunk.id: chunk for chunk in corpus.chunks}
    traces = {}
    for number in (2, 3, 4):
        path = PRIOR / f"q{number:02d}-rag.json"
        report = json.loads(path.read_bytes())
        plan = understand_question(report["question"]["interpreted"])
        assert len(plan.intents) == 1 and not plan.personal and not plan.intents[0].concept
        intent = plan.intents[0]
        anchors = (_terms(intent.query) - _SCAFFOLD) or (_terms(plan.question) - _SCAFFOLD)
        specific = anchors - _BROAD or anchors
        ranking = report["retrieval"]["queries"][0]["candidates"]
        hits = tuple(SearchHit(by_id[row["id"]], row["score"]) for row in ranking)
        selected = select_evidence(hits, plan, top_k=DEFAULT_TOP_K)
        observed = {row["id"]: row for row in report["retrieval"]["chunks"]}
        assert {hit.chunk.id for hit in selected} == {item["id"] for item in observed.values() if item["selected"]}
        candidates = []
        for hit, entry in zip(hits, ranking, strict=True):
            heading = _terms(hit.chunk.title) | _terms(hit.chunk.section)
            body = _terms(hit.chunk.content)
            shared = anchors & (heading | body)
            enough = len(anchors) == 1 or len(shared) > 1
            predicates = {"heading_anchor": bool(heading & anchors), "body_specific_anchor": bool(body & specific),
                          "enough_distinct_anchors": enough}
            assert all(predicates.values()) == _matches(hit, intent, plan.question)
            row = observed[hit.chunk.id]
            candidates.append({
                "rank": entry["rank"], "score": entry["score"], "id": hit.chunk.id, "path": hit.chunk.path,
                "section": hit.chunk.section, "heading_overlap": sorted(heading & anchors),
                "body_specific_overlap": sorted(body & specific), "combined_overlap": sorted(shared),
                "missing_predicates": [name for name, value in predicates.items() if not value],
                "selected": row["selected"], "included_label": row["label"],
                "partial": row.get("partial"), "context_reason": row["context_reason"],
                "cited": hit.chunk.id in report["retrieval"]["cited_chunk_ids"],
            })
        traces[f"q{number:02d}"] = {
            "prior_artifact": path.relative_to(ROOT).as_posix(), "query": plan.question,
            "intent": intent.kind, "anchors": sorted(anchors), "specific": sorted(specific),
            "candidates": candidates, "technical_context_empty": not report["prompt"]["technical_context"],
        }
    return traces


async def format_probe() -> list[dict]:
    case = dataset()["tr-json-format"]
    channel_case = dataset()["tr-channels"]
    plan = json.loads((HERE / "PLAN.json").read_bytes())
    hits = manual_hits(channel_case, plan["manual_sections"]["tr-channels"])
    profile = load_profiles(ROOT / "knowledge")["mobile"]
    config = settings()
    runtime = TokenRuntime(EstimatedTokenCounter(), 8192, config.model)
    bare = '{"answer":"One request; one result.","fixture":true}'
    variants = [
        ("object-without-evidence", False, bare, bare),
        ("object-and-citation", True, bare + "\n<citations>E1</citations>", bare),
        ("fenced-array-and-citation", True, '```json\n["answer"]\n```\n<citations>E1</citations>',
         '```json\n["answer"]\n```'),
        ("prose-with-braces", True, "One result, for example {value}.\n<citations>E1</citations>",
         "One result, for example {value}."),
    ]
    rows = []
    for case_id, use_evidence, raw, expected in variants:
        session = LiveAnswerSession(config, profile, runtime, (lambda _: RetrievalResult("bm25", hits)) if use_evidence else None)
        inspector = GenerationInspection("fixture", case["id"], case_id, {}, "mobile", "natural", config.api_key)
        with patch("interview_copilot.rag.live_answer.select_evidence", return_value=hits):
            answer = session.prepare((TranscriptionEvent("final", "fixture", case["question"], 0),), inspector=inspector)

        def reply(_):
            frames = [
                {"type": "reasoning.delta", "content": "synthetic-private-thinking"},
                *({"type": "message.delta", "content": raw[i:i + 7]} for i in range(0, len(raw), 7)),
                {"type": "chat.end", "result": {"stats": {}}},
            ]
            return httpx2.Response(200, headers={"Content-Type": "text/event-stream"},
                                   content="".join(f"data: {json.dumps(item)}\n\n" for item in frames).encode())

        client = LLMClient(config)
        client.__dict__["_async_http"] = httpx2.AsyncClient(transport=httpx2.MockTransport(reply), **client._http_options())
        try:
            async with aclosing(stream_live_answer(answer, client, perf_counter(), None, inspector=inspector)) as stream:
                visible = "".join([piece async for piece in stream])
        finally:
            await client.aclose()
        snapshot = json.loads(inspector.to_json())
        output = snapshot["output"]
        assert output["raw_visible_model_text"] == raw and visible.strip() == expected
        assert "synthetic-private-thinking" not in inspector.to_json()
        rows.append({
            "case": case_id, "input_origin": "injected_sse_message_delta", "inference_called": False,
            "raw": raw, "processed": visible, "raw_json_before_citation": whole_json(raw.partition("\n<citations>")[0]),
            "processed_json": whole_json(visible), "transformations": output["transformations"],
        })
    return rows


def review_summary(results: Path, reviews_path: Path) -> dict:
    manifest = json.loads((results / "manifest.json").read_bytes())
    for name, checksum in manifest["inputs_sha256"].items():
        assert digest(HERE / name) == checksum
    cases = dataset()
    reviews = [json.loads(line) for line in reviews_path.read_text().splitlines()]
    by_id = {item["id"]: item for item in reviews}
    assert len(by_id) == len(reviews) == len(manifest["records"])
    rows = []
    read = defaultdict(list)
    for record in manifest["records"]:
        infer = record["origin"] == "new"
        path = (results if infer else ROOT) / record["artifact"]
        assert digest(path) == record["sha256"]
        result = json.loads(path.read_bytes())
        verdict = by_id[record["id"]]
        case = cases[record["case_id"]]
        assert case["split"] != "reserved"
        mandatory = set(case["required"])
        if case["id"] == "tr-professional":
            mandatory = {"c3"} if record["condition"] == "adaptive-no-professional" else {"c1", "c2"}
        coverage = set(verdict["covered"])
        assert coverage <= mandatory and len(coverage) == len(verdict["covered"])
        assert set(verdict["errors"]) <= set(case["penalize"])
        assert all(verdict[metric] in (0, 1, 2) for metric in ("accuracy", "relevance", "naturalness"))
        assert verdict["grounding"] in ("adequate", "partial", "unsupported", "not_applicable")
        output = result["output"]
        format_ok = whole_json(output["processed_text"]) is None
        latency = result["latency_ms"]
        retrieval = result["retrieval"]
        if infer:
            included = result["evaluation"]["included"]
        else:
            included = [hit for hit in retrieval["chunks"] if hit["label"] is not None]
        passed = coverage == mandatory and not verdict["errors"] and verdict["accuracy"] == verdict["relevance"] == 2
        passed &= verdict["naturalness"] >= 1 and verdict["grounding"] != "unsupported" and format_ok
        row = {
            **record, "split": case["split"], "coverage": [len(coverage), len(mandatory)],
            "format_ok": format_ok, "acceptance": passed, **verdict,
            "first_visible_ms": latency["first_visible"], "end_to_end_ms": latency["end_to_end"],
            "tokens_input": result["tokens"]["input"]["tokens"], "tokens_output": result["tokens"]["output"]["tokens"],
            "chunks_included": len(included), "professional_count": len(retrieval["professional_records_included"]),
        }
        rows.append(row)
        read[f"{record['origin']}:{record['condition']}"].append(row)
    groups = {}
    for name, items in read.items():
        groups[name] = {
            "n": len(items), "accepted": sum(r["acceptance"] for r in items),
            "coverage": [sum(r["coverage"][i] for r in items) for i in (0, 1)],
            "listed_error_flags": sum(len(r["errors"]) for r in items),
            "additional_error_flags": sum(len(r["other_errors"]) for r in items),
            "relevance": dict(Counter(r["relevance"] for r in items)),
            "accuracy": dict(Counter(r["accuracy"] for r in items)),
            "grounding": dict(Counter(r["grounding"] for r in items)),
            "naturalness": dict(Counter(r["naturalness"] for r in items)),
            "format_ok": sum(r["format_ok"] for r in items),
            "median_first_visible_ms": median(r["first_visible_ms"] for r in items),
            "median_end_to_end_ms": median(r["end_to_end_ms"] for r in items),
            "median_input_tokens": median(r["tokens_input"] for r in items),
        }
    return {"review_method": "single_agent_assisted_review", "deterministic": ["counts", "whole_json", "token_usage", "latency"],
            "groups": groups, "rows": rows}


def measure_context_tokens(results: Path) -> dict:
    """Tokenize the exact saved blocks on the same local instance without calling chat."""
    manifest = json.loads((results / "manifest.json").read_bytes())
    config = settings()
    assert_model_ready(config)
    rows = {}
    with token_runtime(config, window_cap=8192, estimate_bytes_per_token=DEFAULT_ESTIMATE_BYTES_PER_TOKEN) as runtime:
        if runtime.counter.method.startswith("estimate"):
            raise RuntimeError("The exact local model tokenizer is unavailable")
        for record in manifest["records"]:
            path = (results if record["origin"] == "new" else ROOT) / record["artifact"]
            assert digest(path) == record["sha256"]
            value = json.loads(path.read_bytes())
            rows[record["id"]] = {
                "technical": runtime.counter.count_text(value["prompt"]["technical_context"] or ""),
                "professional": runtime.counter.count_text(value["prompt"]["professional_context"] or ""),
                "total_input_backend": value["tokens"]["input"]["tokens"],
            }
        return {"method": runtime.counter.method, "measured_separately": True,
                "generation_calls": 0, "rows": rows}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="new directory for analysis files")
    parser.add_argument("--results", type=Path)
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--tokenize-context", action="store_true", help="measure saved context with the loaded local tokenizer")
    args = parser.parse_args()
    if bool(args.results) != bool(args.reviews):
        parser.error("--results and --reviews must be supplied together")
    if args.tokenize_context and not args.results:
        parser.error("--tokenize-context requires --results and --reviews")
    args.out.mkdir(mode=0o700, parents=True)
    evidence = {"adaptive": gate_trace(), "format_probes": await format_probe()}
    export_inspection(args.out / "evidence.json", json.dumps(evidence, indent=2, ensure_ascii=False))
    if args.results:
        summary = review_summary(args.results, args.reviews)
        export_inspection(args.out / "summary.json", json.dumps(summary, indent=2, ensure_ascii=False))
    if args.tokenize_context:
        tokens = await asyncio.to_thread(measure_context_tokens, args.results)
        export_inspection(args.out / "context-tokens.json", json.dumps(tokens, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
