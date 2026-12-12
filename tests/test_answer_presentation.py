import argparse
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from interview_copilot.adaptive_question import AnswerStyle, understand_question
from interview_copilot.answer_presentation import (
    AnswerPresentation, EnglishLevel, PresentedQuestion, TechnicalDepth, add_presentation_arguments,
)
from interview_copilot.rag.answer_prompt import format_answer_messages
from interview_copilot.rag.cli import run_rag
from interview_copilot.rag.profiles import load_profiles


class PresentationTests(unittest.TestCase):
    def test_language_and_depth_change_independently_of_style(self):
        plan = understand_question("How should a queue retry requests?")
        base = AnswerPresentation(AnswerStyle.TALKING_POINTS, EnglishLevel.C1, TechnicalDepth.ADVANCED)
        lines = base.instructions(plan, has_confirmed_work=False).splitlines()
        b1 = replace(base, english_level=EnglishLevel.B1).instructions(plan, has_confirmed_work=False).splitlines()
        basic = replace(base, technical_depth=TechnicalDepth.BASIC).instructions(plan, has_confirmed_work=False).splitlines()
        self.assertIn("common words", b1[0])
        self.assertEqual(lines[1:], b1[1:])
        self.assertEqual(lines[:1] + lines[2:], basic[:1] + basic[2:])
        self.assertIn("Bold a key phrase", lines[2])

    def test_star_only_for_past_example_with_confirmed_work(self):
        presentation = AnswerPresentation(AnswerStyle.DETAILED)
        past = understand_question("Tell me about a time you led a production rollback.")
        hypothetical = understand_question("How would you design a rollback strategy?")
        self.assertIn("documented result", presentation.instructions(past, has_confirmed_work=True))
        self.assertIn("hypothetical", presentation.instructions(past, has_confirmed_work=False))
        self.assertNotIn("documented result", presentation.instructions(hypothetical, has_confirmed_work=True))

    def test_packed_fictional_record_never_enables_a_past_story(self):
        profile = load_profiles(Path(__file__).resolve().parents[1] / "knowledge")["mobile"]
        plan = understand_question("I saw that you built a mobile app. How did you handle the rollout?")
        fictional = '<professional_context>\n{"kind":"experience","fictional":true}\n</professional_context>'
        request = PresentedQuestion(plan, AnswerPresentation(AnswerStyle.TALKING_POINTS, EnglishLevel.B2))
        system, user = format_answer_messages(plan.question, profile, None, professional_block=fictional,
                                              live_instructions=request)
        self.assertIn("Hypothetical project brief", user["content"])
        self.assertIn("conditional throughout", system["content"])
        self.assertIn("English level B2.", system["content"])
        self.assertNotIn("CEFR level C1", system["content"])

    def test_cli_arguments_default_to_previous_cefr_and_adaptive_depth(self):
        parser = argparse.ArgumentParser()
        add_presentation_arguments(parser)
        default = parser.parse_args([])
        self.assertEqual((default.answer_style, default.english_level, default.technical_depth),
                         (AnswerStyle.NATURAL, EnglishLevel.C1, TechnicalDepth.ADAPTIVE))
        changed = parser.parse_args(["--answer-style", "detailed", "--english-level", "b1", "--technical-depth", "advanced"])
        self.assertEqual((changed.answer_style, changed.english_level, changed.technical_depth),
                         (AnswerStyle.DETAILED, EnglishLevel.B1, TechnicalDepth.ADVANCED))

    def test_rag_cli_forwards_all_three_settings(self):
        with patch("interview_copilot.rag.answer.run_answer", return_value=0) as answer:
            self.assertEqual(run_rag([
                "answer", "What is a queue?", "--profile", "ai", "--answer-style", "talking-points",
                "--english-level", "B2", "--technical-depth", "basic",
            ]), 0)
        self.assertEqual(answer.call_args.kwargs["presentation"],
                         AnswerPresentation(AnswerStyle.TALKING_POINTS, EnglishLevel.B2, TechnicalDepth.BASIC))
