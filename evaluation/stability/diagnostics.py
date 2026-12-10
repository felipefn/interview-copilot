"""Read-only stability probes. Export counts and statuses, with no secrets or document text."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import stat
from urllib.request import Request, urlopen

from interview_copilot.config import DEFAULT_EMBEDDING_MODEL, Settings
from interview_copilot.rag.answer import load_professional_inputs
from summarize import jsonl


def run(run_directory):
    token = os.environ.get("IC_LMSTUDIO_API_KEY", "lm-studio")
    request = Request("http://127.0.0.1:1234/api/v1/models", headers={"Authorization": f"Bearer {token}"})
    with urlopen(request, timeout=4) as response:
        catalog = json.load(response)["models"]
    relevant = {name: {"in_catalog": any(m["key"] == name for m in catalog),
                       "loaded": any(m["loaded_instances"] for m in catalog if m["key"] == name)}
                for name in ("qwen3.5-9b-mlx", os.environ.get("IC_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL))}
    candidate = Path("professional/examples/candidate-fictional.toml")
    job = Path("evaluation/stability/job-fictional.md")
    profile, description = load_professional_inputs(Settings.from_env(), candidate, job)
    db_file = run_directory / "history" / "sessions.sqlite3"
    database = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True)
    with database:
        integrity = database.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_keys = database.execute("PRAGMA foreign_key_check").fetchall()
        counts = {table: database.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                  for table in ("sessions", "questions", "generations")}
        auxiliary_files = sorted(p.name for p in db_file.parent.iterdir() if p != db_file)
    database.close()
    expected = {"events.jsonl", "prompt-context.jsonl", "resources.jsonl", "driver.log"}
    serialized = b"".join((run_directory / name).read_bytes() for name in expected)
    private_markers = [b"candidate-fictional.toml", b"job-fictional.md"]
    if "IC_LMSTUDIO_API_KEY" in os.environ:
        private_markers.append(token.encode())
    events = jsonl(run_directory / "events.jsonl")
    return {"lm_catalog": relevant, "fictional_candidate_valid": profile is not None, "fictional_job_valid": bool(description),
            "source_from_session": next(e["audio_source"] for e in events if e["type"] == "session.started"),
            "sqlite_integrity": integrity, "foreign_key_violations": len(foreign_keys), "row_counts": counts,
            "history_dir_mode": oct(stat.S_IMODE(db_file.parent.stat().st_mode)),
            "database_mode": oct(stat.S_IMODE(db_file.stat().st_mode)), "auxiliary_files_after_stop": auxiliary_files,
            "private_markers_in_telemetry": sum(marker in serialized for marker in private_markers)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(args.run_directory), indent=2) + "\n")
