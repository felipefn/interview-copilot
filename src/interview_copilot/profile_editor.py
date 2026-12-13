"""Private subprocess bridge for explicitly copying an existing Candidate TOML."""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path
from uuid import uuid4

from .rag.professional import RESUME_DIRECTORY, _KINDS, _PROFILES, _load_candidate


def editor_copy(path: Path) -> dict:
    with path.open("rb") as file:
        raw = file.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ValueError("Candidate too large")
    data = tomllib.loads(raw.decode("utf-8"))
    candidate = _load_candidate(data, RESUME_DIRECTORY)
    confirmed = {item.id: item for item in candidate.records}
    rows = []
    for original in data.get("records", []):
        def text(key: str) -> str:
            value = original.get(key)
            return value if isinstance(value, str) else ""

        def strings(key: str) -> list[str]:
            value = original.get(key)
            return [item for item in value if isinstance(item, str) and item.strip()] if isinstance(value, list) else []

        verified = confirmed[text("id").strip()] if original.get("confirmed") else None
        kind = text("kind")
        rows.append({
            "id": verified.id if verified else uuid4().hex,
            "kind": kind if kind in _KINDS else None,
            "status": "confirmed" if verified else "pending",
            "source": "legacy_resume" if verified and verified.resume_source else "legacy",
            "title": text("title"), "details": text("details"), "organization": text("organization"),
            "role": text("role"), "period": text("period"), "skills": strings("skills"), "results": strings("results"),
            "profiles": sorted(set(strings("profiles")) & _PROFILES),
            "excerpt": text("resume_excerpt"), "fictional": data.get("fictional", False),
        })
    return {"version": 1, "candidate": {"display_name": candidate.display_name, "headline": candidate.headline},
            "records": rows}


def run_profile_editor_read(arguments: list[str]) -> int:
    if len(arguments) != 1:
        return 2
    try:
        # Private IPC to the native editor. Keep even malformed input out of stderr.
        sys.stdout.write(json.dumps(editor_copy(Path(arguments[0])), ensure_ascii=False))
    except (OSError, ValueError, UnicodeError, RecursionError):
        return 1
    return 0
