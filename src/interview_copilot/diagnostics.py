"""Inspect live-backend configuration locally without starting a session."""

from __future__ import annotations

import argparse
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from .config import DEFAULT_EMBEDDING_MODEL, Settings
from .job_description import read_job_description


def inspect_backend(
    profile: str, *, no_rag: bool, candidate: Path | None, job_description: Path | None,
) -> dict[str, str | None]:
    from .rag.answer import answer_strategy
    from .rag.professional import load_candidate
    from .rag.profiles import load_profiles

    project = "valid"
    try:
        # Run the same parsers as live startup. The diagnostics command discards their output.
        if not Path("pyproject.toml").is_file() or profile not in load_profiles(Path("knowledge")):
            project = "invalid"
        Settings.from_env()
    except (OSError, ValueError, TypeError, AttributeError):
        project = "invalid"

    candidate_result = None
    if candidate is not None:
        try:
            load_candidate(candidate)
            candidate_result = "valid"
        except OSError:
            candidate_result = "unreadable"
        except ValueError:
            candidate_result = "invalid"

    job_result = None
    if job_description is not None:
        try:
            # Read as live startup does, without retaining or returning the contents.
            read_job_description(job_description)
            job_result = "valid"
        except OSError:
            job_result = "unreadable"
        except ValueError:
            job_result = "invalid"

    strategy = "disabled" if no_rag else answer_strategy(profile, None)
    model = os.environ.get("IC_EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODEL
    return {
        "project": project,
        "candidate": candidate_result,
        "job": job_result,
        "strategy": strategy,
        "embedding_model": model if strategy in ("semantic", "hybrid") else None,
    }


def run_diagnostics(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot check-backend", exit_on_error=False)
    parser.add_argument("--profile", choices=("mobile", "ai", "hybrid"), required=True)
    parser.add_argument("--no-rag", action="store_true")
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--job-description", type=Path)
    parser.add_argument("--verify-openai", action="store_true", help="Check OpenAI model access without generating.")
    with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stderr(sink), redirect_stdout(sink):
        try:
            options = parser.parse_args(args)
            result = inspect_backend(
                options.profile, no_rag=options.no_rag, candidate=options.candidate,
                job_description=options.job_description,
            )
            if options.verify_openai:
                from contextlib import closing

                from .llm.openai_provider import OpenAIProvider

                settings = Settings.from_env()
                if not settings.uses_openai:
                    result["openai_status"] = "not_selected"
                else:
                    with closing(OpenAIProvider(settings)) as provider:
                        availability = provider.availability()
                    result["openai_status"] = getattr(availability.error, "code", availability.status.value)
                    result["openai_detail"] = availability.detail
        except (Exception, SystemExit):
            # Keep unexpected parser and dependency errors out of the diagnostic output.
            return 1
    print(json.dumps(result))
    return 0
