"""Read confirmed candidate records and select local professional evidence."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from .context import quote_data
from .retrieval import tokenize
from .token_count import TokenCounter

LOCAL_DIRECTORY = Path("professional/local")
RESUME_DIRECTORY = LOCAL_DIRECTORY / "resumes"
DEFAULT_PROFESSIONAL_BUDGET = 600
# Broad career questions: measured ~600 tokens for six compact experiences, leaving room for a few skills.
BROAD_PROFESSIONAL_BUDGET = 800
_CLIENT_TITLE = re.compile(r"client project: (.+)$")
_MONTHS = {month: index for index, month in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_KINDS = {"experience", "professional_skill", "personal_project", "learning", "education", "personal_answer"}
_PROFILES = {"mobile", "ai", "hybrid"}
_STOP = set("""
a an and are at be can could did do does for from had has have how i in is it of on or our
the their this to use was what when where which who why will with would you your tell me
about experience experienced work job ability skills skill engineer engineering professional
como com da das de do dos e em eu foi no nos na nas o os ou para por qual que se seu sua um
uma você sua sobre experiência profissional trabalho
a about an approach describe example explain give how much many time situation case verified
specific project production led used handled worked implemented built experience confirm confirmed
did result results measure measured metrics quantitative team technology using currently

""".split())
_RESUME_NAME = re.compile(r"[a-f0-9]{64}\.(?:md|markdown|txt)")


@dataclass(frozen=True, slots=True)
class ProfessionalRecord:
    id: str
    kind: str
    title: str
    profiles: tuple[str, ...]
    skills: tuple[str, ...]
    details: str
    results: tuple[str, ...]
    organization: str
    role: str
    fictional: bool
    resume_source: str = ""
    period: str = ""
    source_page: int | None = None

    def reference(self) -> dict:
        return {"id": self.id, "kind": self.kind, "fictional": self.fictional,
                "source": self.resume_source or "candidate_toml",
                **({"page": self.source_page} if self.source_page else {})}

    def as_evidence(self) -> str:
        # Compact rendering only: the stored record is unchanged. Empty fields are dropped.
        client = _CLIENT_TITLE.search(self.title) if self.organization else None
        details = self.details
        if client:
            details = re.sub(rf"^Client project for {re.escape(client[1])}, delivered through "
                             rf"{re.escape(self.organization)}\.\s*", "", details)
        return quote_data({
            "id": self.id, "kind": self.kind, "title": self.title,
            **({"employer": self.organization, "client": client[1]} if client else
               {"organization": self.organization} if self.organization else {}),
            **({"role": self.role} if self.role and self.role not in self.title else {}),
            **({"period": self.period} if self.period else {}),
            **({"skills": self.skills} if self.skills else {}),
            "details": details,
            **({"results": self.results} if self.results else {}),
            **({"fictional": True} if self.fictional else {}),
        })


def period_end(period: str) -> tuple[int, int]:
    """Sort key for how recent a record is; a current role sorts first."""
    if re.search(r"\b(?:present|current|now|atual)\b", period, re.I):
        return (9999, 0)
    found = re.findall(r"(?:\b([A-Za-z]{3})[a-z]*\.?\s+)?\b((?:19|20)\d\d)\b", period)
    if not found:
        return (0, 0)
    month, year = found[-1]
    return (int(year), _MONTHS.get(month.lower(), 0))


def career_records(
    candidate: CandidateProfile, question: str, profile: str, job_description: str = "",
) -> tuple[ProfessionalRecord, ...]:
    """Representative history for a broad question: every role, most recent first, then relevant extras."""
    work = sorted((record for record in candidate.records if profile in record.profiles and not record.fictional
                   and record.kind in {"experience", "personal_project"}),
                  key=lambda record: period_end(record.period), reverse=True)
    extras = tuple(record for record in retrieve_professional(candidate, question, profile, job_description)
                   if record not in work)
    return (*work, *extras)


@dataclass(frozen=True, slots=True)
class CandidateProfile:
    display_name: str
    headline: str
    records: tuple[ProfessionalRecord, ...]


@dataclass(frozen=True, slots=True)
class ProfessionalContext:
    block: str
    tokens: int
    budget: int
    retrieved: int
    used: int
    included: tuple[ProfessionalRecord, ...] = ()


def import_resume(source: Path, directory: Path = RESUME_DIRECTORY) -> Path:
    """Keep a verbatim, private copy. Import does not confirm or extract any claims."""
    suffix = source.suffix.lower()
    if suffix not in (".md", ".markdown", ".txt"):
        raise ValueError("Use a UTF-8 Markdown or text file (.md, .markdown, or .txt)")
    data = source.read_bytes()
    if not data.decode("utf-8-sig").strip():
        raise ValueError("Cannot import an empty résumé")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / (hashlib.sha256(data).hexdigest() + suffix)
    if target.exists() and target.read_bytes() == data:
        return target
    with NamedTemporaryFile(dir=directory, delete=False) as copy:
        temp = Path(copy.name)
        try:
            copy.write(data)
            copy.close()
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    return target


def load_candidate(path: Path, resumes: Path = RESUME_DIRECTORY) -> CandidateProfile:
    managed = path.name.endswith(".interview-profile.json")
    with path.open("rb") as file:
        data = json.load(file) if managed else tomllib.load(file)
    return _load_candidate(data, resumes, managed=managed)


def _load_candidate(data: object, resumes: Path, *, managed: bool = False) -> CandidateProfile:
    if not isinstance(data, dict):
        raise ValueError("Invalid candidate document")
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("Candidate file must declare version = 1")
    fictional = data.get("fictional", False)
    candidate = data.get("candidate", {})
    records = data.get("records", [])
    if type(fictional) is not bool or not isinstance(candidate, dict) or not isinstance(records, list):
        raise ValueError("Invalid candidate fields, records, or fictional flag")
    confirmed = []
    seen = set()
    for record in records:
        if not isinstance(record, dict) or type(record.get("confirmed", False)) is not bool:
            raise ValueError("Each record must be a table with an optional boolean confirmed flag")
        if managed:
            status = record.get("status")
            if status not in ("pending", "confirmed", "rejected"):
                raise ValueError("Invalid record review status")
            if status != "confirmed":
                continue
        elif not record.get("confirmed", False):
            continue
        record_id = _text(record, "id")
        kind = _text(record, "kind")
        profiles = _strings(record, "profiles")
        title, details = _text(record, "title"), _text(record, "details")
        organization, role = _text(record, "organization"), _text(record, "role")
        results = _strings(record, "results")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", record_id) or record_id in seen:
            raise ValueError(f"Invalid or duplicate professional record ID {record_id!r}")
        if kind not in _KINDS or not profiles or set(profiles) - _PROFILES or not title or not details:
            raise ValueError(f"{record_id}: specify a valid kind, profiles, title, and details")
        if kind != "experience" and (organization or role):
            raise ValueError(f"{record_id}: organization and role are reserved for experience records")
        if kind not in ("experience", "personal_project") and results:
            raise ValueError(f"{record_id}: results require an experience or personal project")
        page = None
        if managed:
            source = record.get("source")
            if source not in ("pdf", "text", "manual", "legacy", "legacy_resume") or type(record.get("fictional")) is not bool:
                raise ValueError("Invalid record provenance")
            resume_source = {"pdf": "cv_pdf", "text": "cv_text", "manual": "manual_entry",
                             "legacy": "candidate_toml", "legacy_resume": "imported_legacy_resume"}[source]
            page = record.get("page")
            if page is not None and (source != "pdf" or type(page) is not int or page < 1):
                raise ValueError("Invalid source page")
        else:
            resume_source = _check_resume(record, resumes)
        confirmed.append(ProfessionalRecord(
            record_id, kind, title, profiles, _strings(record, "skills"), details, results, organization, role, fictional or (managed and record["fictional"]), resume_source,
            _text(record, "period"), page,
        ))
        seen.add(record_id)
    return CandidateProfile(_text(candidate, "display_name"), _text(candidate, "headline"), tuple(confirmed))


def _text(data: dict, key: str) -> str:
    value = data.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value.strip()


def _strings(data: dict, key: str) -> tuple[str, ...]:
    values = data.get(key, [])
    if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError(f"{key} must be an array of nonempty strings")
    return tuple(dict.fromkeys(value.strip() for value in values))


def _check_resume(record: dict, resumes: Path) -> str:
    filename, excerpt = _text(record, "resume"), _text(record, "resume_excerpt")
    if not filename and not excerpt:
        return ""
    if not _RESUME_NAME.fullmatch(filename) or not excerpt:
        raise ValueError("A résumé reference requires an imported filename and a verbatim excerpt")
    source = (resumes / filename).read_bytes()
    if hashlib.sha256(source).hexdigest() != Path(filename).stem or excerpt not in source.decode("utf-8-sig"):
        raise ValueError("The cited excerpt does not match the imported résumé")
    return filename


def _stem(term: str) -> str:
    """Just enough suffix folding for "migration" to meet "migrated"; no stemming library."""
    for suffix in ("ions", "ion", "ings", "ing", "ed", "s"):
        if term.endswith(suffix) and len(term) - len(suffix) >= 4:
            return term[:-len(suffix)]
    return term


def retrieve_professional(
    candidate: CandidateProfile, question: str, profile: str, job_description: str = "",
) -> tuple[ProfessionalRecord, ...]:
    question_terms = {_stem(term) for term in tokenize(question) if term not in _STOP}
    job_terms = {_stem(term) for term in tokenize(job_description) if term not in _STOP}
    matches = []
    for record in candidate.records:
        if profile not in record.profiles:
            continue
        terms = {_stem(term) for term in tokenize(" ".join((record.title, record.organization, record.role, record.period, record.details, *record.skills, *record.results)))}
        if record.kind == "education":
            terms.update(_stem(term) for term in ("education", "academic", "degree"))
        relevance = len(question_terms & terms)
        if relevance:
            # A record titled for the named client outranks one that only mentions it ("at Ingresse").
            named = len(question_terms & {_stem(term) for term in tokenize(record.title)})
            matches.append((-relevance, -named, -len(job_terms & terms), record.kind == "learning", record.id, record))
    return tuple(match[-1] for match in sorted(matches))


def build_professional_context(
    records: Iterable[ProfessionalRecord], *, budget: int, counter: TokenCounter, fits_prompt: Callable[[str], bool],
    max_records: int | None = None,
) -> ProfessionalContext:
    """Pack whole confirmed records under the independent and shared token limits."""
    if budget < 1:
        raise ValueError("professional budget must be positive")
    selected = []
    included = []
    block, size, retrieved = "", 0, 0
    for record in records:
        retrieved += 1
        if max_records is not None and len(selected) >= max_records:
            continue
        evidence = record.as_evidence()
        proposed = "\n".join(("<professional_context>", *selected, evidence, "</professional_context>"))
        tokens = counter.count_text(proposed)
        if tokens <= budget and fits_prompt(proposed):
            selected.append(evidence)
            included.append(record)
            block, size = proposed, tokens
    return ProfessionalContext(block, size, budget, retrieved, len(selected), tuple(included))
