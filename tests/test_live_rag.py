import asyncio
import os
import signal
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, suppress
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from interview_copilot.config import Settings
from interview_copilot.conversation import ConversationContextManager
from interview_copilot.live import GenerationTrigger, LiveTerminal, _run_in_worker, run_live_session
from interview_copilot.rag.answer import AnswerRetrieval
from interview_copilot.rag.embeddings import EmbeddingUnavailableError
from interview_copilot.rag.ingestion import Chunk, IngestionResult
from interview_copilot.rag.live_answer import LiveAnswerSession, open_live_answer_session, stream_live_answer
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.professional import load_candidate
from interview_copilot.rag.retrieval import SearchHit
from interview_copilot.rag.search import open_retrieval_session
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent


ROOT = Path(__file__).resolve().parents[1]


async def unused_legacy_stream(transcript, metrics):
    raise AssertionError("The live RAG callback should receive the snapshot")
    yield ""


class QueuedTranscription:
    def __init__(self):
        self.pending = asyncio.Queue()
        self.delivered = asyncio.Queue()
        self.stopped = False
        self.closed = False

    async def events(self):
        try:
            while (event := await self.pending.get()) is not None:
                yield event
                self.delivered.put_nowait(event)
        finally:
            self.closed = True

    def request_stop(self):
        self.stopped = True
        self.pending.put_nowait(None)

    async def send(self, event):
        self.pending.put_nowait(event)
        return await self.delivered.get()


class LiveRAGTriggerTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_preparation_releases_its_worker_before_session_cleanup(self):
        started = asyncio.Event()
        release = threading.Event()
        finished = threading.Event()
        loop = asyncio.get_running_loop()

        def prepare():
            loop.call_soon_threadsafe(started.set)
            release.wait()
            finished.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            preparation = asyncio.create_task(_run_in_worker(pool, prepare))
            try:
                await asyncio.wait_for(started.wait(), 2)
                preparation.cancel()
                await asyncio.sleep(0)
                self.assertFalse(preparation.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(preparation, 2)
            self.assertTrue(finished.is_set())

    async def test_enter_freezes_latest_partial_and_previous_turns_for_rag(self):
        context = ConversationContextManager()
        earlier = TranscriptionEvent("final", "1", "Let's discuss offline sync.", 100)
        current = TranscriptionEvent("partial", "2", "How would you test it?", 200)
        received = asyncio.Queue()

        async def snapshot_stream(snapshot, metrics):
            received.put_nowait(snapshot)
            yield "I would test replay after interruption."

        trigger = GenerationTrigger(
            context, unused_legacy_stream, LiveTerminal(), snapshot_stream=snapshot_stream,
        )
        self.addAsyncCleanup(trigger.close)
        output = StringIO()
        with redirect_stdout(output):
            async with asyncio.timeout(2):
                context.apply(earlier)
                context.apply(current)
                self.assertTrue(received.empty())
                self.assertTrue(trigger.request())
                context.apply(TranscriptionEvent("final", "2", "How would you test it on a device?", 200))
                self.assertEqual(await received.get(), (earlier, current))
                await trigger.close()
        self.assertIn("I would test replay after interruption.", output.getvalue())

    async def test_cancel_command_closes_only_the_stream_and_next_enter_uses_fresh_audio(self):
        source = QueuedTranscription()
        started = asyncio.Queue()
        first_closed = asyncio.Event()

        async def snapshot_stream(snapshot, metrics):
            started.put_nowait(snapshot)
            if snapshot[-1].segment_id == "1":
                try:
                    yield "A response in progress."
                    await asyncio.Future()
                finally:
                    first_closed.set()
            else:
                yield "A new response."

        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        loop = asyncio.get_running_loop()
        output = StringIO()
        with redirect_stdout(output), patch.object(loop, "add_signal_handler") as signal_handler:
            task = asyncio.create_task(run_live_session(
                source, unused_legacy_stream, read_fd, snapshot_stream=snapshot_stream,
            ))
            try:
                async with asyncio.timeout(2):
                    first = TranscriptionEvent("final", "1", "Can you describe an outbox?", 100)
                    self.assertEqual(await source.send(first), first)
                    self.assertTrue(started.empty())
                    os.write(write_fd, b"\n")
                    self.assertEqual(await started.get(), (first,))
                    second = TranscriptionEvent("final", "2", "Would you persist it?", 200)
                    self.assertEqual(await source.send(second), second)
                    self.assertIn("[final] Would you persist it?", output.getvalue())
                    self.assertFalse(first_closed.is_set())
                    os.write(write_fd, b"/can")
                    os.write(write_fd, b"cel\n")
                    await first_closed.wait()
                    self.assertFalse(source.stopped)
                    self.assertFalse(task.done())
                    os.write(write_fd, b"\n")
                    self.assertEqual(await started.get(), (first, second))
                    signum, stop = signal_handler.call_args.args
                    self.assertEqual(signum, signal.SIGINT)
                    stop()
                    await task
            finally:
                if not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

        self.assertTrue(source.stopped)
        self.assertTrue(source.closed)
        self.assertIn("A new response.", output.getvalue())


def technical_hit(chunk_id, content):
    chunk = Chunk(
        f"technical/shared/{chunk_id}.md", chunk_id, "shared", "fixture", "1",
        ("mobile", "ai", "hybrid"), chunk_id, content, chunk_id,
    )
    return SearchHit(chunk, 1)


class LiveRAGPreparationTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings("http://127.0.0.1:1234/v1", "test-model", "token", 0.4, 384, 5, 120, 0, False)
        self.profiles = load_profiles(ROOT / "knowledge")
        self.runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "test-model")

    def test_follow_up_uses_latest_segment_for_primary_search_and_keeps_history(self):
        current = technical_hit("test-scenarios", "Test interrupted reconnects.")
        related = technical_hit("offline-sync", "Persist an outbox locally.")
        calls = []

        def technical(query):
            calls.append(query)
            if query == "How would you test it?":
                return AnswerRetrieval("hybrid", (current,))
            return AnswerRetrieval("hybrid", (current, related))

        context = ConversationContextManager()
        context.apply(TranscriptionEvent("final", "1", "We use Flutter offline synchronization.", 100))
        context.apply(TranscriptionEvent("partial", "2", "How would you test it?", 200))
        session = LiveAnswerSession(self.settings, self.profiles["hybrid"], self.runtime, technical)
        prepared = session.prepare(context.snapshot())
        self.assertEqual(prepared.question, "How would you test it?")
        self.assertEqual(calls[0], prepared.question)
        self.assertTrue(any("Flutter offline synchronization" in query for query in calls[1:]))
        self.assertEqual(prepared.retrieval.hits[:2], (current, related))
        system, user = (message["content"] for message in prepared.prompt.messages)
        self.assertIn("Mobile & AI Software Engineer", system)
        self.assertIn("C1", system)
        self.assertIn("<conversation_history>", user)
        self.assertIn("We use Flutter offline synchronization.", user)
        self.assertIn('<interview_question>\n"How would you test it?"', user)

    def test_fixed_live_question_survives_vocabulary_and_question_planning(self):
        vocabulary = Mock()
        vocabulary.interpret.side_effect = AssertionError("manual correction must bypass vocabulary normalization")
        session = LiveAnswerSession(self.settings, self.profiles["ai"], self.runtime, None, vocabulary=vocabulary)
        original = (TranscriptionEvent("final", "one", "What is a data base indecks?", 300),)
        correction = "What is a covering index in PostgreSQL?"
        prepared = session.prepare(original, fixed_question=correction)
        self.assertEqual(prepared.question, correction)
        self.assertIn(correction, prepared.prompt.messages[1]["content"])
        self.assertNotIn(original[0].text, prepared.prompt.messages[1]["content"])
        vocabulary.interpret.assert_not_called()

    def test_technical_question_keeps_professional_records_and_job_out_of_prompt(self):
        candidate = load_candidate(ROOT / "professional/examples/candidate-fictional.toml")
        session = LiveAnswerSession(
            self.settings, self.profiles["ai"], self.runtime, None, candidate=candidate,
            job_description="Flutter VACANCY_ONLY_SENTINEL Python BM25",
        )
        snapshot = (TranscriptionEvent("final", "1", "Explain Flutter offline search with Python and BM25.", 300),)
        prepared = session.prepare(snapshot)
        system, user = (message["content"] for message in prepared.prompt.messages)
        self.assertIn("Applied AI Engineer", system)
        self.assertNotIn("<professional_context>", user)
        self.assertNotIn("fictional-search", user)
        self.assertEqual(prepared.prompt.grounding.mode, "technical")
        self.assertNotIn("fictional-offline", user)
        self.assertNotIn("VACANCY_ONLY_SENTINEL", user)
        self.assertNotIn("<retrieved_evidence>", user)
        self.assertEqual(prepared.retrieval.strategy, "disabled")
        self.assertIsNone(prepared.prompt.technical)
        self.assertEqual(prepared.prompt.professional.budget, 600)
        self.assertLessEqual(prepared.prompt.professional.tokens, 600)

    def test_retrieval_fallback_still_prepares_a_budgeted_answer(self):
        hit = technical_hit("offline-sync", "Offline sync can use a replayable outbox.")
        result = AnswerRetrieval("bm25", (hit,), "provider offline")
        session = LiveAnswerSession(self.settings, self.profiles["hybrid"], self.runtime, lambda _: result)
        prepared = session.prepare((TranscriptionEvent("final", "1", "Design offline sync.", 200),))
        self.assertEqual(prepared.retrieval.strategy, "bm25")
        self.assertEqual(prepared.retrieval.fallback_reason, "provider offline")
        self.assertEqual(prepared.prompt.technical.budget, 1500)
        self.assertIn("Offline sync can use a replayable outbox.", prepared.prompt.messages[1]["content"])

    def test_failed_retrieval_can_still_generate_a_conceptual_answer(self):
        def technical(query):
            raise EmbeddingUnavailableError("The provider is offline")

        session = LiveAnswerSession(self.settings, self.profiles["ai"], self.runtime, technical)
        prepared = session.prepare((TranscriptionEvent("final", "1", "Explain retrieval.", 300),))
        self.assertEqual(prepared.retrieval.strategy, "unavailable")
        self.assertIn("provider is offline", prepared.retrieval.fallback_reason)
        self.assertIn("Use reliable general technical knowledge", prepared.prompt.messages[0]["content"])
        self.assertNotIn("acknowledge the gap", prepared.prompt.messages[0]["content"])
        self.assertNotIn("<retrieved_evidence>", prepared.prompt.messages[1]["content"])

    def test_window_budget_reserves_output_and_drops_technical_evidence_that_will_not_fit(self):
        profile = self.profiles["mobile"]
        snapshot = (TranscriptionEvent("final", "1", "Explain Flutter offline.", 200),)
        blank = LiveAnswerSession(self.settings, profile, self.runtime, lambda _: AnswerRetrieval("bm25"))
        base_tokens = blank.prepare(snapshot).prompt.prompt_tokens
        tight = replace(self.runtime, context_window=base_tokens + self.settings.max_tokens + 20)
        evidence = technical_hit("offline", "Flutter offline replay. " * 90)
        session = LiveAnswerSession(self.settings, profile, tight, lambda _: AnswerRetrieval("bm25", (evidence,)))
        prepared = session.prepare(snapshot)
        self.assertEqual(len(prepared.retrieval.hits), 1)
        self.assertFalse(prepared.prompt.technical.entries)
        self.assertLessEqual(prepared.prompt.prompt_tokens + self.settings.max_tokens, tight.context_window)

    def test_oldest_history_is_trimmed_before_the_current_question(self):
        profile = self.profiles["mobile"]
        newest = TranscriptionEvent("partial", "3", "How would you test it?", 300)
        prior = TranscriptionEvent("final", "2", "We use an outbox.", 200)
        old = TranscriptionEvent("final", "1", "Old background context. " * 400, 100)
        reference = LiveAnswerSession(self.settings, profile, self.runtime, None).prepare((prior, newest))
        tight = replace(self.runtime, context_window=reference.prompt.prompt_tokens + self.settings.max_tokens)
        session = LiveAnswerSession(self.settings, profile, tight, None)
        prepared = session.prepare((old, prior, newest))
        user = prepared.prompt.messages[1]["content"]
        self.assertIn("How would you test it?", user)
        self.assertIn("We use an outbox.", user)
        self.assertNotIn("Old background context.", user)
        self.assertLessEqual(prepared.prompt.prompt_tokens + self.settings.max_tokens, tight.context_window)


class LiveRAGStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_hides_citation_metadata_and_reports_independent_measurements(self):
        settings = Settings("http://127.0.0.1:1234/v1", "test-model", "token", 0.4, 384, 5, 120, 0, False)
        profile = load_profiles(ROOT / "knowledge")["mobile"]
        runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "test-model")
        hit = technical_hit("flutter-offline-outbox", "Persist Flutter offline work through a process restart.")
        candidate = load_candidate(ROOT / "professional/examples/candidate-fictional.toml")
        session = LiveAnswerSession(
            settings, profile, runtime, lambda _: AnswerRetrieval("bm25", (hit,)), candidate=candidate,
        )
        prepared = session.prepare((TranscriptionEvent("final", "1", "How do you implement Flutter offline?", 100),))

        async def chunks(messages, metrics):
            self.assertEqual(messages, prepared.prompt.messages)
            metrics.started_at = 11.0
            yield "Persist the intent."
            yield "<cita"
            yield "tions>E1</citations>"
            metrics.total = 0.05

        client = Mock()
        client.astream_messages.side_effect = chunks
        lines = []
        timings = []
        with patch("interview_copilot.rag.live_answer.perf_counter", side_effect=(11.02, 11.06)):
            pieces = [piece async for piece in stream_live_answer(
                prepared, client, 10.95, lines.append, on_timing=timings.append,
            )]
        self.assertEqual("".join(pieces), "Persist the intent.")
        self.assertEqual(timings[0].cited_source_ids, (hit.chunk.id,))
        self.assertTrue(any("cited by model" in line and "outbox" in line for line in lines))
        timing = next(line for line in lines if line.startswith("[timing]"))
        for field in ("technical retrieval=", "professional retrieval=", "context=", "first visible=20.0 ms",
                      "generation=50.0 ms", "end-to-end=110.0 ms", "chunks retrieved=1", "chunks used=1",
                      "professional records used=0"):
            self.assertIn(field, timing)

    async def test_cancellation_closes_the_active_chat_stream(self):
        settings = Settings("http://127.0.0.1:1234/v1", "test-model", "token", 0.4, 384, 5, 120, 0, False)
        profile = load_profiles(ROOT / "knowledge")["mobile"]
        runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "test-model")
        session = LiveAnswerSession(settings, profile, runtime, None)
        prepared = session.prepare((TranscriptionEvent("final", "1", "Explain Flutter offline.", 100),))
        started = asyncio.Event()
        closed = asyncio.Event()

        async def chunks(messages, metrics):
            try:
                yield "An answer in progress."
                started.set()
                await asyncio.Future()
            finally:
                closed.set()

        client = Mock()
        client.astream_messages.side_effect = chunks
        pieces = []

        async def consume():
            async for piece in stream_live_answer(prepared, client, 0, lambda _: None):
                pieces.append(piece)

        task = asyncio.create_task(consume())
        try:
            async with asyncio.timeout(2):
                await started.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(closed.is_set())
                self.assertEqual(pieces, ["An answer in progress."])
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


class LiveRAGRetrievalResourcesTests(unittest.TestCase):
    def test_live_rejects_external_routes_before_preparing_interview_context(self):
        baseline = Settings.from_env()
        for settings, component in (
            (replace(baseline, generation_endpoint="https://invalid.example/v1"), "generation"),
            (replace(baseline, base_url="https://invalid.example/v1",
                     generation_endpoint="http://127.0.0.1:1234/v1"), "embeddings"),
        ):
            with (
                self.subTest(component=component),
                patch("interview_copilot.rag.live_answer.load_professional_inputs") as load_inputs,
                self.assertRaisesRegex(ValueError, f"{component} endpoint on local HTTP loopback"),
                open_live_answer_session(ROOT / "knowledge", settings, profile="hybrid", strategy=None,
                                         top_k=5, no_rag=False, candidate_path=None, job_path=None),
            ):
                self.fail("An external route should be rejected before the session is prepared")
            load_inputs.assert_not_called()

    def test_questions_share_the_provider_and_documents_reuse_the_persisted_embeddings(self):
        settings = Settings("http://127.0.0.1:1234/v1", "test-model", "token", 0.4, 384, 5, 120, 0, False)
        document = technical_hit("outbox", "Persist work through a process restart.").chunk
        corpus = IngestionResult((document,), (document,), ("shared",))
        provider = Mock()
        provider.embed_query.return_value = (1.0, 0.0)
        provider.embed_documents.return_value = ((1.0, 0.0),)
        next_provider = Mock()
        next_provider.embed_query.side_effect = [(1.0, 0.0), EmbeddingUnavailableError("provider offline")]
        with (
            tempfile.TemporaryDirectory() as work,
            patch("interview_copilot.rag.embeddings.LMStudioEmbeddingProvider", side_effect=(provider, next_provider)),
        ):
            with patch.dict("os.environ", {"IC_RAG_INDEX_PATH": str(Path(work) / "index.sqlite3")}):
                with open_retrieval_session(corpus, profile="hybrid", strategy="hybrid", settings=settings) as session:
                    provider.embed_documents.assert_called_once()
                    self.assertEqual(session.search("outbox retry", top_k=5).hits[0].chunk, document)
                    self.assertEqual(session.search("outbox metrics", top_k=5).strategy, "hybrid")
                    provider.embed_documents.assert_called_once()
                    self.assertEqual([call.args[0] for call in provider.embed_query.call_args_list[1:]],
                                     ["outbox retry", "outbox metrics"])
                    provider.close.assert_not_called()
                provider.close.assert_called_once()
                with open_retrieval_session(corpus, profile="hybrid", strategy="hybrid", settings=settings) as session:
                    next_provider.embed_documents.assert_not_called()
                    fallback = session.search("outbox", top_k=5)
                    self.assertEqual((fallback.strategy, fallback.fallback_reason), ("bm25", "provider offline"))
                    self.assertEqual(fallback.hits[0].chunk, document)
                next_provider.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
