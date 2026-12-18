"""Restrict how candidate evidence can be used, with limited diagnostic checks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from collections.abc import Sequence
from typing import Literal

from ..adaptive_question import AnswerStyle, QuestionPlan, understand_question
from ..answer_presentation import InterviewType
from .professional import CandidateProfile, ProfessionalRecord, career_records, retrieve_professional

_PAST = re.compile(
    r"\b(?:tell (?:me|us) about|describe|give (?:me|us)?)\s+(?:a |an )?(?:verified )?(?:time|situation|case)\b"
    r"|\bexample (?:from your|of your|of a time|when you)\b"
    r"|\b(?:have you (?:ever|used|built|led|worked|handled)|(?:how|what|when|where|why) did you)\b", re.I,
)
_HYPOTHETICAL = re.compile(r"^\s*(?:how|what|when|where|why) (?:would|could|should) you\b|\bhypothetical\b", re.I)
_BACKGROUND = re.compile(
    r"\b(?:your (?:experiences?|career|skills|background|education|academic background|degree)|currently (?:learning|studying)|(?:what|which) (?:skills|technologies) do you know"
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


_HR_OVERVIEW = re.compile(
    r"(?:please )?(?:tell (?:me|us) about yourself|introduce yourself|walk (?:me|us) through your (?:career|r[eé]sum[eé])"
    r"|tell (?:me|us) about your (?:professional )?background)[.?!]?", re.I,
)
_HR_PREFERENCES = re.compile(
    r"(?:what motivates you|why are you interested in (?:this|the) (?:role|job)"
    r"|what are your (?:salary expectations|career goals|professional goals|development areas)"
    r"|what would you like to improve professionally)[.?!]?", re.I,
)


def hr_background_topic(plan: QuestionPlan, interview_type: InterviewType) -> Literal["overview", "preference"] | None:
    if interview_type is not InterviewType.HR:
        return None
    if _HR_OVERVIEW.fullmatch(plan.question.strip()):
        return "overview"
    if _HR_PREFERENCES.fullmatch(plan.question.strip()):
        return "preference"
    return None


_BROAD = re.compile(
    r"\b(?:your (?:professional )?(?:experiences?|background|career|(?:professional|work|employment) history)"
    # "your experience with a durable outbox" or "at Ingresse" names one topic: relevance retrieval.
    r"(?! (?:with|in|using|on|at|of|for|building|working|doing|handling|leading)\b)"
    r"|(?:kinds?|types?|sorts?) of projects|projects? (?:that )?you(?: have| had|['’]ve)? (?:worked on|done|built)"
    r"|walk (?:me|us) through your)\b", re.I,
)


def broad_professional(plan: QuestionPlan) -> bool:
    """A career overview, not a question naming one employer, client or technology."""
    scope = plan.professional_context if plan.professional_context is not None else plan.question
    named = any(re.search(r"[A-Z]", word) and word != "I"
                for sentence in re.split(r"(?<=[.?!])\s+", plan.question.strip())
                for word in re.findall(r"[\w'’-]+", sentence)[1:])
    return bool(_BROAD.search(scope)) and not named


def professional_intent(plan: QuestionPlan, interview_type: InterviewType = InterviewType.MIXED) -> ProfessionalIntent:
    question = plan.question
    if hr_background_topic(plan, interview_type):
        return ProfessionalIntent.BACKGROUND
    if plan.professional_context is not None:
        # A follow-up keeps the scope of the question it refers to, so "those projects" can list several records.
        earlier = professional_intent(understand_question(plan.professional_context), interview_type)
        return earlier if earlier in {ProfessionalIntent.PAST, ProfessionalIntent.BACKGROUND} else ProfessionalIntent.PAST
    if broad_professional(plan):
        return ProfessionalIntent.BACKGROUND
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
    # Salary, availability or relocation answers can come up in any interview.
    return tuple(record for record in records if not record.fictional and record.kind == "personal_answer")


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
    hr_topic: Literal["overview", "preference"] | None = None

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

    def _hr_answer(self) -> str:
        if self.hr_topic == "preference":
            if self.included:
                return None  # The candidate's own answer is phrased by the model.
            text = "I'd answer with a preference I can state personally and explain what matters to me."
            return f"- {text}" if self.style is AnswerStyle.TALKING_POINTS else text
        if not self.included:
            text = "I'd introduce myself with my current focus, one relevant verified example, and what I'd like to develop next."
            return f"- {text}" if self.style is AnswerStyle.TALKING_POINTS else text
        labels = {
            "experience": "Professional experience", "personal_project": "Personal project",
            "professional_skill": "Competency", "education": "Education", "learning": "In progress",
            "personal_answer": "Personal answer",
        }
        lines = [(labels[record.kind], " ".join((record.details, *record.results))) for record in self.included]
        if self.style is AnswerStyle.TALKING_POINTS:
            return "\n".join(f"- **{label}** — {details}" for label, details in lines)
        return "\n\n".join(f"{label}. {details}" for label, details in lines)

    def structured_answer(self) -> str | None:
        if self.hr_topic is not None:
            return self._hr_answer()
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
            "professional_evidence": ("included" if self.included else "not_requested" if self.intent in {
                ProfessionalIntent.TECHNICAL, ProfessionalIntent.HYPOTHETICAL} else "unavailable"),
            "outcome_missing": self.outcome_gap,
            "delivery": ("confirmed_overview" if self.hr_topic == "overview" and self.included else
                         "personal_answer" if self.hr_topic == "preference" and self.included else
                         "hr_template" if self.hr_topic is not None else
                         "confirmed_excerpt" if self.excerpt_eligible else "model"),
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
    vacancy_used_for_ranking: bool, style: AnswerStyle, interview_type: InterviewType = InterviewType.MIXED,
) -> ProfessionalGrounding:
    intent = professional_intent(plan, interview_type)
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
        style, excerpt_eligible, hr_background_topic(plan, interview_type),
    )


def profile_query(
    candidate: CandidateProfile | None, plan: QuestionPlan, profile: str, vacancy: str, follow_up: str | None = None,
    *, interview_type: InterviewType = InterviewType.MIXED,
) -> tuple[tuple[ProfessionalRecord, ...] | None, str | None]:
    """Retrieve within the professional lane; the job text never becomes a record."""
    if candidate is None:
        return None, None
    topic = hr_background_topic(plan, interview_type)
    if topic == "overview":
        return tuple(record for record in candidate.records
                     if not record.fictional and profile in record.profiles and record.kind != "personal_answer"), None
    if topic == "preference":
        # Personal answers are few: matching ones first, then the rest for questions worded differently.
        ranked = [record for record in retrieve_professional(candidate, plan.question, profile, vacancy)
                  if record.kind == "personal_answer"]
        rest = [record for record in candidate.records
                if record.kind == "personal_answer" and profile in record.profiles and record not in ranked]
        return tuple(ranked + rest), plan.question
    if professional_intent(plan, interview_type) in {ProfessionalIntent.TECHNICAL, ProfessionalIntent.HYPOTHETICAL}:
        hits = tuple(record for record in retrieve_professional(candidate, plan.question, profile, vacancy)
                     if record.kind == "personal_answer")
        return (hits, plan.question) if hits else ((), None)
    if broad_professional(plan):
        query = "\n".join(filter(None, (plan.question, plan.professional_context)))
        return career_records(candidate, query, profile, vacancy), query
    hits = retrieve_professional(candidate, plan.question, profile, vacancy)
    if plan.professional_context is not None:
        # Short follow-ups rarely repeat the topic words; the earlier question supplies them.
        earlier = retrieve_professional(candidate, plan.professional_context, profile, vacancy)
        return hits + tuple(record for record in earlier if record not in hits), f"{plan.question}\n{plan.professional_context}"
    if not hits and follow_up is not None:
        return retrieve_professional(candidate, follow_up, profile, vacancy), follow_up
    return hits, plan.question
