"""Select evidence for a live question after retrieval and before prompt packing."""

from __future__ import annotations

from collections.abc import Iterable

from ..adaptive_question import Intent, QuestionPlan
from .retrieval import SearchHit, tokenize

_SCAFFOLD = frozenset("""
a about after an and are as at be before by can could describe did do does during explain for from
give had has have how i in is it its me of on or our please should that the their them these they
this those to use used using was we were what when where which who why will with would you your
approach basic challenge challenges compare definition difference example explain impact important notice role
saw said tell think viewed mentioned migrated did faced improve way works make résumé resume cv
app application applications
""".split())
_BROAD = frozenset({"flutter", "dart", "mobile", "native", "design", "test", "strategy", "performance"})
_PLATFORMS = frozenset({"android", "ios"})


def _terms(text: str) -> set[str]:
    # Match common plural variants without introducing a stemmer or fuzzy identifiers.
    return {word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word
            for word in tokenize(text)}


def technical_queries(plan: QuestionPlan, follow_up: str | None) -> tuple[str, ...]:
    # The full turn preserves its topic. Individual asks recover facets for compound questions.
    facets = (intent.query for intent in plan.intents if set(tokenize(intent.query)) - _SCAFFOLD)
    queries = {plan.question.strip(): plan.question}
    for query in (follow_up, *facets):
        if query:
            queries.setdefault(query.strip(), query)
    return tuple(queries.values())[:5]


def _matches(hit: SearchHit, intent: Intent, context: str) -> bool:
    chunk = hit.chunk
    title = _terms(chunk.title)
    heading = title | _terms(chunk.section)
    body = _terms(chunk.content)
    if intent.concept:
        concept = _terms(intent.concept)
        definition = _terms("fundamentals introduction overview definition basics")
        return bool(concept and concept <= title and concept <= body and definition & heading)
    anchors = (_terms(intent.query) - _SCAFFOLD) or (_terms(context) - _SCAFFOLD)
    if not anchors:
        return False
    shared = anchors & (heading | body)
    # A title/section link and a second lexical cue avoid admitting a chunk just for a platform name.
    specific = anchors - _BROAD or anchors
    return bool(heading & anchors and body & specific and (len(anchors) == 1 or len(shared) > 1))


def select_evidence(
    candidates: Iterable[SearchHit], plan: QuestionPlan, *, top_k: int, follow_up: str | None = None,
) -> tuple[SearchHit, ...]:
    ranked = tuple(candidates)
    context = follow_up or plan.question
    distinct: dict[tuple[str, str], SearchHit] = {}
    if plan.related and plan.intents and plan.intents[0].concept and all(
        intent.kind in {"definition", "motivation"} for intent in plan.intents
    ):
        # A definition with a related “why” is often best supported by one introductory section.
        return tuple(hit for hit in ranked if _matches(hit, plan.intents[0], context))[:1]
    matches = [
        [hit for hit in ranked if _matches(hit, intent, context)]
        for intent in plan.intents
    ]
    if plan.personal:
        # Résumé premises often mention platform names without requesting a platform tutorial.
        platforms = _terms(plan.question) & _PLATFORMS
        matches = [
            [hit for hit in group if (_terms(intent.query) - _SCAFFOLD - _BROAD)
             & _terms(f"{hit.chunk.title} {hit.chunk.section}")]
            for intent, group in zip(plan.intents, matches)
        ]
        if platforms:
            matches = [
                [hit for hit in group if not (_terms(hit.chunk.title) & (_PLATFORMS - platforms))]
                for group in matches
            ]
    # Round-robin to preserve coverage of different asks under a small token budget.
    for index in range(max(map(len, matches), default=0)):
        for group in matches:
            if index < len(group):
                hit = group[index]
                distinct.setdefault((hit.chunk.path, hit.chunk.section), hit)
    return tuple(distinct.values())[:top_k]
