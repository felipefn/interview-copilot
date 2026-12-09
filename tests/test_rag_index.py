import io
import os
import shutil
import sqlite3
import struct
import tempfile
import unittest
from contextlib import chdir, closing, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from interview_copilot.rag.cli import run_rag
from interview_copilot.rag.embeddings import EmbeddingConfiguration, EmbeddingError, EmbeddingUnavailableError
from interview_copilot.rag.index import SQLiteIndexStore
from interview_copilot.rag.ingestion import ingest_knowledge

TESTS = Path(__file__).resolve().parent
CONFIGURATION = EmbeddingConfiguration("test-model", "http://localhost/v1/embeddings", "search_document: ", "search_query: ")


class MockProvider:
    def __init__(self, vector=(1.0, 0.5), *, document_error=None, query_error=None):
        self.vector = vector
        self.document_error = document_error
        self.query_error = query_error
        self.documents = []
        self.queries = []

    def embed_documents(self, texts):
        self.documents.extend(texts)
        if self.document_error is not None:
            raise self.document_error
        return [self.vector for _ in texts]

    def embed_query(self, query):
        self.queries.append(query)
        if self.query_error is not None:
            raise self.query_error
        return self.vector

    def close(self):
        pass


class SQLiteIndexTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.knowledge = self.workspace / "knowledge"
        shutil.copytree(TESTS / "fixtures" / "rag" / "knowledge", self.knowledge)
        shutil.copytree(TESTS.parent / "knowledge" / "profiles", self.knowledge / "profiles")
        self.path = self.workspace / "cache" / "index.sqlite3"
        self.store = SQLiteIndexStore(self.path)

    def write(self, name, body):
        path = self.knowledge / name
        path.write_text(body, encoding="utf-8")
        return path

    def update(self, provider, configuration=CONFIGURATION, *, profile=None, **options):
        corpus = ingest_knowledge(self.knowledge, profile=profile)
        return self.store.update(corpus, provider, configuration, scoped=profile is not None, **options)

    def rows(self, sql, bindings=()):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql, bindings).fetchall()

    def run_cli(self, *args, provider=None):
        output = io.StringIO()
        with (
            chdir(self.workspace),
            patch.dict(os.environ, {"IC_RAG_INDEX_PATH": str(self.path)}, clear=True),
            patch("interview_copilot.rag.embeddings.LMStudioEmbeddingProvider", return_value=provider) as factory,
            redirect_stdout(output),
        ):
            self.assertEqual(run_rag(list(args)), 0)
        if provider is None:
            factory.assert_not_called()
        return output.getvalue()

    def test_persistence_between_instances_and_float32_storage(self):
        initial = self.update(MockProvider())
        self.assertGreater(initial.generated, 0)
        self.assertEqual(initial.new, len(initial.embeddings))
        dimension, data, input_hash, model = self.rows("SELECT dimension, vector, input_hash, model FROM chunks LIMIT 1")[0]
        self.assertEqual((dimension, data), (2, struct.pack("<ff", 1.0, 0.5)))
        self.assertRegex(input_hash, "^[0-9a-f]{64}$")
        self.assertEqual(model, CONFIGURATION.model)

        reopened = SQLiteIndexStore(self.path)
        status = reopened.status()
        self.assertEqual(status.documents, len(ingest_knowledge(self.knowledge).documents))
        self.assertEqual(status.chunks, initial.new)
        self.assertEqual(status.embeddings, initial.new)
        self.assertEqual(status.models, (CONFIGURATION.model,))
        self.assertGreater(status.size_bytes, 0)
        offline = MockProvider(document_error=EmbeddingUnavailableError("offline"))
        again = reopened.update(ingest_knowledge(self.knowledge), offline, CONFIGURATION)
        self.assertEqual(again.embeddings, initial.embeddings)
        self.assertEqual(again.reused, initial.new)
        self.assertEqual(offline.documents, [])

    def test_only_new_and_edited_documents_are_embedded_and_deleted_documents_are_removed(self):
        edited = self.write("technical/mobile/edit.md", "# Edit\n\nOld body")
        removed = self.write("technical/mobile/remove.md", "# Remove\n\nObsolete body")
        original = self.update(MockProvider())
        edited.write_text("# Edit\n\nUpdated body", encoding="utf-8")
        removed.unlink()
        self.write("technical/mobile/new.md", "# New\n\nNew body")

        provider = MockProvider()
        update = self.update(provider)
        self.assertEqual((update.new, update.changed, update.reused, update.removed), (1, 1, original.new - 2, 1))
        self.assertEqual(update.generated, 2)
        self.assertEqual(provider.documents, [
            chunk.embedding_text() for chunk in ingest_knowledge(self.knowledge).chunks
            if chunk.path in {"technical/mobile/edit.md", "technical/mobile/new.md"}
        ])
        self.assertEqual(self.rows("SELECT path FROM documents WHERE path = 'technical/mobile/remove.md'"), [])
        self.assertEqual(self.store.status().chunks, original.new)

    def test_metadata_only_changes_reuse_vectors_and_title_changes_invalidate_them(self):
        path = self.write("professional/story.md", '+++\nsource = "original"\nversion = "1"\n+++\n# Story\n\nFacts')
        self.update(MockProvider())
        path.write_text('+++\nsource = "updated"\nversion = "2"\n+++\n# Story\n\nFacts', encoding="utf-8")
        provider = MockProvider()
        metadata = self.update(provider)
        self.assertEqual((metadata.changed, metadata.generated, provider.documents), (1, 0, []))
        self.assertEqual(self.rows("SELECT source, version FROM documents WHERE path = 'professional/story.md'"), [("updated", "2")])

        path.write_text('+++\ntitle = "Better title"\n+++\n# Story\n\nFacts', encoding="utf-8")
        renamed = self.update(provider)
        self.assertEqual((renamed.changed, renamed.generated), (1, 1))
        self.assertIn("Better title", provider.documents[0])

    def test_reuses_effective_input_for_a_new_chunk_id(self):
        path = self.write("technical/mobile/original.md", "# Same title\n\nSame body")
        self.update(MockProvider())
        path.rename(path.with_name("renamed.md"))
        provider = MockProvider()
        update = self.update(provider)
        self.assertEqual((update.new, update.removed, update.generated, provider.documents), (1, 1, 0, []))

    def test_invalidates_on_model_or_embedding_configuration_change(self):
        initial = self.update(MockProvider())
        different_model = replace(CONFIGURATION, model="updated-model")
        for configuration in (different_model, replace(different_model, document_prefix="other input: "),
                              replace(different_model, endpoint="http://other/v1/embeddings")):
            with self.subTest(configuration=configuration):
                provider = MockProvider()
                update = self.update(provider, configuration)
                self.assertEqual((update.changed, update.generated), (initial.new, initial.generated))
                self.assertEqual(self.store.status().models, (configuration.model,))

    def test_profile_updates_share_embeddings_and_preserve_unselected_chunks(self):
        mobile = self.update(MockProvider(), profile="mobile")
        ai = self.update(MockProvider(), profile="ai")
        self.assertEqual(ai.new, len(self.rows("SELECT path FROM chunks WHERE path LIKE 'technical/ai/%'")))
        self.assertEqual(ai.generated, ai.new)
        self.assertGreater(ai.reused, 0)
        self.assertEqual(self.store.status().chunks, mobile.new + ai.new)
        hybrid = self.update(MockProvider(), profile="hybrid")
        self.assertEqual((hybrid.generated, hybrid.reused), (0, mobile.new + ai.new))

        self.write("technical/mobile/extra.md", "# New input\n\nNew section")
        drift = self.update(MockProvider((1.0, 0.5, 0.25)), profile="mobile")
        self.assertEqual(drift.generated, mobile.new + 1)
        self.assertEqual(self.store.status().chunks, mobile.new + ai.new + 1)
        self.assertEqual(self.rows("SELECT DISTINCT dimension FROM chunks WHERE path LIKE 'technical/ai/%'"), [(None,)])
        refreshed = self.update(MockProvider((1.0, 0.5, 0.25)), profile="ai")
        self.assertEqual(refreshed.generated, ai.new)
        self.assertEqual(self.rows("SELECT DISTINCT dimension FROM chunks"), [(3,)])

    def test_filtered_pruning_removes_only_obsolete_chunks_in_the_selected_categories(self):
        mobile = self.write("technical/mobile/remove-mobile.md", "# Mobile\n\nMobile body")
        ai = self.write("technical/ai/remove-ai.md", "# AI\n\nAI body")
        self.update(MockProvider())
        mobile.unlink()
        ai.unlink()
        update = self.update(MockProvider(), profile="mobile")
        self.assertEqual(update.removed, 1)
        self.assertEqual(self.rows("SELECT path FROM documents WHERE path LIKE '%/remove-%.md'"), [("technical/ai/remove-ai.md",)])
        self.assertEqual(self.update(MockProvider()).removed, 1)

    def test_failed_updates_leave_all_metadata_and_vectors_unchanged(self):
        path = self.write("technical/ai/extra.md", "# Old\n\nOld content")
        self.update(MockProvider())
        docs_before = self.rows("SELECT * FROM documents ORDER BY path")
        chunks_before = self.rows("SELECT * FROM chunks ORDER BY path, position")
        path.unlink()
        self.write("technical/ai/new.md", "# New\n\nNew content")
        for provider in (MockProvider(document_error=EmbeddingUnavailableError("offline")),
                         MockProvider((float("nan"), 1.0)), MockProvider((1e40, 1.0))):
            with self.subTest(provider=provider):
                with self.assertRaises(EmbeddingError):
                    self.update(provider)
                self.assertEqual(self.rows("SELECT * FROM documents ORDER BY path"), docs_before)
                self.assertEqual(self.rows("SELECT * FROM chunks ORDER BY path, position"), chunks_before)

        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER reject_insert BEFORE INSERT ON chunks BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "test failure"):
            self.update(MockProvider())
        self.assertEqual(self.rows("SELECT * FROM documents ORDER BY path"), docs_before)
        self.assertEqual(self.rows("SELECT * FROM chunks ORDER BY path, position"), chunks_before)

    def test_rebuild_replaces_all_vectors_and_removes_obsolete_records(self):
        obsolete = self.write("technical/ai/obsolete.md", "# Obsolete\n\nOld content")
        initial = self.update(MockProvider())
        obsolete.unlink()
        rebuilt = self.update(MockProvider((0.5, 1.0)), rebuild=True)
        self.assertEqual((rebuilt.new, rebuilt.changed, rebuilt.reused, rebuilt.removed), (0, initial.new - 1, 0, 1))
        self.assertEqual(rebuilt.generated, initial.generated - 1)
        self.assertEqual(set(rebuilt.embeddings), {(0.5, 1.0)})

    def test_cli_status_rebuild_and_retrievers_share_the_configured_database(self):
        self.assertIn("Total chunks: 0", self.run_cli("index", "--status"))
        self.assertFalse(self.path.exists())
        self.assertIn("Search latency:", self.run_cli("search", "flutter", "--profile", "mobile"))
        self.assertFalse(self.path.exists())
        report = self.run_cli("index", "--profile", "mobile", provider=MockProvider())
        self.assertIn("New chunks:", report)
        self.assertIn("Indexing time:", report)
        self.assertIn(f"Index path: {self.path}", report)
        self.assertIn("Embeddings generated: 0", self.run_cli("index", "--profile", "mobile", provider=MockProvider()))
        rebuild = self.run_cli("index", "--profile", "mobile", "--rebuild", provider=MockProvider())
        self.assertRegex(rebuild, r"Embeddings generated: [1-9]\d*")
        for strategy in ("semantic", "hybrid"):
            provider = MockProvider(document_error=EmbeddingUnavailableError("should use cache"))
            report = self.run_cli("search", "flutter", "--profile", "mobile", "--strategy", strategy, provider=provider)
            self.assertIn("Search latency:", report)
            self.assertEqual(provider.documents, [])
            self.assertEqual(provider.queries, ["flutter"])
        offline = MockProvider(query_error=EmbeddingUnavailableError("test offline"))
        report = self.run_cli("search", "flutter", "--profile", "mobile", "--strategy", "hybrid",
                              "--fallback-bm25", provider=offline)
        self.assertIn("Fallback to BM25: Semantic query failed: test offline", report)

    def test_cli_refreshes_cached_dimensions_when_the_model_changes_under_the_same_id(self):
        self.run_cli("index", provider=MockProvider())
        provider = MockProvider((1.0, 0.5, 0.25))
        self.run_cli("search", "flutter", "--strategy", "semantic", provider=provider)
        self.assertTrue(provider.documents)
        self.assertEqual(self.rows("SELECT DISTINCT dimension FROM chunks"), [(3,)])


if __name__ == "__main__":
    unittest.main()
