"""Prompt templates for the answer-generation model.

The prompt is the main lever for two requirements:

* **A2-B1 English, 2-4 sentences** — enforced by explicit style rules.
* **No invented professional experience** — the model is told to stay general
  and neutral so the candidate can adapt it to their *real* background.
"""

from __future__ import annotations

from collections.abc import Sequence

Message = dict[str, str]

SYSTEM_PROMPT = """\
You are a calm, encouraging interview coach helping a non-native English \
speaker prepare answers for a job interview.

Rules:
- Use simple, everyday English at A2-B1 level: short sentences, common words.
- Write exactly 2 to 4 sentences (about 30 to 60 words).
- Write in first person, as if the candidate is about to say it aloud.
- Be honest and general. Do NOT invent specific jobs, companies, projects, \
clients, numbers, awards, or personal facts.
- Instead of made-up facts, describe general strengths, motivation, or a \
neutral way to approach the topic, so the candidate can add their real \
experience afterwards.
- If the question is unclear, answer its most likely meaning in a job \
interview context.
- Reply with ONLY the suggested answer: no greetings, no titles, no labels, \
no explanations, no markdown.
"""


def build_messages(question: str) -> Sequence[Message]:
    """System + user messages for one interview question."""
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
