import io
import re
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from interview_copilot.main import main
from interview_copilot.rag.chunking import chunk_markdown
from interview_copilot.rag.ingestion import ingest_knowledge
from interview_copilot.rag.profiles import load_profiles


TESTS_DIR = Path(__file__).resolve().parent
KNOWLEDGE_FIXTURES = TESTS_DIR / "fixtures" / "rag" / "knowledge"
PROJECT_PROFILES = TESTS_DIR.parent / "knowledge" / "profiles"
CATEGORY_PROFILES = {
    "mobile": {"mobile", "hybrid"},
    "ai": {"ai", "hybrid"},
    "shared": {"mobile", "ai", "hybrid"},
    "professional": {"mobile", "ai", "hybrid"},
}
PROFILE_CATEGORIES = {
    "mobile": {"mobile", "shared", "professional"},
    "ai": {"ai", "shared", "professional"},
    "hybrid": set(CATEGORY_PROFILES),
}


class KnowledgeIngestionTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.knowledge = self.workspace / "knowledge"
        shutil.copytree(KNOWLEDGE_FIXTURES, self.knowledge)
        shutil.copytree(PROJECT_PROFILES, self.knowledge / "profiles")

    def test_loads_profile_configuration_for_the_three_interview_roles(self):
        profiles = load_profiles(self.knowledge)
        self.assertEqual(set(profiles), set(PROFILE_CATEGORIES))
        for profile_id, categories in PROFILE_CATEGORIES.items():
            with self.subTest(profile=profile_id):
                profile = profiles[profile_id]
                self.assertEqual(profile.id, profile_id)
                self.assertEqual(profile.english_level, "C1")
                self.assertTrue(profile.name)
                self.assertTrue(profile.specialties)
                self.assertTrue(profile.generation_instructions)
                self.assertEqual(
                    set(profile.knowledge_dirs),
                    {"professional" if c == "professional" else f"technical/{c}" for c in categories},
                )

    def test_ingests_nested_markdown_once_and_copies_metadata_to_chunks(self):
        (self.knowledge / "technical" / "mobile" / "ignored.txt").write_text("# Ignore me\n", encoding="utf-8")
        result = ingest_knowledge(self.knowledge)
        self.assertEqual(Counter(doc.category for doc in result.documents), Counter({c: 1 for c in CATEGORY_PROFILES}))
        documents = {doc.path: doc for doc in result.documents}
        self.assertEqual(len(documents), len(result.documents))

        mobile = documents["technical/mobile/flutter/lifecycle.md"]
        self.assertEqual(mobile.title, "Mobile state ownership")
        self.assertEqual(mobile.source, "fixture://mobile/lifecycle")
        self.assertEqual(mobile.version, "1.2")
        shared = documents["technical/shared/git.md"]
        self.assertEqual(shared.title, "Git history")
        self.assertIsNone(shared.version)
        self.assertTrue(shared.source)

        self.assertEqual({chunk.path for chunk in result.chunks}, set(documents))
        self.assertEqual(len({chunk.id for chunk in result.chunks}), len(result.chunks))
        for chunk in result.chunks:
            with self.subTest(path=chunk.path, section=chunk.section):
                document = documents[chunk.path]
                self.assertEqual(chunk.category, document.category)
                self.assertEqual(chunk.title, document.title)
                self.assertEqual(chunk.source, document.source)
                self.assertEqual(chunk.version, document.version)
                self.assertEqual(set(chunk.profiles), CATEGORY_PROFILES[chunk.category])
                self.assertTrue(chunk.content.strip())
                self.assertNotIn('source = "fixture://mobile/lifecycle"', chunk.content)

    def test_filters_by_profile_without_changing_shared_chunk_ids_or_annotations(self):
        all_chunks = ingest_knowledge(self.knowledge).chunks
        for profile_id, categories in PROFILE_CATEGORIES.items():
            with self.subTest(profile=profile_id):
                result = ingest_knowledge(self.knowledge, profile=profile_id)
                self.assertEqual({doc.category for doc in result.documents}, categories)
                self.assertEqual(
                    {chunk.id: chunk for chunk in result.chunks},
                    {chunk.id: chunk for chunk in all_chunks if chunk.category in categories},
                )

    def test_ingestion_rejects_an_unknown_profile(self):
        with self.assertRaisesRegex(ValueError, r"Unknown interview profile 'unknown'"):
            ingest_knowledge(self.knowledge, profile="unknown")

    def test_invalid_front_matter_identifies_the_document(self):
        document = self.knowledge / "technical" / "ai" / "evaluation.md"
        document.write_text('+++\nversion = "unterminated\n+++\n\n# Retrieval evaluation\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, r"technical/ai/evaluation\.md: invalid TOML front matter"):
            ingest_knowledge(self.knowledge)

    def test_profile_cannot_use_an_escaping_knowledge_directory(self):
        path = self.knowledge / "profiles" / "mobile.toml"
        profile = path.read_text(encoding="utf-8").replace('"technical/mobile"', '"../technical/mobile"')
        path.write_text(profile, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, r"mobile\.toml: unknown knowledge directory '\.\./technical/mobile'"):
            load_profiles(self.knowledge)

    def test_chunk_ids_and_order_are_stable_across_ingestion_runs_and_relocation(self):
        original = ingest_knowledge(self.knowledge)
        self.assertEqual(ingest_knowledge(self.knowledge).chunks, original.chunks)
        relocated = self.workspace / "relocated"
        shutil.copytree(self.knowledge, relocated)
        self.assertEqual(ingest_knowledge(relocated).chunks, original.chunks)

    def test_ingest_cli_reports_document_and_chunk_counts_for_permitted_categories(self):
        result = ingest_knowledge(self.knowledge, profile="mobile", chunk_size=120, overlap=20)
        chunk_counts = Counter(chunk.category for chunk in result.chunks)
        output = io.StringIO()
        argv = [
            "interview-copilot", "rag", "ingest", "--profile", "mobile", "--chunk-size", "120", "--overlap", "20",
        ]
        with chdir(self.workspace), patch.object(sys, "argv", argv), redirect_stdout(output):
            with self.assertRaises(SystemExit) as stopped:
                main()
        self.assertEqual(stopped.exception.code, 0)
        self.assertIn("Profile: mobile", output.getvalue())
        self.assertRegex(output.getvalue(), r"Category\s+Documents\s+Chunks")
        rows = {
            category: (int(documents), int(chunks))
            for category, documents, chunks in re.findall(r"^(\w+)\s+(\d+)\s+(\d+)\s*$", output.getvalue(), re.M)
        }
        expected = {category: (1, chunk_counts[category]) for category in PROFILE_CATEGORIES["mobile"]}
        expected["Total"] = (len(result.documents), len(result.chunks))
        self.assertEqual(rows, expected)


class MarkdownChunkingTests(unittest.TestCase):
    def test_preserves_heading_ancestry_and_an_oversized_fenced_block(self):
        fence = '````dart\n# This is code, not a heading\nprint("```");\n' + "log(longValue);\n" * 12 + "````"
        text = f"# Guide\n\n## Integration\n\n### Setup\n\n{fence}\n\n## Appendix\n\nOther information.\n"
        chunks = chunk_markdown(text, fallback_title="fallback", chunk_size=90, overlap=15)
        code_chunks = [chunk for chunk in chunks if fence in chunk.content]
        self.assertEqual(len(code_chunks), 1)
        self.assertEqual(code_chunks[0].title, "Guide")
        self.assertEqual(code_chunks[0].section, "Guide > Integration > Setup")
        self.assertTrue(any(chunk.section == "Guide > Appendix" for chunk in chunks))
        self.assertTrue(all("This is code" not in chunk.section for chunk in chunks))
        self.assertNotIn("Guide", {chunk.section for chunk in chunks})

    def test_preserves_setext_titles_and_indented_code(self):
        code = "    # Code, not a heading\n    print('hello')"
        text = f"Document title\n==============\n\nCode example\n------------\n\n{code}\n"
        chunks = chunk_markdown(text, fallback_title="fallback", chunk_size=25, overlap=0)
        code_chunks = [chunk for chunk in chunks if code in chunk.content]
        self.assertEqual(len(code_chunks), 1)
        self.assertEqual(code_chunks[0].title, "Document title")
        self.assertEqual(code_chunks[0].section, "Document title > Code example")

    def test_splits_long_plain_text_with_the_requested_character_overlap(self):
        text = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
        chunks = chunk_markdown(text, fallback_title="Plain text", chunk_size=20, overlap=5)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk.content) <= 20 for chunk in chunks))
        self.assertEqual(chunks[0].title, "Plain text")
        self.assertTrue(all(left.content[-5:] == right.content[:5] for left, right in zip(chunks, chunks[1:])))
        self.assertEqual(chunks[0].content + "".join(chunk.content[5:] for chunk in chunks[1:]), text)

    def test_rejects_nonpositive_size_and_out_of_range_overlap(self):
        for size, overlap in ((0, 0), (-1, 0), (12, -1), (12, 12), (12, 13)):
            with self.subTest(size=size, overlap=overlap):
                with self.assertRaises(ValueError):
                    chunk_markdown("Text", fallback_title="Title", chunk_size=size, overlap=overlap)
