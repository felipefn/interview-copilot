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


class InterviewType(StrEnum):
    MIXED = "mixed"
    HR = "hr"
    TECHNICAL = "technical"
    HIRING_MANAGER = "hiring-manager"


_INTERVIEW_FOCUS = {
    InterviewType.HR: ("For recruiting and behavioral questions, prioritize a spoken introduction, career trajectory, "
                       "communication, teamwork, and development where relevant. Describe motivations, goals or salary "
                       "expectations only when explicitly supplied by the candidate. Otherwise leave them open or offer "
                       "conditional phrasing. For technical asks, still answer with the requested technical depth."),
    InterviewType.TECHNICAL: ("For technical questions, prioritize correctness, mechanisms, implementation, architecture, "
                              "diagnostics, trade-offs and limits where relevant. Keep professional examples for questions "
                              "that ask about the candidate. Answer behavioral questions directly when asked."),
    InterviewType.HIRING_MANAGER: ("For engineering judgment and collaboration questions, focus on decisions, ownership boundaries, "
                                   "coordination, planning, risks, engineering trade-offs and product outcomes where relevant. "
                                   "Describe hypothetical actions as hypothetical. Attribute leadership or management "
                                   "responsibilities only when supported by a confirmed record. Answer direct technical or "
                                   "career questions on their own terms."),
}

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
    AnswerStyle.NATURAL: """Answer in conversational English the candidate can say aloud while glancing at the screen. Put the main point in the first sentence, then support it. Use short, easy-to-say sentences and natural contractions when appropriate, with a short paragraph for each independent ask. Keep a simple question to 3–4 sentences (about 40–70 words). Use at most 6 sentences (about 120 words) even for compound, debugging, or design questions; choose the most important points instead of covering everything. Write plain spoken text: no Markdown, backticks, bullets, headings, or code.""",
    AnswerStyle.TALKING_POINTS: """Start immediately with '- '. Prefer four or five Markdown bullets, up to seven for a compound ask or fewer if sufficient. Bold a key phrase per bullet. Aim for 5–10 words per bullet, with one idea and no explanatory sentence. Use short fragments. Give each bullet a different cue; cut repeated lead-ins and secondary details.""",
    AnswerStyle.DETAILED: """Give a structured technical explanation. Use short paragraphs or headings when they help. Connect the concept to how it works, then cover useful implementation details, trade-offs, limitations, or an example. Use 120–200 words as a guide for substantial questions. Stop when the explanation is complete.""",
}


@dataclass(frozen=True, slots=True)
class AnswerPresentation:
    style: AnswerStyle = AnswerStyle.NATURAL
    english_level: EnglishLevel = EnglishLevel.C1
    technical_depth: TechnicalDepth = TechnicalDepth.ADAPTIVE
    interview_type: InterviewType = InterviewType.MIXED

    def instructions(self, plan: QuestionPlan, *, has_confirmed_work: bool,
                     past_requested: bool | None = None, has_confirmed_result: bool = False) -> str:
        lines = [
            f"English level {self.english_level.value}. {_LANGUAGE[self.english_level]} Keep technical precision and seniority independent of language level.",
            f"Technical depth {self.technical_depth.value}. {_DEPTH[self.technical_depth]}",
            _DELIVERY[self.style],
            "Cover each explicit ask. Skip preambles, filler, corporate jargon, and generic recaps. Prioritize factual accuracy. Preserve important qualifiers from the evidence, distinguish related concepts and their scope, and do not contradict directly supporting evidence. If a necessary detail is uncertain, say so briefly. Do not invent APIs, references, or guarantees.",
            "Use first-person past tense only for the specific confirmed activity. Never invent professional work, responsibilities, skills, outcomes or metrics.",
        ]
        if focus := _INTERVIEW_FOCUS.get(self.interview_type):
            lines.append(f"Interview focus {self.interview_type.value}. {focus} The knowledge profile describes "
                         "the interview domain, not the candidate's job title, skills or personal history.")
        past_requested = plan.asks_about_experience if past_requested is None else past_requested
        if past_requested:
            if has_confirmed_work and self.interview_type is InterviewType.HR:
                lines.append(
                    "Use one relevant confirmed work record. Use STAR only if the question calls for a specific story "
                    "and the record documents all four parts. Otherwise describe only the facts relevant to the question."
                    if has_confirmed_result else
                    "Use only the relevant confirmed facts. Answer directly without STAR and leave missing outcomes unstated."
                )
            elif has_confirmed_work:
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
    parser.add_argument("--interview-type", type=InterviewType, choices=list(InterviewType), default=InterviewType.MIXED,
                        help="Interview focus, independent of the knowledge profile.")
