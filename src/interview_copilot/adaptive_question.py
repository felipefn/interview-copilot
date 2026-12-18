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
# Plurals and "worked on" tolerate ASR slips such as "your experiences, a mobile developer".
_RESUME = re.compile(
    r"\b(?:r[eé]sum[eé]|cv|your (?:experiences?|projects?|roles?|teams?|background|career|responsibilit(?:y|ies)|contributions?)"
    r"|your (?:[\w-]+ ){1,2}projects?|you mentioned|you (?:migrated|built|led)|projects? (?:that )?you(?: have| had|['’]ve)? (?:worked|built|led|shipped)"
    r"|you(?: have| had|['’]ve)? worked (?:on|at|with))\b", re.I,
)
# For retrieval, distinguish the verb from an English reference to a CV.
_RESUME_VERB = re.compile(r"\bresume\s+(?=(?:the|a|an|it|from)\b)", re.I)
_BEHAVIORAL = re.compile(r"\b(?:a time when|have you ever|how did you handle|describe a situation)\b", re.I)
_EXPERIENCE_ASK = re.compile(
    r"^\s*(?:tell (?:me|us) about a time|have you (?:worked|used|built|led|integrated|handled))\b", re.I,
)
_DEFINITION = re.compile(r"^(?:what (?:is|are)|what['’]s|define|what do you mean by)\s+(?:an?\s+|the\s+)?(.+?)[?.!]*$", re.I)
_DEPENDENT = re.compile(r"\b(?:it|they|that|this|those|these|the same)\b", re.I)
_QUESTION_LEAD_IN = re.compile(r"^(?:in|on|with|for)\s+[^,?.!]+,\s+", re.I)
_SIMPLE_OPENING = re.compile(
    r"^(?:what (?:is|are)|what['’]s|define)\b|^what does .+ (?:do|change|mean)[?.!]*$", re.I,
)
_REPORTED_WORK = re.compile(
    r"^\s*(?:i (?:saw|read|heard|noticed)(?: (?:on|in) your (?:r[eé]sum[eé]|cv))? (?:that )?you"
    r"|you (?:mentioned|said)(?: that)? you)\s+(?P<activity>[^.!?\n]+?)[.\n]+\s*(?P<ask>\S.*)$",
    re.I | re.S,
)
_PAST_EXAMPLE = re.compile(
    r"^\s*(?:tell (?:me|us) about|describe) a (?:time|situation|case)(?: when)? you "
    r"(?P<activity>[^.!?\n]+)[.!?]?\s*(?P<ask>.*)$", re.I | re.S,
)
_BASE_FORM = {"implemented": "implement", "approached": "approach", "tested": "test", "handled": "handle", "did": "do"}
_ORDERING = re.compile(
    r"\b(?:sequential|restartable|concurrent|concurrency|event\s?transformers?|parallel|handlers?)\b", re.I,
)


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
    # The earlier professional question this follow-up depends on ("Which of those projects…?").
    professional_context: str | None = None

    @property
    def asks_about_experience(self) -> bool:
        return self.personal or bool(
            _BEHAVIORAL.search(self.question) or _REPORTED_WORK.match(self.question) or _EXPERIENCE_ASK.match(self.question)
        )

    def spoken_question(self, *, has_professional_evidence: bool) -> str:
        """Frame an interviewer's reported project as a scenario when it cannot support a personal claim."""
        match = _REPORTED_WORK.match(self.question) or _PAST_EXAMPLE.match(self.question)
        if has_professional_evidence or match is None:
            return self.question
        ask = match["ask"] or "How would you approach it?"
        ask = re.sub(r"\bwhat drove that work\b", "what would motivate the work", ask, flags=re.I)
        ask = re.sub(r"\b(how|what) did you\b", r"\1 would you", ask, flags=re.I)
        ask = re.sub(r"\bwhat was (?:the hardest part|hardest)\b", "what would be hardest", ask, flags=re.I)
        ask = re.sub(r"\bwhat changed afterward\b", "what would you check afterward", ask, flags=re.I)
        ask = re.sub(r"\bwhy you (?:did that|did it|chose (?:to do )?it)\b", "why you'd do it", ask, flags=re.I)
        ask = re.sub(
            r"\bhow you (implemented|approached|tested|handled|did)\b",
            lambda m: "how you'd " + _BASE_FORM[m[1].lower()], ask, flags=re.I,
        )
        ask = re.sub(r"\bwhat (challenges|risks|difficulties) you faced\b",
                     lambda m: f"what {m[1]} you'd expect", ask, flags=re.I)
        return f"Hypothetical project brief: {match['activity']}. {ask}"

    def instructions(self, style: AnswerStyle, *, has_professional_evidence: bool = False) -> str:
        if style is AnswerStyle.NATURAL:
            return self._spoken_instructions(has_professional_evidence)
        kinds = ", ".join(dict.fromkeys(intent.kind for intent in self.intents))
        structure = (
            "Answer the related asks in one coherent response."
            if self.related else "Answer each independent question in its own short block."
        )
        hypothetical = (
            "Use hypothetical first person for this turn. Open directly with what would motivate the choice or what you would do. "
            "Leave the premise unconfirmed and omit any commentary about the résumé or the available records."
            if self.personal and not has_professional_evidence else ""
        )
        delivery = _STYLE[style] + " "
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
Delivery format: {delivery}
"""

    def _spoken_instructions(self, has_professional_evidence: bool) -> str:
        instructions = [
            "Give the shortest accurate spoken answer that covers the question. Use professional C1 English, "
            "direct verbs, short sentences, and natural contractions. Start with the answer and stop when it's complete.",
            "Cover every explicit ask. Keep related ideas together, using a short paragraph when the idea changes. "
            "Give independent questions their own short block. If asked to choose between options, say when each fits.",
            "Give only the technical details needed to answer the question. Avoid speculative internals, promises, "
            "stock transitions, and recaps. Keep the assistant and its inputs out of the answer.",
            "Use first-person past tense only for the specific confirmed activity being discussed.",
        ]
        if self.asks_about_experience and not has_professional_evidence:
            instructions.append(
                'Start with a proposed action or reason, using phrasing such as "I’d start by…". '
                "Answer the scenario in the conditional throughout. Use present conditional verbs for the proposed "
                "steps. Leave the candidate's personal history out."
            )
        elif not has_professional_evidence:
            instructions.append(
                "State how things work in the present tense. Use “I’d” with a base-form verb for a proposed action. "
                "Leave past personal actions out."
            )
        if _ORDERING.search(self.question):
            instructions.append(
                "Check that claims about start order, overlap, and completion agree. If B can't start until A finishes, "
                "B can't finish before A. Distinguish the scope of one handler from separate handlers and from work "
                "started outside an awaited operation. Async overlap alone creates neither threads nor isolates, "
                "and a superseded handler does not by itself abort external I/O."
            )
        if re.search(r"\bconflicts?\b", self.question, re.I):
            instructions.append(
                "When asked how you'd handle conflicting changes, state how you'd detect the conflict "
                "and how you'd decide which changes to keep."
            )
            if re.search(r"\b(?:offline|sync|synchronization)\b", self.question, re.I):
                instructions.append(
                    "Give a separate answer for conflicting edits. Replay and acknowledgements alone don't resolve them. "
                    "For example, compare the mutation's expected version with the server's current version, "
                    "then explain when you'd merge compatible fields or surface a conflict."
                )
        first = _QUESTION_LEAD_IN.sub("", self.intents[0].query) if self.intents else ""
        if _SIMPLE_OPENING.match(first) and not re.search(r"\bdifference between\b", first, re.I) and (
            self.intents[0].kind in {"definition", "explanation"}
            and all(intent.kind == "motivation" for intent in self.intents[1:])
        ):
            instructions.append(
                "This is a basic question. Give a direct definition or description and its immediate purpose "
                "in one short paragraph. Skip examples, trade-offs, and implementation details unless asked."
            )
        return "\n".join(instructions)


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


def understand_question(
    text: str, *, for_technical_retrieval: bool = False, professional_context: str | None = None,
) -> QuestionPlan:
    question = strip_question_enumeration(text)
    personal_text = _RESUME_VERB.sub("", question) if for_technical_retrieval else question
    personal = professional_context is not None or bool(_RESUME.search(personal_text))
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
    return QuestionPlan(question, intents, personal, related=not independent or personal,
                        professional_context=professional_context)
