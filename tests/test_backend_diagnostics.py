"""Read-only checks use the live parsers without emitting professional content."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]


class BackendDiagnosticsTests(unittest.TestCase):
    def probe(self, *args, directory=PROJECT):
        return subprocess.run(
            [sys.executable, "-m", "interview_copilot", "check-backend", *args],
            cwd=directory,
            env={
                **os.environ,
                "PYTHONPATH": str(PROJECT / "src"),
                "IC_LMSTUDIO_API_KEY": "FICTITIOUS_PRIVATE_KEY",
                "IC_EMBEDDING_MODEL": "fictional-embedding-model",
                "IC_MAX_TOKENS": "FICTITIOUS_PRIVATE_ENV",
            },
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )

    def test_strategy_and_absent_professional_files(self):
        for profile, flags, strategy, embeddings in (
            ("mobile", [], "bm25", None),
            ("ai", [], "bm25", None),
            ("hybrid", [], "hybrid", "fictional-embedding-model"),
            ("hybrid", ["--no-rag"], "disabled", None),
        ):
            with self.subTest(profile=profile, flags=flags):
                probe = self.probe("--profile", profile, *flags)
                self.assertEqual(json.loads(probe.stdout), {
                    "project": "valid",
                    "candidate": None,
                    "job": None,
                    "strategy": strategy,
                    "embedding_model": embeddings,
                })
                self.assertEqual(probe.stderr, "")

    def test_production_validation_and_private_diagnostic_output(self):
        with tempfile.TemporaryDirectory() as root:
            candidate = Path(root) / "FICTITIOUS_PRIVATE_CANDIDATE.toml"
            job = Path(root) / "FICTITIOUS_PRIVATE_JOB.md"
            job.write_text("FICTITIOUS_PRIVATE_VACANCY", encoding="utf-8")
            candidate.write_text("""
version = 1
[[records]]
confirmed = true
id = "FICTITIOUS_PRIVATE_RESUME_EXCERPT"
""", encoding="utf-8")
            args = ("--profile", "ai", "--candidate", str(candidate), "--job-description", str(job))
            probe = self.probe(*args)
            self.assertEqual(json.loads(probe.stdout)["candidate"], "invalid")
            self.assertEqual(json.loads(probe.stdout)["job"], "valid")
            self.assertNotIn("FICTITIOUS_PRIVATE", probe.stdout + probe.stderr)

            candidate.write_text("[FICTITIOUS_PRIVATE_UNCLOSED_TOML", encoding="utf-8")
            job.write_bytes(b"FICTITIOUS_PRIVATE_VACANCY\xff")
            probe = self.probe(*args)
            self.assertEqual(json.loads(probe.stdout)["candidate"], "invalid")
            self.assertEqual(json.loads(probe.stdout)["job"], "invalid")
            self.assertNotIn("FICTITIOUS_PRIVATE", probe.stdout + probe.stderr)

            candidate.write_text('version = 1\nfictional = true\n[candidate]\ndisplay_name = "FICTITIOUS_PRIVATE_NAME"\n',
                                 encoding="utf-8")
            job.write_text("FICTITIOUS_PRIVATE_VACANCY", encoding="utf-8-sig")
            probe = self.probe(*args)
            self.assertEqual(json.loads(probe.stdout)["candidate"], "valid")
            self.assertEqual(json.loads(probe.stdout)["job"], "valid")
            self.assertNotIn("FICTITIOUS_PRIVATE", probe.stdout + probe.stderr)

    def test_missing_paths_return_independent_results(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            candidate = root / "FICTITIOUS_PRIVATE_MISSING_CANDIDATE"
            job = root / "FICTITIOUS_PRIVATE_MISSING_JOB"
            (root / "pyproject.toml").write_text("FICTITIOUS_PRIVATE_BAD_PROJECT", encoding="utf-8")
            probe = self.probe("--profile", "mobile", "--candidate", str(candidate), "--job-description", str(job),
                               directory=root)
            results = json.loads(probe.stdout)
            self.assertEqual(results["project"], "invalid")
            self.assertEqual(results["candidate"], "unreadable")
            self.assertEqual(results["job"], "unreadable")
            self.assertNotIn("FICTITIOUS_PRIVATE", probe.stdout + probe.stderr)

            # With a valid selected profile, the malformed settings file still fails.
            profiles = root / "knowledge" / "profiles"
            profiles.mkdir(parents=True)
            (profiles / "mobile.toml").write_bytes((PROJECT / "knowledge/profiles/mobile.toml").read_bytes())
            probe = self.probe("--profile", "mobile", directory=root)
            self.assertEqual(json.loads(probe.stdout)["project"], "invalid")
            self.assertNotIn("FICTITIOUS_PRIVATE", probe.stdout + probe.stderr)
