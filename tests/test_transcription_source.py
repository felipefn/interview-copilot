import asyncio
import json
import sys
import tempfile
import textwrap
import unittest
from contextlib import aclosing
from pathlib import Path

from interview_copilot.transcription.source import (
    AudioCaptureError,
    SwiftTranscriptionSource,
    TranscriptSegments,
    TranscriptionError,
    TranscriptionEvent,
    parse_event,
)


class EventParsingTests(unittest.TestCase):
    def test_decodes_utf8_and_escaped_newlines(self):
        event = parse_event('{"type":"partial","segment_id":"1","text":"Olá 🌍\\nHi","timestamp_ms":42}\n'.encode())
        self.assertEqual(event, TranscriptionEvent("partial", "1", "Olá 🌍\nHi", 42))

    def test_empty_revision_can_clear_text(self):
        event = parse_event(b'{"type":"final","segment_id":"1","text":"","timestamp_ms":0}')
        self.assertEqual(event, TranscriptionEvent("final", "1", "", 0))

    def test_invalid_lines(self):
        for line in (b"\xff", b"not json", b"[1, 2]", b"{}"):
            with self.subTest(line=line), self.assertRaises(TranscriptionError):
                parse_event(line)

    def test_rejects_bad_fields(self):
        valid = {"type": "final", "segment_id": "1", "text": "Hello", "timestamp_ms": 0}
        invalid_fields = (
            ("type", "status"), ("segment_id", ""), ("text", None), ("text", "\ud800"),
            ("timestamp_ms", True), ("timestamp_ms", -1), ("timestamp_ms", 1.5),
        )
        for field, value in invalid_fields:
            with self.subTest(field=field, value=value), self.assertRaises(TranscriptionError):
                parse_event(json.dumps(valid | {field: value}).encode())


class SegmentTests(unittest.TestCase):
    def test_partial_replaces_text_and_final_closes_only_its_segment(self):
        segments = TranscriptSegments()
        other = TranscriptionEvent("partial", "2", "Next", 200)
        segments.apply(TranscriptionEvent("partial", "1", "Good", 40))
        segments.apply(other)
        revision = TranscriptionEvent("partial", "1", "Good morning", 40)
        self.assertTrue(segments.apply(revision))
        self.assertEqual(segments.get("1"), revision)
        final = TranscriptionEvent("final", "1", "Good morning!", 40)
        self.assertTrue(segments.apply(final))
        self.assertFalse(segments.apply(revision))
        self.assertFalse(segments.apply(final))
        self.assertEqual(segments.get("1"), final)
        self.assertEqual(segments.get("2"), other)


class SwiftTranscriptionSourceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.binary = Path(directory) / "swift capture"

    def _source(self, script):
        prelude = """
            import json
            import signal
            import sys
            from pathlib import Path

            assert sys.argv[1:] == ["transcribe-system", "--language", "en-US", "--json"]

            def emit(kind, text):
                event = dict(type=kind, segment_id="1", text=text, timestamp_ms=42)
                sys.stdout.buffer.write((json.dumps(event, ensure_ascii=False) + "\\n").encode("utf-8"))
                sys.stdout.buffer.flush()
        """
        self.binary.write_text(f"#!{sys.executable}\n" + textwrap.dedent(prelude) + textwrap.dedent(script), encoding="utf-8")
        self.binary.chmod(0o700)
        return SwiftTranscriptionSource(self.binary, "en-US")

    async def test_streams_revisions_as_full_utf8_events(self):
        source = self._source("""
            emit("partial", "Café")
            emit("partial", "Café au lait")
            emit("final", "Café au lait.")
            emit("partial", "stale revision")
        """)
        async with asyncio.timeout(5):
            events = [event async for event in source.events()]
        self.assertEqual([event.text for event in events], ["Café", "Café au lait", "Café au lait."])
        self.assertEqual(source.segments.get("1"), events[-1])

    async def test_stop_forwards_sigint_and_drains_final_event(self):
        source = self._source("""
            def stop(*_):
                emit("final", "Finished on Ctrl+C.")
                sys.exit(0)

            signal.signal(signal.SIGINT, stop)
            emit("partial", "Still running")
            while True:
                signal.pause()
        """)
        async with asyncio.timeout(5), aclosing(source.events()) as events:
            self.assertEqual((await anext(events)).type, "partial")
            source.request_stop()
            self.assertEqual([event.text async for event in events], ["Finished on Ctrl+C."])

    async def test_close_reaps_child_when_consumer_leaves_early(self):
        source = self._source("""
            def stop(*_):
                Path(__file__).with_suffix('.stopped').touch()
                sys.exit(0)

            signal.signal(signal.SIGINT, stop)
            emit("partial", "First event")
            while True:
                signal.pause()
        """)
        async with asyncio.timeout(5), aclosing(source.events()) as events:
            await anext(events)
        self.assertTrue(self.binary.with_suffix(".stopped").is_file())

    async def test_reports_failed_exit(self):
        source = self._source("""
            sys.exit(9)
        """)
        async with asyncio.timeout(5):
            with self.assertRaisesRegex(TranscriptionError, "status 9"):
                await anext(source.events())

    async def test_reports_malformed_stdout(self):
        source = self._source("""
            signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
            print('not a JSON event', flush=True)
            while True:
                signal.pause()
        """)
        async with asyncio.timeout(5):
            with self.assertRaisesRegex(TranscriptionError, "not valid JSON"):
                await anext(source.events())

    async def test_reports_missing_executable(self):
        source = SwiftTranscriptionSource(self.binary, "en-US")
        with self.assertRaisesRegex(TranscriptionError, "Could not start Swift CLI"):
            await anext(source.events())

    def _selected(self, script, identifier="app:org.example.player"):
        self.binary.write_text(f"#!{sys.executable}\n" + textwrap.dedent(script), encoding="utf-8")
        self.binary.chmod(0o700)
        return SwiftTranscriptionSource(self.binary, "en-US", audio_source=identifier)

    async def test_application_discovery_and_explicit_transcription_argument(self):
        source = self._selected("""
            import json, sys
            args = sys.argv[1:]
            if args == ["list-audio-sources", "--json"]:
                print(json.dumps([{"id":"app:org.example.player", "name":"Test Player",
                                   "bundle_id":"org.example.player", "processes":[{"pid":64}]}]))
            else:
                assert args == ["transcribe-system", "--language", "en-US", "--json",
                                "--audio-source", "app:org.example.player"]
                print(json.dumps(dict(type="final", segment_id="1", text="Selected app", timestamp_ms=0)))
        """)
        info = await source.validate_audio_source()
        self.assertEqual((info.id, info.name, info.bundle_id), ("app:org.example.player", "Test Player", "org.example.player"))
        for _ in range(2):
            self.assertEqual([event.text async for event in source.events()], ["Selected app"])

    async def test_absence_produces_an_error_and_never_uses_system_instead(self):
        source = self._selected("""
            import sys
            assert sys.argv[1:] == ["list-audio-sources", "--json"]
            print("[]")
        """)
        with self.assertRaises(AudioCaptureError) as raised:
            await source.validate_audio_source()
        self.assertEqual(raised.exception.code, "audio_source_unavailable")

    async def test_swift_status_identifies_permission_and_disconnect(self):
        for code, expected in ((76, "audio_source_disconnected"), (77, "audio_permission_denied"), (78, "audio_capture_failed")):
            source = self._selected(f"""
                import sys
                assert sys.argv[-2:] == ["--audio-source", "app:org.example.player"]
                sys.exit({code})
            """)
            with self.assertRaises(AudioCaptureError) as raised:
                _ = [event async for event in source.events()]
            self.assertEqual(raised.exception.code, expected)
