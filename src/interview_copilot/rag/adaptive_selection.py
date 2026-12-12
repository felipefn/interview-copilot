"""Rank support for the current asks without comparing retriever score scales."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ..adaptive_question import QuestionPlan
from .adaptive import _BROAD, _SCAFFOLD
from .hybrid import HybridHit
from .retrieval import SearchHit, tokenize

# Interview framing and common implementation vocabulary carry little topic signal.
_FRAMING = frozenset("""
across actually already also answer apply based belong belongs between both but cannot change choice compare comparison
context difference differ different each effective effectively entire example first generic get getting good
happen help identify if important improve influence inside instead keep many mean mention need needed note one onto
option per possible prefer provide recommend recommendation same second show specific stay still step tell two used useful
using way whenever while whole working
""".split())
_GENERAL = _BROAD | frozenset("""
api app application code component concept data detail feature general handle implementation logic model
operation question request result scenario service solution system team technical thing work
boundary cross update report multiple support use input output case page test details time
""".split())
_IDENTIFIER = re.compile(
    r"(?<!\w)(?:[A-Za-z][A-Za-z0-9]*(?:[_.:][A-Za-z][A-Za-z0-9]*)+"
    r"|[A-Za-z]*[a-z][A-Z][A-Za-z0-9]*|[A-Z]{2,}[a-z]+[A-Z][A-Za-z0-9]*)\b"
)
_INLINE_CODE = re.compile(r"`([A-Za-z_][\w.:]*)`")
_INTRODUCTORY = frozenset({"fundamentals", "introduction", "overview", "definition", "basics"})
_CODE_BLOCK = re.compile(r"(?:^|\n) {0,3}(?:`{3,}|~{3,})[^\n]*\n(.*?)(?:\n {0,3}(?:`{3,}|~{3,}))", re.S)


@dataclass(frozen=True, slots=True)
class QueryRank:
    strategy: str
    position: int


@dataclass(frozen=True, slots=True)
class Target:
    index: int
    kind: str
    anchors: frozenset[str]
    keywords: frozenset[str]
    identifiers: frozenset[str]
    definition: bool
    inherited_topic: frozenset[str] = frozenset()

    def coverage(self, text: str) -> frozenset[str]:
        terms = _keywords(text)
        return (self.keywords & terms) | (self.identifiers & _literal_identifiers(text))


@dataclass(frozen=True, slots=True)
class Selection:
    hits: tuple[SearchHit, ...]
    reasons: dict[str, str]
    matches: dict[str, tuple[int, ...]]
    targets: tuple[Target, ...]


@dataclass(frozen=True, slots=True)
class Support:
    target: Target
    terms: frozenset[str]
    identifiers: frozenset[str]
    heading: frozenset[str]
    example: bool
    semantic: bool
    introduction: bool
    subject_title: bool

    @property
    def signals(self) -> frozenset[str]:
        return self.terms | self.identifiers


@dataclass(frozen=True, slots=True)
class Candidate:
    hit: SearchHit
    order: int
    supports: tuple[Support, ...]


def _keywords(text: str) -> frozenset[str]:
    def normalize(word: str) -> str:
        if len(word) > 5 and word.endswith(("ches", "shes", "sses", "xes")):
            return word[:-2]
        if len(word) > 4 and word.endswith(("ied", "ies")):
            return word[:-3] + "y"
        if len(word) > 7 and (match := re.search(r"os(?:is|e|tics?)$", word)):
            return word[:match.start()] + "os"
        if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            return word[:-1]
        return word

    return frozenset(normalize(word) for word in tokenize(text)
                     if len(word) > 1 and not word.isdecimal() and word not in _SCAFFOLD | _FRAMING)


def _identifiers(text: str) -> frozenset[str]:
    return frozenset(
        match.casefold() for match in (*_IDENTIFIER.findall(text), *_INLINE_CODE.findall(text))
        if len(match) >= 4 and match.casefold() not in _SCAFFOLD
    )


def _literal_identifiers(text: str) -> frozenset[str]:
    return frozenset(tokenize(text)) | _identifiers(text)


def technical_search_reason(plan: QuestionPlan, follow_up: str | None, *, enabled: bool) -> str:
    if not enabled:
        return "disabled_by_configuration"
    if not _keywords(follow_up or plan.question):
        return "no_technical_target"
    if (follow_up is None and plan.asks_about_experience and plan.intents
            and all(intent.kind in {"résumé", "behavioral"} for intent in plan.intents)):
        return "experience_only"
    return "technical_target"


def _targets(plan: QuestionPlan, follow_up: str | None) -> tuple[Target, ...]:
    targets = []
    first_topic = frozenset()
    first_concept = plan.intents[0].concept if plan.intents else None
    for index, intent in enumerate(plan.intents):
        if intent.kind in {"résumé", "behavioral"}:
            continue
        concept = intent.concept
        if plan.related and intent.kind == "motivation" and first_concept and not _identifiers(intent.query):
            concept = first_concept
        query = concept or intent.query
        anchors = _keywords(query)
        if follow_up and (intent.kind == "follow-up" or not (anchors - _GENERAL)):
            query = follow_up
            anchors |= _keywords(follow_up)
        identifiers = _identifiers(query)
        keywords = (anchors - _GENERAL - identifiers) or (anchors - identifiers if concept else frozenset())
        if not first_topic:
            first_topic = keywords | identifiers
        inherit = first_topic if index and len(keywords) < 2 and not identifiers and not concept else frozenset()
        if keywords or identifiers:
            targets.append(Target(index, intent.kind, anchors, keywords, identifiers, concept is not None, inherit))
    return tuple(targets)


def _semantic_support(hit: SearchHit, ranks: Sequence[QueryRank]) -> bool:
    # Each position is an ordinal in its own list. Agreement from both arms of
    # a hybrid hit is a tie-breaker, and still needs support in the text.
    if isinstance(hit, HybridHit):
        return bool(hit.bm25 is not None and hit.semantic is not None and hit.semantic.rank <= 3)
    return sum(rank.strategy == "semantic" and rank.position <= 2 for rank in ranks) >= 2


def _support(
    target: Target, body: frozenset[str], heading: frozenset[str], literal: frozenset[str],
    example: frozenset[str], semantic: bool, title: frozenset[str], introductory: bool,
    question_terms: frozenset[str], early_rank: bool,
) -> Support | None:
    identifiers = target.identifiers & literal
    terms = target.keywords & body
    heading_hits = target.anchors & heading
    if target.inherited_topic and not target.inherited_topic & (body | heading | literal):
        return None
    if not identifiers:
        if target.definition:
            if not terms or not target.keywords <= body | heading:
                return None
        else:
            has_two_terms = len(terms) >= 2
            corroborated = terms and (terms & heading or semantic or target.inherited_topic & body) and (
                len((target.anchors & (body | heading)) | (target.inherited_topic & body)) >= 2
            )
            cross_intent = early_rank and terms and len(question_terms & body) >= 3
            if not (has_two_terms or corroborated or cross_intent):
                return None
    return Support(target, terms, identifiers, heading_hits, bool(identifiers & example), semantic,
                   target.definition and introductory, target.definition and target.keywords <= title)


def _sparse_compound_support(
    hits: Sequence[SearchHit], targets: tuple[Target, ...],
) -> tuple[SearchHit, tuple[int, ...], str] | None:
    """Rescue at most one passage when adjacent asks share sparse evidence."""
    asks = tuple(target for target in targets if not target.definition and target.keywords)
    if len(asks) < 2:
        return None

    for order, hit in enumerate(hits[:3]):
        chunk = hit.chunk
        for sentence in re.split(r"(?<=[.!?])\s+|\n\s*\n", chunk.content):
            words = _keywords(sentence)
            matched = {target.index: target.keywords & words for target in asks if target.keywords & words}
            if len(matched) >= 2 and len(frozenset().union(*matched.values())) >= 2:
                return hit, tuple(matched), "selected_for_local_cross_intent_support"

        # Heading context can corroborate an adjacent ask, but only on the
        # first result and with a distinct body anchor in the specific section.
        if order == 0:
            body = _keywords(chunk.content)
            section = _keywords(chunk.section.rsplit(" > ", 1)[-1])
            heading = _keywords(chunk.title + " " + chunk.section)
            for target in asks:
                grounded = target.keywords & body & section
                if grounded and any(other.index != target.index and (other.keywords & heading) - grounded
                                    for other in asks):
                    return hit, (target.index,), "selected_for_section_and_heading_support"
    return None


def select_adaptive_evidence(
    candidates: Sequence[SearchHit], plan: QuestionPlan, *, top_k: int, follow_up: str | None = None,
    rankings: Mapping[str, Sequence[QueryRank]] | None = None,
) -> Selection:
    targets = _targets(plan, follow_up)
    reasons: dict[str, str] = {}
    matches: dict[str, tuple[int, ...]] = {}
    available = []
    wants_examples = any(target.identifiers for target in targets)
    question_terms = frozenset().union(*(target.keywords for target in targets)) if len(targets) > 1 else frozenset()
    for order, hit in enumerate(candidates):
        chunk = hit.chunk
        if chunk.id in reasons:
            continue
        body = _keywords(chunk.content)
        title = _keywords(chunk.title)
        heading = title | _keywords(chunk.section)
        literal = _literal_identifiers(chunk.content) if wants_examples else frozenset()
        example = _literal_identifiers(" ".join(_CODE_BLOCK.findall(chunk.content))) if wants_examples else frozenset()
        introductory = bool(_INTRODUCTORY.intersection(tokenize(chunk.title + " " + chunk.section)))
        semantic = _semantic_support(hit, rankings.get(chunk.id, ()) if rankings is not None else ())
        supports = tuple(
            item for target in targets
            if (item := _support(target, body, heading, literal, example, semantic, title, introductory,
                                 question_terms, order < 3)) is not None
        )
        reasons[chunk.id] = "additional_coverage_not_found" if supports else "insufficient_question_support"
        matches[chunk.id] = tuple(item.target.index for item in supports)
        if supports:
            available.append(Candidate(hit, order, supports))

    chosen: list[Candidate] = []
    covered: dict[int, frozenset[str]] = {}
    examples: set[str] = set()
    corroborated: set[int] = set()
    related_definition = bool(targets and plan.related and all(target.definition for target in targets))

    def novelty(candidate: Candidate) -> tuple[int, int, int, int, int]:
        supports = candidate.supports
        new_ids = set().union(*(s.identifiers - covered.get(s.target.index, frozenset()) for s in supports))
        new_terms = set().union(*(s.signals - covered.get(s.target.index, frozenset()) for s in supports))
        new_examples = set().union(*(s.identifiers - examples for s in supports if s.example))
        return (sum(s.target.index not in covered for s in supports), len(new_ids),
                len(new_terms), len(new_examples), max(len(s.heading) for s in supports))

    def corroboration(candidate: Candidate) -> set[int]:
        # Preserve focused complementary passages even when they use the same
        # vocabulary. Require early rank, evidence in the body and a different
        # section with the same subject or a heading matching the ask.
        chunk = candidate.hit.chunk
        if candidate.order >= 3:
            return set()
        return {
            support.target.index for support in candidate.supports
            if len(support.signals) >= 2 and support.target.index not in corroborated
            and any(
                other.hit.chunk.section != chunk.section
                and any(
                    earlier.target.index == support.target.index
                    and (
                        other.hit.chunk.path == chunk.path
                        or bool(support.heading & support.signals)
                    )
                    for earlier in other.supports
                )
                for other in chosen
            )
        }

    while available and len(chosen) < top_k:
        candidate = max(available, key=lambda item: (
            novelty(item)[:2], any(s.subject_title for s in item.supports),
            any(s.introduction for s in item.supports), novelty(item)[2:4],
            bool(corroboration(item)), novelty(item)[4], any(s.semantic for s in item.supports), -item.order,
        ))
        available.remove(candidate)
        chunk = candidate.hit.chunk
        if any(other.hit.chunk.content.strip() == chunk.content.strip() for other in chosen):
            reasons[chunk.id] = "duplicate_text"
            continue
        gain = novelty(candidate)
        reinforces = corroboration(candidate)
        if not any(gain[:4]) and not reinforces:
            break
        chosen.append(candidate)
        reasons[chunk.id] = (
            "selected_for_question_support" if any(gain[:4]) else "selected_for_complementary_passage"
        )
        if not any(gain[:4]):
            corroborated.update(reinforces)
        for support in candidate.supports:
            index = support.target.index
            covered[index] = covered.get(index, frozenset()) | support.signals
            if support.example:
                examples.update(support.identifiers)
        if related_definition:
            break

    for candidate in available:
        chunk = candidate.hit.chunk
        if any(other.hit.chunk.content.strip() == chunk.content.strip() for other in chosen):
            reasons[chunk.id] = "duplicate_text"
        elif related_definition and chosen:
            reasons[chunk.id] = "related_definition_covered"
        elif len(chosen) == top_k and any(novelty(candidate)[:4]):
            reasons[chunk.id] = "selection_limit"
    if not chosen and top_k > 0 and (fallback := _sparse_compound_support(candidates, targets)):
        hit, indices, reason = fallback
        matches[hit.chunk.id] = indices
        reasons[hit.chunk.id] = reason
        return Selection((hit,), reasons, matches, targets)
    return Selection(tuple(item.hit for item in chosen), reasons, matches, targets)
