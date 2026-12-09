"""Interview profiles and their permitted knowledge directories."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

CATEGORY_DIRS: dict[str, str] = {
    "mobile": "technical/mobile",
    "ai": "technical/ai",
    "shared": "technical/shared",
    "professional": "professional",
}


@dataclass(frozen=True, slots=True)
class InterviewProfile:
    id: str
    name: str
    specialties: tuple[str, ...]
    knowledge_dirs: tuple[str, ...]
    english_level: str
    generation_instructions: str


def _read_text(data: dict[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value.strip()


def _read_strings(data: dict[str, object], key: str) -> tuple[str, ...]:
    value = data.get(key)
    if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{key} must be a non-empty array of non-empty strings")
    return tuple(item.strip() for item in value)


def load_profiles(root: Path) -> dict[str, InterviewProfile]:
    """Load profiles from the knowledge root's profiles directory."""
    directory = root / "profiles"
    profiles: dict[str, InterviewProfile] = {}
    for path in sorted(directory.glob("*.toml")):
        try:
            with path.open("rb") as file:
                data = tomllib.load(file)
            profile_id = _read_text(data, "id")
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", profile_id):
                raise ValueError(
                    "id must start with a lowercase letter or digit and contain only "
                    "lowercase letters, digits, hyphens or underscores"
                )
            if profile_id in profiles:
                raise ValueError(f"duplicate profile id {profile_id!r}")

            knowledge_dirs = _read_strings(data, "knowledge_dirs")
            for entry in knowledge_dirs:
                if entry not in CATEGORY_DIRS.values():
                    raise ValueError(f"unknown knowledge directory {entry!r}; use {', '.join(CATEGORY_DIRS.values())}")

            profiles[profile_id] = InterviewProfile(
                id=profile_id,
                name=_read_text(data, "name"),
                specialties=_read_strings(data, "specialties"),
                knowledge_dirs=knowledge_dirs,
                english_level=_read_text(data, "english_level"),
                generation_instructions=_read_text(data, "generation_instructions"),
            )
        except (OSError, ValueError) as error:
            raise ValueError(f"Could not load interview profile {path}: {error}") from error

    if not profiles:
        raise ValueError(f"No interview profiles found in {directory}. Add a profile TOML file there.")
    return profiles
