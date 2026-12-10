import io
import json
import unittest
from unittest.mock import patch

from interview_copilot.live_protocol import JsonSessionOutput, Transcript
from interview_copilot.transcription.trace import TranscriptionTrace


class TranscriptionTraceTests(unittest.TestCase):
    def test_trace_keeps_text_out_and_preserves_partial_and_final_stdout(self):
        private_message = "Private spoken sentence"
        protocol, diagnostics, timeline = io.StringIO(), io.StringIO(), io.StringIO()
        with patch("interview_copilot.live_protocol.transcription_trace", return_value=TranscriptionTrace(timeline)):
            output = JsonSessionOutput(protocol, diagnostics)
        output.emit(Transcript(private_message, 5, False), segment_id="1")
        output.emit(Transcript(private_message, 6, True), segment_id="1")
        events = [json.loads(line) for line in protocol.getvalue().splitlines()]
        self.assertEqual([e["type"] for e in events], ["transcription.partial", "transcription.final"])
        self.assertTrue(all(e["payload"]["text"] == private_message for e in events))
        self.assertNotIn(private_message, timeline.getvalue())
        self.assertFalse(diagnostics.getvalue())
        for event, line in zip(events, timeline.getvalue().splitlines(), strict=True):
            entry = json.loads(line)
            self.assertEqual(entry["type"], "live.stdout.sent")
            self.assertEqual(entry["seq"], event["seq"])
            self.assertGreaterEqual(entry["uptime_ns"], entry["write_start_ns"])
