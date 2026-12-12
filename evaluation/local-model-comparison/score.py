"""Join the frozen qualitative scores to model identity after review."""

import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rows(name):
    return [json.loads(line) for line in (HERE / name).read_text().splitlines()]


def score():
    dataset = {case["id"]: case for case in rows("dataset.jsonl")}
    key = json.loads((HERE / "review-key.json").read_text())
    review = rows("review.jsonl")
    assert len(review) == len({row["id"] for row in review}) == 20
    assert {row["id"] for row in review} == set(key)
    joined = {"9b": {}, "27b": {}}
    totals = {"9b": Counter(), "27b": Counter()}
    for row in review:
        identity = key[row["id"]]
        model, case_id = identity["model"], identity["case"]
        case = dataset[case_id]
        required = set(case["required"]) if case_id != "tr-professional" else {"c3"}
        assert set(row["covered"]) <= required and set(row["rubric_errors"]) <= set(case["penalize"])
        assert len(row["covered"]) == len(set(row["covered"]))
        totals[model]["covered"] += len(row["covered"])
        totals[model]["required"] += len(required)
        for dimension in ("accuracy", "relevance", "naturalness", "concision", "style", "english"):
            assert row[dimension] in (0, 1, 2)
            totals[model][dimension] += row[dimension]
        for dimension in ("rubric_errors", "incorrect_claims", "contradictions", "professional_failures"):
            totals[model][dimension] += len(row[dimension])
            totals[model][dimension + "_responses"] += bool(row[dimension])
        joined[model][case_id] = row | {"required_count": len(required), "artifact": identity["artifact"]}
    return {"totals": totals, "cases": joined}


if __name__ == "__main__":
    (HERE / "scores-by-model.json").write_text(json.dumps(score(), indent=2, ensure_ascii=False) + "\n")
