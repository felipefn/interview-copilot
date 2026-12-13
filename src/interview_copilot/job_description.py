"""Load the one selected vacancy. Managed labels are for the editor only."""

import json
from pathlib import Path


def read_job_description(path: Path) -> str:
    if not path.name.endswith(".interview-job.json"):
        try:
            return path.read_text(encoding="utf-8-sig")
        except UnicodeError:
            raise ValueError("The job description must contain valid UTF-8 text") from None

    with path.open("rb") as file:
        raw = file.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("The saved job description exceeds its size limit")
    try:
        job = json.loads(raw.decode("utf-8"))
        if not isinstance(job, dict) or type(job.get("version")) is not int or job["version"] != 1:
            raise ValueError
        body = job["description"]
        if not isinstance(body, str) or not body.strip() or len(body.encode("utf-8")) > 512 * 1024:
            raise ValueError
        if any(not isinstance(job.get(field, ""), str) for field in ("title", "company")):
            raise ValueError
        return body
    except (ValueError, KeyError, RecursionError):
        raise ValueError("The saved job description is invalid. Review it in the job editor") from None
