import unittest

from interview_copilot.conversation import ConversationContextManager
from interview_copilot.transcription.source import TranscriptionEvent


class ConversationContextTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.context = ConversationContextManager(clock=lambda: self.now)

    def test_revision_and_final_replace_the_same_segment(self):
        initial = TranscriptionEvent("partial", "1", "Tell me", 100)
        revision = TranscriptionEvent("partial", "1", "Tell me about a challenge", 100)
        final = TranscriptionEvent("final", "1", "Tell me about a challenge.", 100)
        self.assertTrue(self.context.apply(initial))
        snapshot = self.context.snapshot()
        self.assertFalse(self.context.apply(initial))
        self.assertTrue(self.context.apply(revision))
        self.assertEqual(self.context.snapshot(), (revision,))
        self.assertTrue(self.context.apply(final))
        self.assertFalse(self.context.apply(final))
        self.assertFalse(self.context.apply(revision))
        self.assertEqual(self.context.snapshot(), (final,))
        self.assertEqual(snapshot, (initial,))

    def test_window_uses_audio_timestamps_with_out_of_order_results(self):
        older = TranscriptionEvent("final", "1", "Old question", 0)
        boundary = TranscriptionEvent("final", "2", "At the boundary", 1)
        recent = TranscriptionEvent("final", "3", "New question", 60_001)
        self.context.apply(older)
        self.context.apply(recent)
        self.context.apply(boundary)
        self.assertFalse(self.context.apply(older))
        self.assertEqual(self.context.snapshot(), (boundary, recent))

    def test_window_expires_during_silence_without_resurrecting_finals(self):
        old = TranscriptionEvent("final", "1", "Before the pause", 100)
        self.context.apply(old)
        self.now = 60.001
        self.assertEqual(self.context.snapshot(), ())
        self.assertFalse(self.context.apply(old))
        resumed = TranscriptionEvent("partial", "2", "Can you describe", 110)
        self.assertTrue(self.context.apply(resumed))
        self.assertEqual(self.context.snapshot(), (resumed,))

    def test_includes_only_latest_relevant_partial(self):
        older_partial = TranscriptionEvent("partial", "1", "Older fragment", 100)
        final = TranscriptionEvent("final", "2", "First question?", 200)
        current_partial = TranscriptionEvent("partial", "3", "Next question", 300)
        self.context.apply(older_partial)
        self.context.apply(final)
        self.assertEqual(self.context.snapshot(), (final,))
        self.context.apply(current_partial)
        self.assertEqual(self.context.snapshot(), (final, current_partial))
        self.context.apply(TranscriptionEvent("partial", "3", "", 300))
        self.assertEqual(self.context.snapshot(), (final,))
