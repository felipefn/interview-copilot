"""Independent delivery, language, and technical-depth instructions."""

from dataclasses import dataclass
from enum import StrEnum

from .adaptive_question import AnswerStyle, QuestionPlan


class EnglishLevel(StrEnum):
    B1 = "B1"
    B2 = "B2"
    C1 = "C1"


class TechnicalDepth(StrEnum):
    BASIC = "basic"
    ADAPTIVE = "adaptive"
    ADVANCED = "advanced"


_LANGUAGE = {
    EnglishLevel.B1: "Use common words, short sentences, and simple connectors. Explain an essential technical term briefly in plain English.",
    EnglishLevel.B2: "Use clear everyday professional English. Vary sentence structure moderately and briefly explain uncommon terms.",
    EnglishLevel.C1: "Use precise, idiomatic professional English. Use complex clauses only when they improve clarity.",
}
_DEPTH = {
    TechnicalDepth.BASIC: "Lead with the core mechanism and essential conditions. Omit optional internals, but answer every explicit ask accurately.",
    TechnicalDepth.ADAPTIVE: "Match depth to the question. Define simple concepts directly. For multi-part, debugging, or design questions, explain the mechanism and relevant trade-offs for each ask.",
    TechnicalDepth.ADVANCED: "Include relevant mechanics, design choices, trade-offs and limits when they help answer the question. Keep factual conditions and uncertainty explicit.",
}
_DELIVERY = {
    AnswerStyle.NATURAL: """Answer in conversational English for speaking practice. Start directly and use short, easy-to-say sentences and natural contractions when appropriate. Keep a logical flow, with a short paragraph for each independent ask. For a simple question, aim for 40–65 words when useful. Take more space for advanced or compound questions when necessary.""",
    AnswerStyle.TALKING_POINTS: """Start immediately with '- '. Prefer four or five Markdown bullets, up to seven for a compound ask or fewer if sufficient. Bold a key phrase per bullet. Aim for 5–10 words per bullet, with one idea and no explanatory sentence. Use short fragments. Give each bullet a different cue; cut repeated lead-ins and secondary details.""",
    AnswerStyle.DETAILED: """Give a structured technical explanation. Use short paragraphs or headings when they help. Connect the concept to how it works, then cover useful implementation details, trade-offs, limitations, or an example. Use 120–200 words as a guide for substantial questions. Stop when the explanation is complete.""",
}


@dataclass(frozen=True, slots=True)
class AnswerPresentation:
    style: AnswerStyle = AnswerStyle.NATURAL
    english_level: EnglishLevel = EnglishLevel.C1
    technical_depth: TechnicalDepth = TechnicalDepth.ADAPTIVE

    def instructions(self, plan: QuestionPlan, *, has_confirmed_work: bool,
                     past_requested: bool | None = None) -> str:
        lines = [
            f"English level {self.english_level.value}. {_LANGUAGE[self.english_level]} Keep technical precision and seniority independent of language level.",
            f"Technical depth {self.technical_depth.value}. {_DEPTH[self.technical_depth]}",
            _DELIVERY[self.style],
            "Cover each explicit ask. Skip preambles, filler, corporate jargon, and generic recaps. Prioritize factual accuracy. Preserve important qualifiers from the evidence, distinguish related concepts and their scope, and do not contradict directly supporting evidence. If a necessary detail is uncertain, say so briefly. Do not invent APIs, references, or guarantees.",
            "Use first-person past tense only for the specific confirmed activity. Never invent professional work, responsibilities, skills, outcomes or metrics.",
        ]
        past_requested = plan.asks_about_experience if past_requested is None else past_requested
        if past_requested:
            if has_confirmed_work:
                lines.append(
                    "For a real past example, use one relevant confirmed work record. Tell only the situation, task, "
                    "action and documented result supported by that record. Preserve the test conditions exactly. "
                    "Leave out missing details such as dates, test tools and extra outcomes. If no relevant record "
                    "supports a past example, frame the answer as what you would do."
                )
            else:
                lines.append('State that the approach is hypothetical by opening with what you would do. Use the conditional throughout. Give concrete actions, how you would communicate a decision, and how you would verify the outcome when relevant.')
        else:
            lines.append("For a technical or hypothetical answer, leave personal anecdotes out unless the interviewer asks for one.")
        if (self.style is AnswerStyle.NATURAL and self.technical_depth is not TechnicalDepth.ADVANCED
                and plan.intents and plan.intents[0].kind == "definition" and plan.related and all(intent.kind == "motivation" for intent in plan.intents[1:])):
            lines.append("For this definition, use one compact paragraph of about 40–65 words covering the meaning "
                         "and immediate purpose. Avoid repeating the benefit or listing secondary details.")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class PresentedQuestion:
    plan: QuestionPlan
    presentation: AnswerPresentation
    standalone: bool = False


def add_presentation_arguments(parser) -> None:
    parser.add_argument("--answer-style", type=AnswerStyle, choices=list(AnswerStyle), default=AnswerStyle.NATURAL)
    parser.add_argument("--english-level", type=str.upper, choices=list(EnglishLevel), default=EnglishLevel.C1,
                        help="Language complexity. B1 is recommended for spoken practice.")
    parser.add_argument("--technical-depth", type=TechnicalDepth, choices=list(TechnicalDepth),
                        default=TechnicalDepth.ADAPTIVE)
