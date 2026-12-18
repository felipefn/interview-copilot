"""Conservative, local normalization of technical speech transcripts."""

from __future__ import annotations

import argparse
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from .rag.profiles import InterviewProfile, load_profiles

DEFAULT_VOCABULARY = Path("knowledge/vocabulary")
_AREAS = ("mobile", "ai", "shared")
_WORD = re.compile(r"\w+")
_JOIN = re.compile(r"[\s\-‐‑–—]+")
_COMMA_JOIN = re.compile(r"[ \t]*,[ \t]+")
_LIST_TAIL = re.compile(r"\s*(?:[,;]|(?:and|or)\b)", re.I)
_FOLLOW_UP = re.compile(r"^(?:and|then|what about|how about)\b|\b(?:it|that|this|those|these|them)\b", re.I)
_HISTORY_LINK = re.compile(
    r"^(?:and|then|what about|how about)\b|"
    r"^(?:what|where|why|how|would|could|can|does|do|is|are)\b.*\b(?:it|that|this|those|these|them)\W*$",
    re.I,
)
_VERBATIM = re.compile(r"`+[^`]+`+|https?://\S+|(?<!\w)--[\w-]+")
type Phrase = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Correction:
    original: str
    suggested: str
    start: int
    end: int
    applied: bool
    reason: str


@dataclass(frozen=True, slots=True)
class InterpretedQuestion:
    original: str
    interpreted: str
    corrections: tuple[Correction, ...] = ()


@dataclass(frozen=True, slots=True)
class _Rule:
    canonical: str
    kind: str
    canonical_case: bool
    cues: tuple[tuple[str, Phrase], ...]
    blockers: tuple[tuple[str, Phrase], ...]
    comma_join: bool


def _words(text: str) -> Phrase:
    return tuple(word.group().casefold() for word in _WORD.finditer(text))


def is_follow_up(text: str) -> bool:
    return len(_words(text)) <= 12 and _FOLLOW_UP.search(text.lstrip()) is not None


def _includes(words: Phrase, phrase: Phrase) -> bool:
    return any(words[i:i + len(phrase)] == phrase for i in range(len(words) - len(phrase) + 1))


class TechnicalVocabulary:
    """Match configured phrases and apply only unambiguous, supported corrections."""

    def __init__(self, rules: dict[Phrase, list[_Rule]]) -> None:
        self._by_first: dict[str, list[tuple[Phrase, list[_Rule]]]] = {}
        for phrase, entries in sorted(rules.items(), key=lambda item: (-len(item[0]), item[0])):
            self._by_first.setdefault(phrase[0], []).append((phrase, entries))

    @classmethod
    def load(cls, directory: Path, profile: InterviewProfile) -> TechnicalVocabulary:
        rules: dict[Phrase, list[_Rule]] = {}
        for area in _AREAS:
            if f"technical/{area}" not in profile.knowledge_dirs:
                continue
            path = directory / f"{area}.toml"
            try:
                with path.open("rb") as file:
                    terms = tomllib.load(file).get("terms", [])
                if not isinstance(terms, list):
                    raise ValueError("terms must be an array of tables")
                for term in terms:
                    _read_term(term, rules)
            except (OSError, ValueError) as error:
                raise ValueError(f"{path}: {error}") from error
        return cls(rules)

    def interpret(self, original: str, history: Sequence[str] = ()) -> InterpretedQuestion:
        if not self._by_first:
            return InterpretedQuestion(original, original)
        spans = tuple(_WORD.finditer(original))
        words = tuple(span.group().casefold() for span in spans)
        prior = tuple(_words(text) for text in reversed(history[-2:]))
        verbatim = tuple(match.span() for match in _VERBATIM.finditer(original))
        corrections = []
        pieces = []
        start = i = 0
        while i < len(words):
            matches = self._by_first.get(words[i], ())
            for phrase, rules in matches:
                end = i + len(phrase)
                if words[i:end] != phrase:
                    continue
                left, right = spans[i].start(), spans[end - 1].end()
                gaps = [original[spans[j].end():spans[j + 1].start()] for j in range(i, end - 1)]
                if not all(_JOIN.fullmatch(gap) for gap in gaps):
                    if len(gaps) != 1 or not _COMMA_JOIN.fullmatch(gaps[0]) or _LIST_TAIL.match(original[right:]):
                        continue
                    rules = [rule for rule in rules if rule.comma_join]
                    if not rules:
                        continue
                if any(left < end_literal and start_literal < right for start_literal, end_literal in verbatim):
                    i += 1
                    break
                surface = original[left:right]
                if all(surface != rule.canonical and (
                    rule.canonical_case or surface.casefold() != rule.canonical.casefold()
                ) for rule in rules):
                    surrounding = (words[:i], words[end:])
                    remainder = original[:left] + " " + original[right:]
                    reasons = {
                        rule.canonical: _justify(
                            rule, words, surrounding, prior if _HISTORY_LINK.search(remainder.lstrip()) else (),
                        )
                        for rule in rules
                    }
                    accepted = [(canonical, reason) for canonical, (apply, reason) in reasons.items() if apply]
                    if len(accepted) == 1:
                        canonical, reason = accepted[0]
                        corrections.append(Correction(surface, canonical, left, right, True, reason))
                        pieces.extend((original[start:left], canonical))
                        start = right
                    else:
                        corrections.extend(
                            Correction(surface, canonical, left, right, False,
                                       "multiple supported canonical terms" if apply else reason)
                            for canonical, (apply, reason) in reasons.items()
                        )
                i = end
                break
            else:
                i += 1
        pieces.append(original[start:])
        return InterpretedQuestion(original, "".join(pieces), tuple(corrections))


def _justify(
    rule: _Rule, whole_turn: Phrase, current: tuple[Phrase, ...], recent: tuple[Phrase, ...],
) -> tuple[bool, str]:
    for label, cue in rule.blockers:
        if _includes(whole_turn, cue):
            return False, f"conflicting cue in current turn: {label}"
    if rule.kind == "alias":
        return True, "explicit alias in the selected vocabulary"
    if rule.kind == "identifier":
        return True, "canonical spelling of a distinctive identifier"
    for location, segments in (("current turn", current), ("recent turn", recent)):
        for label, cue in rule.cues:
            if any(_includes(words, cue) for words in segments):
                return True, f"technical cue in {location}: {label}"
    return False, "no independent technical cue"


def _read_term(term: object, rules: dict[Phrase, list[_Rule]]) -> None:
    if not isinstance(term, dict) or not isinstance(canonical := term.get("canonical"), str) or not _words(canonical):
        raise ValueError("each term needs a canonical identifier")
    contextual = term.get("contextual", True)
    canonical_case = term.get("canonical_case", True)
    comma_join = term.get("comma_join", False)
    if any(type(flag) is not bool for flag in (contextual, canonical_case, comma_join)):
        raise ValueError(f"{canonical}: contextual, canonical_case and comma_join must be booleans")

    def phrases(key: str) -> tuple[tuple[str, Phrase], ...]:
        values = term.get(key, [])
        if not isinstance(values, list) or any(not isinstance(value, str) or not _words(value) for value in values):
            raise ValueError(f"{canonical}: {key} must list nonempty phrases")
        return tuple((value, _words(value)) for value in values)

    cues, blockers = phrases("cues"), phrases("blockers")
    variants = [
        *[(phrase, "alias") for _, phrase in phrases("aliases")],
        *[(phrase, "contextual") for _, phrase in phrases("errors")],
        (_words(canonical), "contextual" if contextual else "identifier"),
    ]
    for phrase, kind in dict(variants).items():
        existing = rules.setdefault(phrase, [])
        if any(rule.canonical == canonical for rule in existing):
            raise ValueError(f"repeated rule for {canonical}: {' '.join(phrase)}")
        existing.append(_Rule(canonical, kind, canonical_case, cues, blockers, comma_join))


def interpretation_lines(question: InterpretedQuestion, *, label: str = "question") -> tuple[str, ...]:
    if not question.corrections:
        return ()

    def display(text: str) -> str:
        return "".join(char if char.isprintable() else " " for char in text)

    return (
        f"[{label} original] {display(question.original)}",
        f"[{label} interpreted] {display(question.interpreted)}",
        *(f"[{'corrected' if item.applied else 'kept original'}] "
          f"{display(item.original)!r} -> {display(item.suggested)!r} ({display(item.reason)})"
          for item in question.corrections),
    )


def run_understand(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot understand")
    parser.add_argument("question", help="Transcribed text to interpret locally.")
    parser.add_argument("--profile", choices=("mobile", "ai", "hybrid"), default="hybrid")
    parser.add_argument("--previous", action="append", default=[], metavar="TEXT", help="Earlier turn in chronological order.")
    parser.add_argument("--vocabulary-dir", type=Path, default=DEFAULT_VOCABULARY)
    parser.add_argument("--no-normalization", action="store_true")
    options = parser.parse_args(args)
    try:
        profiles = load_profiles(Path("knowledge"))
        vocabulary = None if options.no_normalization else TechnicalVocabulary.load(options.vocabulary_dir, profiles[options.profile])
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    started = perf_counter()
    result = vocabulary.interpret(options.question, options.previous) if vocabulary else InterpretedQuestion(options.question, options.question)
    elapsed_ms = (perf_counter() - started) * 1000
    lines = interpretation_lines(result)
    for line in lines or (f"[question original] {result.original!r}", f"[question interpreted] {result.interpreted!r}",):
        print(line)
    print(f"[timing] question understanding={elapsed_ms:.3f} ms")
    return 0
