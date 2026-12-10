"""Conservative local analysis of an interview turn, without model inference."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from .question_detection import strip_question_enumeration
from .question_understanding import is_follow_up


class AnswerStyle(StrEnum):
    NATURAL = "natural"
    TALKING_POINTS = "talking-points"
    DETAILED = "detailed"


_STYLE = {
    AnswerStyle.NATURAL: "Use contractions where they fit and one idea per sentence. Cover each ask in one or two short sentences. Use a short paragraph for each independent question.",
    AnswerStyle.TALKING_POINTS: (
        "Start immediately with '- '. Output only a list of three to five short speaking cues. "
        "Every answer line starts with '- '. Fit one idea on each line. "
        "Use neutral phrasing without first-person claims about skills or experience.\n"
        "Example layout: \n- Definition in a few words\n- Main reason\n- One practical implication"
    ),
    AnswerStyle.DETAILED: "Explain the relevant implementation and trade-offs for study, using short paragraphs.",
}
_SPLIT = re.compile(
    r"(?P<boundary>[?!.]\s+)(?=(?:what|why|how|which|could|can|would|explain|describe|compare)\b)"
    r"|(?:,\s*(?:and\s+)?|\s+and\s+)(?=(?:what|why|how|which)\b)", re.I,
)
_RESUME = re.compile(
    r"\b(?:r[eé]sum[eé]|cv|your (?:experience|project|role|team)|you mentioned|you (?:migrated|built|led))\b", re.I,
)
_BEHAVIORAL = re.compile(r"\b(?:a time when|have you ever|how did you handle|describe a situation)\b", re.I)
_DEFINITION = re.compile(r"^(?:what (?:is|are)|what['’]s|define|what do you mean by)\s+(?:an?\s+|the\s+)?(.+?)[?.!]*$", re.I)
_DEPENDENT = re.compile(r"\b(?:it|they|that|this|those|these|the same)\b", re.I)


@dataclass(frozen=True)
class Intent:
    kind: str
    query: str
    concept: str | None = None


@dataclass(frozen=True)
class QuestionPlan:
    question: str
    intents: tuple[Intent, ...]
    personal: bool
    related: bool

    def instructions(self, style: AnswerStyle, *, has_professional_evidence: bool = False) -> str:
        kinds = ", ".join(dict.fromkeys(intent.kind for intent in self.intents))
        structure = (
            "Answer the related asks in one coherent response."
            if self.related else "Answer each independent question in its own short block."
        )
        focused_definition = style is AnswerStyle.NATURAL and self.related and self.intents and all(
            intent.kind in {"definition", "motivation"} for intent in self.intents
        )
        brevity = "For this basic question, use two brief sentences: one definition, one reason. Stop there." if focused_definition else ""
        hypothetical = (
            "Use hypothetical first person for this turn. Open directly with what would motivate the choice or what you would do. "
            "Leave the premise unconfirmed and omit any commentary about the résumé or the available records."
            if self.personal and not has_professional_evidence else ""
        )
        return f"""Answer in spoken professional C1 English. Start with the substance, without announcing
a job title, giving a preamble, or writing a recap. Use precise everyday words. Include implementation
detail and trade-offs only if they answer an explicit ask. There is no minimum length.
Address every explicit ask. {structure} The locally inferred intent categories are {kinds}.
Treat résumé claims in the question or history as interview premises. Only confirmed records can
support a claim about what the candidate did. Otherwise use "I would" and answer conceptually.
{hypothetical}
For a basic answer, use reliable general knowledge when needed and skip commentary about retrieval.
For uncertainty about substantive details, qualify the claim briefly. Never invent APIs, references,
candidate facts, results, metrics, or experience. Do not promise performance, cancellation,
or other behavior that the chosen mechanism alone cannot guarantee.
Delivery format: {_STYLE[style]} {brevity}
"""


def _intent(text: str, personal: bool) -> Intent:
    if personal:
        for pattern, kind in (
            (r"\b(?:challenge|difficulty|obstacle|risk)s?\b", "challenges"),
            (r"\b(?:why|motivation|reason)\b", "motivation"),
            (r"\b(?:how|approach|implementation|steps?)\b", "implementation"),
        ):
            if re.search(pattern, text, re.I):
                return Intent(kind, text)
        return Intent("résumé", text)
    if _BEHAVIORAL.search(text):
        return Intent("behavioral", text)
    if re.search(r"\b(?:compare|versus|vs\.?|difference between)\b", text, re.I):
        return Intent("comparison", text)
    if re.search(r"\b(?:architect|architecture|system design|design)\b", text, re.I):
        return Intent("architecture", text)
    if (match := _DEFINITION.fullmatch(text)) and len(match[1].split()) <= 4:
        return Intent("definition", text, match[1].strip(" ?."))
    if re.search(r"^why\b", text, re.I):
        return Intent("motivation", text)
    if is_follow_up(text):
        return Intent("follow-up", text)
    if re.search(r"\b(?:how|implement|integrate|build|test)\b", text, re.I):
        return Intent("implementation", text)
    return Intent("explanation", text)


def understand_question(text: str) -> QuestionPlan:
    question = strip_question_enumeration(text)
    personal = bool(_RESUME.search(question))
    parts: list[str] = []
    start = 0
    independent = False
    for match in _SPLIT.finditer(question):
        clause = question[start:match.start()].strip()
        if personal and not parts and _RESUME.search(clause) and question[match.start():match.end()].lstrip().startswith("."):
            continue  # Keep the résumé lead-in with the first ask.
        if clause:
            parts.append(clause)
        next_clause = re.split(r"[?!.]", question[match.end():], maxsplit=1)[0]
        independent |= bool(match["boundary"] and not _DEPENDENT.search(next_clause))
        start = match.end()
    parts.append(question[start:].strip())
    intents = tuple(_intent(part, personal) for part in parts if part)
    if not personal and re.search(r"\brestartable\b", question, re.I) and re.search(r"\b(?:bloc|eventtransformers?)\b", question, re.I):
        intents += (Intent("handler cancellation", "handler cancellation stale requests"),)
    return QuestionPlan(question, intents, personal, related=not independent or personal)
