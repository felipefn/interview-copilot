"""Restrict how candidate evidence can be used, with limited diagnostic checks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from collections.abc import Sequence

from ..adaptive_question import AnswerStyle, QuestionPlan
from .professional import CandidateProfile, ProfessionalRecord, retrieve_professional

_PAST = re.compile(
    r"\b(?:tell (?:me|us) about|describe|give (?:me|us)?)\s+(?:a |an )?(?:verified )?(?:time|situation|case)\b"
    r"|\bexample (?:from your|of your|of a time|when you)\b"
    r"|\b(?:have you (?:ever|used|built|led|worked|handled)|(?:how|what|when|where|why) did you)\b", re.I,
)
_HYPOTHETICAL = re.compile(r"^\s*(?:how|what|when|where|why) (?:would|could|should) you\b|\bhypothetical\b", re.I)
_BACKGROUND = re.compile(
    r"\b(?:your (?:experience|skills|background|education|academic background|degree)|currently (?:learning|studying)|(?:what|which) (?:skills|technologies) do you know"
    r"|do you have (?:professional |production )?experience|are you (?:learning|familiar with))\b", re.I,
)
_QUANTITATIVE = re.compile(
    r"\b(?:what|which)\s+(?:quantitative|measurable|numeric|percentage|measured)\b"
    r"|\b(?:how (?:many|much|long)|by how much|metrics|percentage|quantif\w*)\b", re.I,
)
_VERIFIED_EXAMPLE = re.compile(r"\b(?:verified|documented|confirmed) (?:time|experience|case|example)\b", re.I)
_BUILD_ON_EXAMPLE = re.compile(r"\b(?:would|could|should) you\b", re.I)
_OUTCOME = re.compile(r"\b(?:what (?:was|were) (?:the |your )?(?:result|outcome)s?|what changed afterward)\b", re.I)
_MEASUREMENT = re.compile(
    r"(?<!\w)(?:[$€£]\s*\d[\d,.]*|\d[\d,.]*\s*(?:%|percent\b|ms\b|seconds?\b|minutes?\b|hours?\b|days?\b"
    r"|users?\b|requests?\b|dollars?\b|euros?\b|x\b))", re.I,
)
_PERSONAL = re.compile(r"\b(?:I|we|my|our)\b", re.I)
_PAST_CLAIM = re.compile(
    r"\b(?:I|we)\s+(?:have\s+|had\s+)?(?:built|led|worked|shipped|implemented|designed|managed|reduced|increased"
    r"|deployed|used|tested|handled|owned|delivered|ran|measured)\b", re.I,
)
_EXPERIENCE_DENIAL = re.compile(
    r"\b(?:I|we)\s+(?:have|had)\s+(?:no|never had)\s+(?:direct |production |professional )?experience\b"
    r"|\b(?:I|we)(?:'ve|’ve| have)\s+never\s+(?:used|worked|operated|done|led)\b", re.I,
)
_COMPETENCY_CLAIM = re.compile(r"\b(?:my|our) (?:core |main )?(?:expertise|skills?|competenc(?:e|ies))\b", re.I)
_LIMITATIONS = (
    "Heuristics flag limited wording patterns for review. They do not verify semantic support or miss-free coverage.",
)


class ProfessionalIntent(StrEnum):
    TECHNICAL = "technical"
    HYPOTHETICAL = "hypothetical"
    PAST = "past_experience"
    BACKGROUND = "professional_background"


def professional_intent(plan: QuestionPlan) -> ProfessionalIntent:
    question = plan.question
    if _PAST.search(question):
        return ProfessionalIntent.PAST
    if _HYPOTHETICAL.search(question):
        return ProfessionalIntent.HYPOTHETICAL
    if _BACKGROUND.search(question):
        return ProfessionalIntent.BACKGROUND
    if plan.asks_about_experience:
        return ProfessionalIntent.PAST
    return ProfessionalIntent.TECHNICAL


def admissible_records(records: tuple[ProfessionalRecord, ...], intent: ProfessionalIntent) -> tuple[ProfessionalRecord, ...]:
    if intent is ProfessionalIntent.PAST:
        return tuple(record for record in records if not record.fictional and record.kind in {"experience", "personal_project"})
    if intent is ProfessionalIntent.BACKGROUND:
        return tuple(record for record in records if not record.fictional)
    return ()


@dataclass(frozen=True, slots=True)
class ProfessionalGrounding:
    intent: ProfessionalIntent
    retrieved: tuple[ProfessionalRecord, ...]
    included: tuple[ProfessionalRecord, ...]
    vacancy_used_for_ranking: bool
    quantitative_gap: bool
    outcome_gap: bool
    style: AnswerStyle
    excerpt_eligible: bool

    @property
    def mode(self) -> str:
        if self.intent is ProfessionalIntent.PAST:
            if not self.included:
                return "insufficient_hypothetical"
            return "confirmed_example_partial" if self.quantitative_gap or self.outcome_gap else "confirmed_example"
        if self.intent is ProfessionalIntent.BACKGROUND:
            return "documented_background" if self.included else "insufficient_background"
        return self.intent.value

    def disclosure(self, style: AnswerStyle) -> str:
        if self.mode == "insufficient_hypothetical":
            body = "I don't have confirmed details for that example. Here's how I'd approach it."
        elif self.mode == "insufficient_background":
            body = "I don't have confirmed information about that part of my background."
        elif self.quantitative_gap:
            body = "I don't have a confirmed figure for that result."
        elif self.outcome_gap:
            body = "I don't have a confirmed outcome for that example."
        else:
            return ""
        return f"- **Evidence gap** — {body}\n" if style is AnswerStyle.TALKING_POINTS else body + "\n\n"

    def structured_answer(self) -> str | None:
        if not self.excerpt_eligible:
            return None
        record = self.included[0]
        if self.style is AnswerStyle.TALKING_POINTS:
            label = "Personal project" if record.kind == "personal_project" else "Confirmed action"
            entries = [f"- **{label}** — {record.details}"]
            entries.extend(f"- **Recorded result** — {result}" for result in record.results)
            return "\n".join(entries)
        scope = ("This was a personal project.",) if record.kind == "personal_project" else ()
        return "\n\n".join((*scope, record.details, *record.results))

    def diagnostics(self) -> dict:
        return {
            "intent": self.intent.value, "decision": self.mode,
            "context_available": bool(self.included), "quantitative_result_missing": self.quantitative_gap,
            "outcome_missing": self.outcome_gap,
            "delivery": "confirmed_excerpt" if self.excerpt_eligible else "model",
            "vacancy_usage": "ranking_only" if self.vacancy_used_for_ranking else "absent",
            "retrieved": [record.reference() for record in self.retrieved],
            "included": [record.reference() for record in self.included],
            "alerts": [], "limitations": _LIMITATIONS,
        }

    def alerts(self, answer: str) -> list[str]:
        if self.intent is ProfessionalIntent.TECHNICAL and not _PAST_CLAIM.search(answer):
            return []
        warnings = []
        if self.mode in {"insufficient_hypothetical", "insufficient_background"} and _EXPERIENCE_DENIAL.search(answer):
            warnings.append("first_person_experience_denial_without_evidence")
        if self.mode in {"insufficient_hypothetical", "insufficient_background"} and _COMPETENCY_CLAIM.search(answer):
            warnings.append("first_person_competency_claim_without_included_record")
        if not any(r.kind in {"experience", "personal_project"} for r in self.included) and _PAST_CLAIM.search(answer):
            warnings.append("first_person_past_action_without_included_experience")
        allowed = {match[0].lower().replace(" ", "") for record in self.included
                   for match in _MEASUREMENT.finditer(" ".join((record.details, *record.results)))}
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", answer):
            factual_past = _PAST_CLAIM.search(sentence)
            if (factual_past or (self.intent is ProfessionalIntent.PAST and self.included and _PERSONAL.search(sentence))
                    ) and any(match[0].lower().replace(" ", "") not in allowed for match in _MEASUREMENT.finditer(sentence)):
                warnings.append("measurement_not_matched_to_included_records")
                break
        return warnings


def prepare_grounding(
    plan: QuestionPlan, retrieved: Sequence[ProfessionalRecord], included: Sequence[ProfessionalRecord],
    vacancy_used_for_ranking: bool, style: AnswerStyle,
) -> ProfessionalGrounding:
    intent = professional_intent(plan)
    results = tuple(result for record in included for result in record.results)
    past_example = intent is ProfessionalIntent.PAST and bool(included)
    quantitative_gap = (past_example and bool(_QUANTITATIVE.search(plan.question))
                        and not any(_MEASUREMENT.search(result) for result in results))
    outcome_gap = past_example and bool(_OUTCOME.search(plan.question)) and not results
    # A separate substantive question still needs generation even when a
    # requested outcome is missing. Restrict excerpt delivery to the story/gap.
    gap_only = (quantitative_gap or outcome_gap) and all(
        _OUTCOME.search(ask.query) or _QUANTITATIVE.search(ask.query) for ask in plan.intents[1:]
    )
    verified_example = (past_example and bool(results) and len(plan.intents) == 1
                        and bool(_VERIFIED_EXAMPLE.search(plan.question))
                        and not _BUILD_ON_EXAMPLE.search(plan.question))
    excerpt_eligible = gap_only or verified_example
    return ProfessionalGrounding(
        intent, tuple(retrieved), tuple(included), vacancy_used_for_ranking, quantitative_gap, outcome_gap,
        style, excerpt_eligible,
    )


def profile_query(
    candidate: CandidateProfile | None, plan: QuestionPlan, profile: str, vacancy: str, follow_up: str | None = None,
) -> tuple[tuple[ProfessionalRecord, ...] | None, str | None]:
    """Retrieve within the professional lane; the job text never becomes a record."""
    if candidate is None:
        return None, None
    if professional_intent(plan) in {ProfessionalIntent.TECHNICAL, ProfessionalIntent.HYPOTHETICAL}:
        return (), None
    hits = retrieve_professional(candidate, plan.question, profile, vacancy)
    if not hits and follow_up is not None:
        return retrieve_professional(candidate, follow_up, profile, vacancy), follow_up
    return hits, plan.question
