import io
import json
import tempfile
import unittest
from collections import Counter
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from interview_copilot.llm.benchmark import QUESTIONS, TECHNICAL_QUESTIONS
from interview_copilot.rag.cli import run_rag
from interview_copilot.rag.evaluation import DEFAULT_DATASET, load_golden_dataset
from interview_copilot.rag.generation_eval import GENERATION_DATASET, load_generation_questions

ROOT = Path(__file__).resolve().parents[1]


class GenerationDatasetTests(unittest.TestCase):
    def test_dataset_has_reserved_cases_and_novel_questions_with_valid_sources(self):
        knowledge = ROOT / "knowledge"
        questions = load_generation_questions(ROOT / GENERATION_DATASET, knowledge)
        texts = {question.record["question"] for question in questions}
        prior = {question.question for question in load_golden_dataset(ROOT / DEFAULT_DATASET)}
        self.assertEqual(len(texts), 30)
        self.assertFalse(texts.intersection(prior) or texts.intersection((*QUESTIONS, *TECHNICAL_QUESTIONS)))
        self.assertEqual(Counter((question.profile, question.split) for question in questions),
                         {(profile, split): count for profile in ("mobile", "ai", "hybrid")
                          for split, count in (("dev", 6), ("final", 4))})
        self.assertEqual({q.record["coverage"] for q in questions}, {"sufficient", "partial", "absent"})

    def test_reference_validator_rejects_missing_or_ineligible_sections(self):
        source = json.loads((ROOT / GENERATION_DATASET).read_text(encoding="utf-8").splitlines()[0])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dataset.jsonl"
            for record in (
                source | {"references": [source["references"][0] | {"section": "Missing section"}]},
                source | {"profile": "ai"},
            ):
                path.write_text(json.dumps(record) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "invalid local reference"):
                    load_generation_questions(path, ROOT / "knowledge")


class GenerationMatrixTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "output"
        self.dataset = self.root / "dataset.jsonl"
        self.command = ["evaluate-generation", "--output", str(self.output), "--dataset", str(self.dataset)]
        all_rows = (ROOT / GENERATION_DATASET).read_text(encoding="utf-8").splitlines()
        self.dataset.write_text("\n".join((all_rows[0], all_rows[1], all_rows[6])) + "\n", encoding="utf-8")
        self.rows = []

    def fake_answer(self, question, *, profile, strategy, top_k, budget, no_rag, output_json, settings):
        self.rows.append((question, no_rag, settings, profile, top_k, budget))
        record = {
            "answer": "A spoken response", "model_usage": {"reasoning_tokens": 0, "output_tokens": 70},
            "timings_ms": {"generation_total": 10, "first_visible_token": 2, "end_to_end": 12},
            "retrieval_fallback": None,
        }
        output_json.write_text(json.dumps(record), encoding="utf-8")
        return 0

    def test_four_conditions_checkpoint_and_blind_review_exclude_held_out_rows(self):
        with (
            patch("interview_copilot.rag.generation_eval.LLMClient") as llm,
            patch("interview_copilot.rag.generation_eval.run_answer", side_effect=self.fake_answer),
            chdir(ROOT),
            redirect_stdout(io.StringIO()),
        ):
            llm.return_value.warm_model.side_effect = ("loaded-9b", "loaded-27b")
            self.assertEqual(run_rag(self.command), 0)
            self.assertEqual(run_rag(self.command), 0)
        self.assertEqual(llm.call_count, 2)
        self.assertEqual(len(self.rows), 8)
        self.assertEqual([row[1] for row in self.rows[:4]], [True, False, False, True])
        for _, _, settings, profile, top_k, budget in self.rows:
            self.assertEqual((settings.backend, settings.temperature, settings.max_tokens), ("native", 0.0, 384))
            self.assertEqual(settings.disable_thinking, settings.model == "loaded-27b")
            self.assertEqual((profile, top_k, budget), ("mobile", 5, 2000))
        review = self.output / "review.jsonl"
        blind_rows = [json.loads(line) for line in review.read_text(encoding="utf-8").splitlines()]
        self.assertEqual({row["rubric"]["split"] for row in blind_rows}, {"dev"})
        self.assertEqual(len(blind_rows), 8)
        self.assertTrue(all("condition" not in row and "model" not in row for row in blind_rows))
        blind_rows[0].update(met_required_points=[1, 2], present_technical_errors=[1], met_tradeoffs=[])
        review.write_text("\n".join(map(json.dumps, blind_rows)) + "\n", encoding="utf-8")
        with chdir(ROOT), redirect_stdout(io.StringIO()):
            self.assertEqual(run_rag([*self.command, "--ratings", str(review)]), 0)
        scores = json.loads((self.output / "scores.json").read_text(encoding="utf-8"))
        self.assertEqual((scores["reviewed"], scores["pending"]), (1, 7))
        self.assertEqual(scores["scores"][0]["technical_score"], 1 / 3)

    def test_unverified_reasoning_is_rejected_before_checkpoint(self):
        def fake_with_thinking(*args, output_json, **kwargs):
            output_json.write_text(json.dumps({"model_usage": {"reasoning_tokens": 1}}), encoding="utf-8")

        terminal = io.StringIO()
        with (
            patch("interview_copilot.rag.generation_eval.LLMClient") as llm,
            patch("interview_copilot.rag.generation_eval.run_answer", side_effect=fake_with_thinking),
            chdir(ROOT),
            redirect_stdout(io.StringIO()),
            redirect_stderr(terminal),
        ):
            llm.return_value.warm_model.return_value = "loaded-9b"
            with self.assertRaises(SystemExit) as stopped:
                run_rag(self.command)
            self.assertEqual(stopped.exception.code, 1)
            self.assertIn("cannot verify zero reasoning tokens", terminal.getvalue())
        self.assertEqual(list((self.output / "runs").glob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
