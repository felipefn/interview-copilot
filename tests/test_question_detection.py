"""Rule regressions and an independently labeled, deterministic event replay."""

import argparse
import asyncio
import json
import os
import unittest
from contextlib import aclosing
from pathlib import Path
from statistics import median

from interview_copilot.live import run_live_session
from interview_copilot.question_detection import DEFAULT_QUESTION_SILENCE_MS, QuestionDetector, QuestionState
from interview_copilot.transcription.source import TranscriptionEvent

FIXTURE = Path(__file__).parent / "fixtures" / "question_detection.jsonl"


def load_cases():
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]


def replay(case, silence_ms):
    detector = QuestionDetector(silence_ms)
    times = {}
    detections = []
    active_intervals = case.get("generation_active_ms", ())

    def record(decisions, now):
        for decision in decisions:
            if decision is not None and decision.question is not None:
                ids = tuple(event.segment_id for event in decision.question.segments)
                starts = not any(start <= now * 1000 < end for start, end in active_intervals)
                detections.append((ids, now * 1000, starts))

    for item in case["events"]:
        now = item["received_ms"] / 1000
        if detector.deadline is not None and detector.deadline <= now:
            deadline = detector.deadline
            record((detector.on_silence(deadline),), deadline)
        key = item["segment_id"]
        stamp = times.setdefault(key, item["received_ms"])
        record(detector.observe(TranscriptionEvent(item["type"], key, item["text"], stamp), now), now)
    if detector.deadline is not None:
        deadline = detector.deadline
        record((detector.on_silence(deadline),), deadline)
    return detections


def evaluate(cases, silence_ms=DEFAULT_QUESTION_SILENCE_MS):
    false_positives, false_negatives, latencies, busy_mismatches = [], [], [], []
    duplicates = true_positives = expected_questions = blocked = automatic_starts = premature_starts = 0
    for case in cases:
        expected = {tuple(question["segment_ids"]): question for question in case["questions"]}
        expected_questions += len(expected)
        seen = set()
        started = set()
        for ids, at, starts in replay(case, silence_ms):
            automatic_starts += starts
            blocked += not starts
            if starts:
                duplicates += bool(started.intersection(ids))
                started.update(ids)
            if ids in seen:
                continue
            seen.add(ids)
            answer = expected.get(ids)
            if answer is None:
                false_positives.append(case["id"])
                continue
            if at < answer["completed_ms"]:
                false_positives.append(case["id"])
                premature_starts += starts
                continue
            del expected[ids]
            true_positives += 1
            if starts != answer["auto_start"]:
                busy_mismatches.append(case["id"])
            if starts:
                latencies.append(at - answer["completed_ms"])
        false_negatives.extend([case["id"]] * len(expected))

    predicted = true_positives + len(false_positives)
    precision = true_positives / predicted if predicted else 0
    recall = true_positives / expected_questions if expected_questions else 0
    rank95 = max(0, (len(latencies) * 95 + 99) // 100 - 1)
    return {
        "cases": len(cases), "expected_questions": expected_questions, "true_positives": true_positives,
        "precision": precision, "recall": recall, "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0,
        "false_positives": false_positives, "false_negatives": false_negatives,
        "auto_starts": automatic_starts, "duplicates": duplicates, "premature_starts": premature_starts,
        "blocked_by_active_generation": blocked,
        "busy_mismatches": busy_mismatches,
        "completion_to_start_ms": {
            "samples": len(latencies), "p50": round(median(latencies), 3) if latencies else None,
            "p95": round(sorted(latencies)[rank95], 3) if latencies else None,
        },
    }


class QuestionDetectorTests(unittest.TestCase):
    def test_context_and_compound_fixture_cases_match_every_expected_question(self):
        cases = [case for case in load_cases() if case["id"].startswith(("scenario-", "compound-", "independent-"))]
        report = evaluate(cases)
        self.assertEqual(report["false_positives"], [])
        self.assertEqual(report["false_negatives"], [])
        self.assertEqual(report["duplicates"], 0)
        self.assertEqual(report["premature_starts"], 0)

    def test_dependent_sentences_stay_inside_one_question(self):
        for follow_up in ("Explain the trade-offs.", "Explain the main tradeoffs.", "Why?", "Give me an example.", "What would you choose?",
                          "Walk me through it.", "What are the risks?", "How would you test it?"):
            with self.subTest(follow_up=follow_up):
                original = f"How would you structure a large Flutter app? {follow_up}"
                detector = QuestionDetector()
                decision, = detector.observe(TranscriptionEvent("final", "1", original, 100), 0.1)
                self.assertEqual(decision.question.original, original)
                self.assertEqual(decision.question.logical_questions(), (decision.question,))
                self.assertIsNone(detector.deadline)

    def test_partial_that_gains_a_new_subject_is_split_from_the_pending_question(self):
        detector = QuestionDetector()
        first = TranscriptionEvent("final", "1", "How would you structure a Flutter app", 100)
        second = TranscriptionEvent("final", "2", "Explain the trade-offs of distributed transactions.", 200)
        detector.observe(first, 0.1)
        detector.observe(TranscriptionEvent("partial", "2", "Explain the trade-offs", 200), 0.2)
        first_decision, = detector.observe(second, 0.3)
        self.assertEqual(first_decision.question.segments, (first,))
        self.assertEqual(detector.on_silence(1.2).question.segments, (second,))

    def test_partial_remains_provisional_and_final_uses_latest_revision(self):
        detector = QuestionDetector(800)
        provisional = TranscriptionEvent("partial", "1", "Can you describe startup latency?", 100)
        self.assertEqual(detector.observe(provisional, 1.0), ())
        self.assertIs(detector.state, QuestionState.WAITING_FOR_SILENCE)
        self.assertIsNone(detector.on_silence(1.7))
        self.assertIsNone(detector.on_silence(1.81).question)
        self.assertIs(detector.state, QuestionState.WAITING_FOR_FINAL)
        final = TranscriptionEvent("final", "1", "Can you describe startup latency on Android?", 100)
        question, = detector.observe(final, 2.0)
        self.assertEqual(question.question.original, final.text)
        self.assertIs(detector.state, QuestionState.LISTENING)
        self.assertIsNone(detector.observe(final, 2.1)[0].question)

    def test_incomplete_stays_pending_and_composite_preserves_original(self):
        detector = QuestionDetector(800)
        intro = TranscriptionEvent("final", "0", "We run Kubernetes.", 0)
        first = TranscriptionEvent("final", "1", "How would you limit the impact of?", 800)
        last = TranscriptionEvent("final", "2", "an unavailable region?", 1800)
        detector.observe(intro, 0.6)
        detector.observe(first, 1.0)
        self.assertIs(detector.state, QuestionState.COLLECTING)
        self.assertIsNone(detector.on_silence(1.81).question)
        decision, = detector.observe(last, 2.0)
        recent = (intro, first, last, TranscriptionEvent("final", "3", "Later audio.", 2100))
        history, question = decision.question.snapshot(recent)
        self.assertEqual(history, intro)
        self.assertEqual(question.text, "How would you limit the impact of?\nan unavailable region?")
        self.assertEqual(recent[1:3], (first, last))

    def test_manual_submission_consumes_all_composite_segments(self):
        detector = QuestionDetector()
        first = TranscriptionEvent("final", "1", "Could you describe the", 100)
        last = TranscriptionEvent("partial", "2", "trade-offs of read replicas", 200)
        detector.observe(first, 0.5)
        detector.observe(last, 0.6)
        self.assertIsNone(detector.pending_question(8.0))
        question = detector.pending_question(0.7)
        detector.mark_submitted(question.snapshot((first, last)))
        self.assertIsNone(detector.deadline)
        final = TranscriptionEvent("final", "2", "trade-offs of read replicas?", 200)
        self.assertIsNone(detector.observe(final, 0.7)[0].question)

    def test_silence_confirms_only_complete_final_and_is_configurable(self):
        for silence_ms in (250, 1_500):
            detector = QuestionDetector(silence_ms)
            final = TranscriptionEvent("final", "1", "Explain the caching policy", 1)
            detector.observe(final, 1.0)
            self.assertIsNone(detector.on_silence(1.0 + silence_ms / 1000 - 0.001))
            self.assertIsNotNone(detector.on_silence(1.0 + silence_ms / 1000).question)
        for silence_ms in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                QuestionDetector(silence_ms)

    def test_golden_scenarios_cover_detection_latency_and_serialization(self):
        cases = load_cases()
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        report = evaluate(cases)
        self.assertEqual(report["duplicates"], 0)
        self.assertEqual(report["premature_starts"], 0)
        self.assertEqual(report["busy_mismatches"], [])
        self.assertGreaterEqual(report["blocked_by_active_generation"], 3)
        self.assertGreaterEqual(report["precision"], 0.9)
        self.assertGreaterEqual(report["recall"], 0.9)
        self.assertGreaterEqual(report["completion_to_start_ms"]["p50"], 0)
        self.assertGreater(report["completion_to_start_ms"]["p95"], report["completion_to_start_ms"]["p50"])

    def test_utterance_boundary_can_confirm_previous_question_only_if_previous_is_final(self):
        detector = QuestionDetector()
        detector.observe(TranscriptionEvent("final", "1", "Explain transaction isolation", 100), 0.3)
        first, second = detector.observe(TranscriptionEvent("final", "2", "And what about retries?", 200), 0.5)
        self.assertEqual(first.question.segments[0].segment_id, "1")
        self.assertEqual(second.question.segments[0].segment_id, "2")

        detector = QuestionDetector()
        detector.observe(TranscriptionEvent("partial", "1", "Explain transaction isolation", 100), 0.3)
        rejected, accepted = detector.observe(TranscriptionEvent("final", "2", "And what about retries?", 200), 0.5)
        self.assertIsNone(rejected.question)
        self.assertEqual(accepted.question.segments[0].segment_id, "2")

    def test_modal_without_predicate_stays_incomplete_even_with_punctuation(self):
        detector = QuestionDetector(800)
        final = TranscriptionEvent("final", "1", "How would you?", 100)
        self.assertEqual(detector.observe(final, 1.0), ())
        self.assertIsNone(detector.on_silence(2.0).question)
        self.assertIs(detector.state, QuestionState.COLLECTING)

    def test_request_can_continue_after_a_modal_and_subject_in_a_separate_segment(self):
        detector = QuestionDetector()
        detector.observe(TranscriptionEvent("final", "1", "Could you?", 100), 0.3)
        answer, = detector.observe(TranscriptionEvent("final", "2", "Explain how optimistic locking works?", 200), 0.5)
        self.assertEqual(answer.question.original, "Could you?\nExplain how optimistic locking works?")
        self.assertEqual(answer.question.kind, "explanation request")

    def test_contracted_speech_preserves_original_wording(self):
        detector = QuestionDetector()
        final = TranscriptionEvent("final", "1", "What’s idempotency?", 100)
        answer, = detector.observe(final, 0.5)
        self.assertEqual(answer.question.original, final.text)


class ScriptedSource:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.closed = False

    async def events(self):
        try:
            while (event := await self.queue.get()) is not None:
                yield event
        finally:
            self.closed = True

    def request_stop(self):
        self.queue.put_nowait(None)


class SessionTerminal:
    def __init__(self):
        self.lines = asyncio.Queue()

    def line(self, message):
        self.lines.put_nowait(message)

    def piece(self, message):
        self.line(message)

    def end_suggestion(self):
        pass

    async def find(self, text):
        while text not in (line := await self.lines.get()):
            pass
        return line


class AutomaticQuestionLiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_detects_busy_question_without_concurrency_and_advances_after_cancel(self):
        source, terminal = ScriptedSource(), SessionTerminal()
        requests = asyncio.Queue()
        stopped = asyncio.Event()
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, writer)

        async def answer(snapshot, _metrics):
            requests.put_nowait(snapshot)
            if snapshot[-1].segment_id == "1":
                try:
                    yield "Streaming first answer."
                    await asyncio.Future()
                finally:
                    stopped.set()
            else:
                yield "Second answer."

        async with asyncio.timeout(3), aclosing(session := run_session(source, terminal, reader, answer)):
            await anext(session)
            source.queue.put_nowait(TranscriptionEvent("final", "1", "How would you isolate a native integration?", 100))
            first = await requests.get()
            self.assertEqual(first[-1].segment_id, "1")
            await terminal.find("Streaming first answer.")

            source.queue.put_nowait(TranscriptionEvent("partial", "2", "And how would you test it", 200))
            await terminal.find("waiting for final transcription")
            self.assertTrue(requests.empty())
            source.queue.put_nowait(TranscriptionEvent("final", "2", "And how would you test it?", 200))
            await terminal.find("Generation active")
            source.queue.put_nowait(TranscriptionEvent("final", "2", "And how would you test it?", 200))
            source.queue.put_nowait(TranscriptionEvent("final", "3", "We could discuss that later.", 300))
            await terminal.find("no supported question")
            self.assertTrue(requests.empty())

            os.write(writer, b"/cancel\n")
            await stopped.wait()
            second = await requests.get()
            self.assertEqual([event.segment_id for event in second], ["1", "2"])
            await terminal.find("Second answer.")
        self.assertTrue(source.closed)

    async def test_unpunctuated_final_triggers_on_timer(self):
        source, terminal = ScriptedSource(), SessionTerminal()
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, writer)

        async def answer(snapshot, _metrics):
            yield snapshot[-1].text

        async with asyncio.timeout(3), aclosing(session := run_session(source, terminal, reader, answer)):
            await anext(session)
            source.queue.put_nowait(TranscriptionEvent("final", "1", "Explain task cancellation in Python", 10))
            await terminal.find("complete wording confirmed by silence")
            self.assertEqual(await terminal.find("Explain task cancellation in Python"), "Explain task cancellation in Python")


async def run_session(source, terminal, reader, answer):
    task = asyncio.create_task(run_live_session(
        source, None, reader, terminal=terminal, snapshot_stream=answer, detector=QuestionDetector(20),
    ))
    try:
        await terminal.find("Automatic question detection enabled")
        yield
    finally:
        source.request_stop()
        await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true", help="print the independent fixture metrics as JSON")
    parser.add_argument("--silence-ms", type=float, default=DEFAULT_QUESTION_SILENCE_MS)
    arguments = parser.parse_args()
    if arguments.report:
        print(json.dumps(evaluate(load_cases(), arguments.silence_ms), indent=2))
    else:
        unittest.main()
