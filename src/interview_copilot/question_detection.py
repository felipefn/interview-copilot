"""Conservative, local detection of English interview questions from ASR revisions."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum, auto

from .transcription.source import TranscriptionEvent

DEFAULT_QUESTION_SILENCE_MS = 850
_MAX_SEGMENTS = 5
_RECENT_QUESTION_SECONDS = 4
# Measured: when ASR splits one spoken question at a pause, the next segment's first partial
# arrives about 0.9 s after the previous final. Only questions that refer to the previous turn wait.
_CONTINUATION_GRACE_SECONDS = 1.2
_AUX = r"am|are|is|was|were|do|does|did|have|has|had|can|could|will|would|should|may|might|must"
_DIRECT = re.compile(
    rf"(?:what|which|who|where|when|why|how|whose)\b|(?:{_AUX})\b", re.I,
)
_REQUEST = re.compile(
    r"(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
    r"(?:tell (?:me|us)(?: about)?|walk (?:me|us) through|"
    r"explain|describe|compare|give (?:me|us) (?:an?|one) (?:example|instance)|"
    r"talk (?:me|us) through|outline|discuss|elaborate on)\b", re.I,
)
_FOLLOW_UP = re.compile(
    r"(?:and\s+)?(?:what about|how about|why not|in what way)\b|"
    r"(?:and|but)\s+(?:(?:what|which|who|where|when|why|how)\b|"
    rf"(?:{_AUX})\b)", re.I,
)
_BEHAVIORAL = re.compile(
    r"\b(?:a (?:time|situation|case|project) (?:when|where|in which)|"
    r"have you ever|how did you handle)\b", re.I,
)
_CONTINUATION = re.compile(
    r"^(?:that|which|who|where|when|if|unless|while|with|without|in|for|using|under|between|"
    r"on|by|about|after|before|versus|compared to|"
    r"as well as|especially|assuming|given that|rather than)\b", re.I,
)
_WORD = re.compile(r"[\w]+(?:['’][\w]+)*")
_LEAD_IN = re.compile(
    r"^(?:(?:so|okay|ok|well|now|um|uh|alright|all right|(?:and\s+)?(?:finally|lastly|also))[,\s]+)+", re.I,
)
_ENUMERATION = re.compile(
    r"^(?:(?:question|number)\s+)?(?:one|two|three|four|five|first|second|third|fourth|fifth|\d+)"
    r"(?:\s+question)?(?:[\s]*[,.):–-]\s*|\s+)|^next question(?:\s*[,.:–-]\s*|\s+)", re.I,
)
_RESUME_PREFACE = re.compile(
    r"^(?:i (?:saw|read|noticed)\b.{0,100}\b(?:r[eé]sum[eé]|cv)\b|"
    r"i (?:saw|read|heard|noticed) that you\b|"
    r"(?:on|in) your (?:r[eé]sum[eé]|cv)\b|your (?:r[eé]sum[eé]|cv)\b|"
    r"you (?:mentioned|said)\b)", re.I,
)
_SCENARIO_PREFACE = re.compile(
    r"^(?:suppose|imagine|assuming|given|consider (?:a|the) (?:case|scenario|situation)|"
    r"let['’]s (?:say|assume|imagine)|in (?:a|the) (?:case|scenario|situation) (?:where|in which))\b", re.I,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_QUESTION_BOUNDARY = re.compile(r"(?<=\?)\s+")
_SCENARIO_BOUNDARY = re.compile(r"(?<=[.!?,;:])\s+")
_INVERTED_WH = re.compile(
    rf"\b(?:what|which|who|where|when|why|how)(?:\s+(?:else|long|many|much|often|soon))?"
    rf"\s+(?:{_AUX})\s+(?:you|we|i)\b", re.I,
)
_TRADE_OFFS = r"trade[-‐‑ ]?offs"
_DEPENDENT_REQUEST = re.compile(
    rf"(?:explain (?:the |those |these )?(?:(?:main|key) )?(?:{_TRADE_OFFS}|risks|reasoning|rationale)|"
    r"(?:give|show) (?:(?:me|us) )?(?:an?|one) (?:concrete |specific )?example|"
    r"(?:walk|talk) (?:me|us) through (?:it|that|this|your (?:approach|reasoning))|"
    r"(?:explain|elaborate on) (?:it|that|this|your (?:choice|answer)))", re.I,
)
_DEPENDENT_QUESTION = re.compile(
    r"(?:why(?: so| not)?|how(?: so)?|what (?:would|do) you (?:choose|pick|prefer)|"
    rf"what (?:are|would be) the (?:(?:main|key) )?(?:{_TRADE_OFFS}|risks)|"
    r"(?:how|why) (?:would|could|do|did) you (?:test|choose|do|implement|verify|measure) (?:it|that|this))", re.I,
)
_DEPENDENT_PREFIX = re.compile(r"^(?:and\s+|then\s+)?(?:please\s+)?", re.I)
_DEPENDENT_REQUEST_START = re.compile(
    r"(?:explain(?: (?:the|those|these)(?: (?:main|key))?)?(?: trade[-‐‑ ]?(?:of{0,2})?)?|"
    r"(?:give|show)(?: (?:me|us))?(?: (?:an?|one)(?: (?:concrete|specific))?)?|"
    r"(?:walk|talk)(?: (?:me|us)(?: through)?)?)", re.I,
)
_REFERENCE = re.compile(r"\b(?:it|them|that|this|those|these|the same)\b", re.I)
_REPORTED_ASK = re.compile(r"\b(?:asks?|asked|wonder(?:s|ed)?)\s*[,:'\"“‘]?\s*$", re.I)
_RHETORICAL = re.compile(
    r"^(?:does that make sense|you know what i mean|who (?:cares|would have thought)|am i right)[?.!\s]*$", re.I,
)
_ADDITIONAL_INTENT = re.compile(r"^(?:and\s+)?(?:how |what challenges\b|what difficulties\b|why )", re.I)
_WH_CONTRACTION = re.compile(r"^((?:(?:and|but)\s+)?(?:what|who|where|when|why|how))['’](s|re|d|ll)\b", re.I)
_CONTRACTED_AUXILIARIES = {"s": "is", "re": "are", "d": "would", "ll": "will"}
_DANGLING = set(
    "a an the to of in on at for from by with without into about between through as "
    "and or but because if when where while than whether my our your their its "
    "is are was were be been being "
    "do does did have has had can could will would should might must use using "
    "explain describe design implement handle choose prefer compare versus vs".split()
)
_BARE = re.compile(r"^(?:and\s+|but\s+)?(?:why|how)(?:\s+so)?\s*\?$", re.I)
_NOMINAL_FOLLOW_UP = re.compile(r"^(?:and|but)\s+(?:the|its|their)\s+(.+)\?$", re.I)
_EMBEDDED_WH = re.compile(
    r"^(?:(?:what|which|who|where|when|why|how|whose)|(?:which|whose)\s+[\w-]+)"
    r"\s+(?:i|you|we|they|he|she|it)\b", re.I,
)
_SUBORDINATE_WH = re.compile(r"^(?:when|where|why|how)\s+(?:the|a|an|my|our|your|their)\b", re.I)
_SHORT_AUXILIARY = re.compile(rf"^(?:{_AUX})\s+(?:a|an|the|my|our|your|their)\b", re.I)
_MISSING_PREDICATE = re.compile(
    r"^(?:(?:and|but)\s+)?(?:(?:what|which|who|where|when|why|how)\s+)?"
    r"(?:do|does|did|can|could|will|would|should|may|might|must)\s+"
    r"(?:i|you|we|they|he|she|it|this|that)(?:\s+please)?\W*$", re.I,
)
# A preposition stranded after its verb ends a complete sentence: "the projects you worked on."
_STRANDED_PREPOSITION = re.compile(
    r"\b(?:you|we|i|they|he|she)\s+(?:(?:have|had|were|are|was|been|ever|really|mostly|also|currently)\s+){0,2}"
    r"(?:work(?:s|ed|ing)?|focus(?:es|ed|ing)?|rel(?:y|ies|ied|ying)|depend(?:s|ed|ing)?|deal(?:s|t|ing)?|"
    r"talk(?:s|ed|ing)?|think(?:s|ing)?|thought|care(?:s|d)?|look(?:s|ed|ing)?|collaborat(?:e|es|ed|ing))"
    r"\s+(?:on|in|with|about|for|at|from)\s*[.?!][\"'”’)]*\s*$", re.I,
)
# Wording that points back to the previous turn ("those projects", "your contribution").
CONTEXT_REFERENCE = re.compile(
    r"\b(?:those|these|that|this) (?:projects?|ones?|companies|company|clients?|roles?|jobs?|"
    r"teams?|experiences?)\b|\bwhich one\b|\byour (?:contribution|role)\b|\bwhat did you do\b|"
    r"\bwhy was (?:it|that) (?:so )?(?:difficult|hard|challenging)\b|\bwhat happened next\b|"
    r"\bwhat was the (?:result|outcome)\b", re.I,
)
_CONJUNCTION = re.compile(r"^(?:and|also|plus|or)\b", re.I)
_MULTI_PART = re.compile(r"(?:,\s*|\s)(?:and|also)\s+(?:what|which|who|where|when|why|how)\b", re.I)
_UNFINISHED_REQUEST = re.compile(r"\b(?:about a (?:time|situation|case)|(?:assuming|given|sure|so) that)\W*$", re.I)


class QuestionState(Enum):
    LISTENING = auto()
    COLLECTING = auto()
    WAITING_FOR_SILENCE = auto()
    WAITING_FOR_FINAL = auto()


@dataclass(frozen=True)
class DetectedQuestion:
    segments: tuple[TranscriptionEvent, ...]
    kind: str
    part: int = 0

    @property
    def original(self) -> str:
        return "\n".join(event.text for event in self.segments)

    def logical_questions(self) -> tuple[DetectedQuestion, ...]:
        """Split clearly independent interrogatives coalesced into one ASR final."""
        if len(self.segments) != 1:
            return (self,)
        event = self.segments[0]
        text = event.text
        start = 0
        kind = self.kind
        questions = []
        for boundary in _SENTENCE.finditer(text):
            if text[boundary.start() - 1] != "?":
                continue
            clause = _SENTENCE.split(text[boundary.end():], maxsplit=1)[0].strip()
            next_kind, complete = _classify(clause, has_history=False)
            if not complete or next_kind != "direct question" or not clause.endswith("?"):
                continue
            if _REFERENCE.search(clause) or _dependent_turn(clause):
                continue
            questions.append(self._part(event, text[start:boundary.start()].strip(), kind, len(questions)))
            start, kind = boundary.end(), next_kind
        if not questions:
            return (self,)
        questions.append(self._part(event, text[start:].strip(), kind, len(questions)))
        return tuple(questions)

    @staticmethod
    def _part(event: TranscriptionEvent, text: str, kind: str, part: int) -> DetectedQuestion:
        return DetectedQuestion((TranscriptionEvent(event.type, event.segment_id, text, event.timestamp_ms),), kind, part)

    def snapshot(self, recent: tuple[TranscriptionEvent, ...]) -> tuple[TranscriptionEvent, ...]:
        """Keep earlier history and make this question the last item for LiveAnswerSession."""
        first = self.segments[0]
        ids = {event.segment_id for event in self.segments}
        history = tuple(
            event for event in recent
            if event.segment_id not in ids and event.timestamp_ms <= first.timestamp_ms
        )
        return (*history, TranscriptionEvent(self.segments[-1].type, first.segment_id, self.original, first.timestamp_ms))


@dataclass(frozen=True)
class QuestionDecision:
    reason: str
    question: DetectedQuestion | None = None


def strip_question_enumeration(text: str) -> str:
    phrase = _LEAD_IN.sub("", text.strip())
    suffix = _ENUMERATION.sub("", phrase, count=1)
    if suffix != phrase and (_DIRECT.match(suffix) or _REQUEST.match(suffix) or _FOLLOW_UP.match(suffix)):
        return suffix
    return text


def _scenario_clauses(phrase: str) -> Iterator[str]:
    """Find explicit clause boundaries, or inversion when ASR omits a comma."""
    for boundary in _SCENARIO_BOUNDARY.finditer(phrase):
        if not _REPORTED_ASK.search(phrase[:boundary.end()]):
            yield phrase[boundary.end():]
    for match in _INVERTED_WH.finditer(phrase):
        before = phrase[:match.start()].rstrip()
        if not before.endswith(('"', '“', '‘')) and not _REPORTED_ASK.search(before):
            yield phrase[match.start():]


def _dependent_opening(text: str) -> str:
    return _DEPENDENT_PREFIX.sub("", text.strip()).rstrip("?.! ")


def _dependent_turn(text: str, *, requests_only: bool = False) -> bool:
    clauses = _SENTENCE.split(text.strip())
    return all(
        _DEPENDENT_REQUEST.fullmatch(opening := _dependent_opening(clause))
        or (not requests_only and _DEPENDENT_QUESTION.fullmatch(opening))
        for clause in clauses
    )


def _dependent_event(event: TranscriptionEvent) -> bool:
    return _dependent_turn(event.text) or bool(
        event.type == "partial" and _DEPENDENT_REQUEST_START.fullmatch(_dependent_opening(event.text))
    )


def _dependent_suffix(text: str) -> int | None:
    for boundary in _QUESTION_BOUNDARY.finditer(text):
        if _dependent_turn(text[boundary.end():]):
            return boundary.start()
    return None


def _classify(text: str, *, has_history: bool) -> tuple[str | None, bool]:
    phrase = _LEAD_IN.sub("", strip_question_enumeration(text).strip())
    if _RHETORICAL.fullmatch(phrase):
        return None, False
    if _RESUME_PREFACE.match(phrase):
        # A résumé lead-in qualifies a later question. It is not a request by itself.
        completion = False
        for clause in re.split(
            r"(?<=[.!?])\s+|,\s+(?=(?:(?:can|could|would) you|explain|tell me)\b)", phrase, flags=re.I,
        )[1:]:
            kind, complete = _classify(clause, has_history=has_history)
            if kind is not None:
                completion = complete
        return "résumé question", completion
    if _SCENARIO_PREFACE.match(phrase):
        for clause in _scenario_clauses(phrase):
            sentence = _SENTENCE.split(clause, maxsplit=1)[0]
            if not _SCENARIO_PREFACE.match(sentence) and _classify(sentence, has_history=False)[1]:
                return "contextual question", True
        return "contextual question", False
    if (suffix := _dependent_suffix(phrase)) is not None:
        return _classify(phrase[:suffix], has_history=has_history)
    phrase = _WH_CONTRACTION.sub(lambda match: f"{match[1]} {_CONTRACTED_AUXILIARIES[match[2].lower()]}", phrase)
    if has_history and (
        _BARE.fullmatch(phrase) or (phrase.endswith("?") and _DEPENDENT_QUESTION.fullmatch(_dependent_opening(phrase)))
    ):
        return "follow-up", True
    if has_history and (nominal := _NOMINAL_FOLLOW_UP.fullmatch(phrase)):
        words = _WORD.findall(nominal[1].lower())
        return "follow-up", bool(words and words[-1] not in _DANGLING)
    if _EMBEDDED_WH.match(phrase) or _SUBORDINATE_WH.match(phrase):
        return None, False

    match = _FOLLOW_UP.match(phrase)
    if match:
        kind = "follow-up"
    elif match := _REQUEST.match(phrase):
        kind = "explanation request"
    elif match := _DIRECT.match(phrase):
        kind = "direct question"
    else:
        return _context_question(phrase, has_history)

    body = _WORD.findall(phrase[match.end():].lower())
    if _BEHAVIORAL.search(phrase):
        kind = "behavioral question"
    if (
        not body or (body[-1] in _DANGLING and not _STRANDED_PREPOSITION.search(phrase))
        or _UNFINISHED_REQUEST.search(phrase) or _MISSING_PREDICATE.fullmatch(phrase)
    ):
        return kind, False
    if kind == "follow-up" or _REQUEST.match(phrase):
        return kind, True

    words = _WORD.findall(phrase.lower())
    if len(words) < 3 or (len(words) < 4 and _SHORT_AUXILIARY.match(phrase)):
        return kind, False
    # A wh-clause needs at least a subject and predicate or a complement.
    if len(words) == 3 and words[0] in {"how", "why", "where", "when"} and words[1] in {"to", "do", "does", "did"}:
        return kind, False
    return kind, True


def _context_question(phrase: str, has_history: bool) -> tuple[str | None, bool]:
    """A statement followed by its question in one utterance: "The list drops frames. How would you investigate it?"."""
    sentences = _SENTENCE.split(phrase)
    if not 2 <= len(sentences) <= 3 or not sentences[-1].endswith("?"):
        return None, False
    if any(sentence.endswith("?") or _classify(sentence, has_history=False)[0] is not None for sentence in sentences[:-1]):
        return None, False
    kind, complete = _classify(sentences[-1], has_history=has_history)
    if kind in {"direct question", "explanation request", "behavioral question"}:
        return "contextual question", complete
    return None, False


def contextual_manual_question(recent: tuple[TranscriptionEvent, ...]) -> DetectedQuestion | None:
    if len(recent) < 2:
        return None
    before, last = recent[-2:]
    kind, complete = _classify(before.text, has_history=True)
    if kind is not None and complete and _dependent_turn(last.text):
        return DetectedQuestion((before, last), kind)
    if kind in {"résumé question", "contextual question"} and not complete and _classify(last.text, has_history=False)[1]:
        return DetectedQuestion((before, last), kind)
    return None


class QuestionDetector:
    """One pending question, with bounded continuation and a monotonic quiet period."""

    def __init__(self, silence_ms: float = DEFAULT_QUESTION_SILENCE_MS) -> None:
        if not math.isfinite(silence_ms) or silence_ms <= 0:
            raise ValueError("question silence must be a positive finite duration")
        self.silence = silence_ms / 1000
        self.state = QuestionState.LISTENING
        self.deadline: float | None = None
        self._segments: dict[str, TranscriptionEvent] = {}
        self._consumed: dict[str, int] = {}
        self._latest_ms = 0
        self._updated_at = 0.0
        self._has_history = False
        self._delivered_at: float | None = None
        self._dependent_segment: str | None = None
        self._late_dependent_segment: str | None = None
        self._held = False

    def observe(self, event: TranscriptionEvent, now: float) -> tuple[QuestionDecision, ...]:
        self._latest_ms = max(self._latest_ms, event.timestamp_ms)
        if event.segment_id in self._consumed:
            if event.type == "final":
                return (QuestionDecision("segment already triggered or submitted manually"),)
            return ()
        if event.timestamp_ms < self._latest_ms - 60_000:
            return (QuestionDecision("segment outside recent audio"),)

        decisions = []
        previous = self._segments.get(event.segment_id)
        if previous == event or (previous and previous.type == "final"):
            return ()
        if self._delivered_at is not None and (not self._segments or (previous is not None and len(self._segments) == 1)):
            recent = (now - self._delivered_at <= _RECENT_QUESTION_SECONDS
                      or event.segment_id == self._late_dependent_segment)
            if event.type == "final":
                if recent and _dependent_turn(event.text, requests_only=True):
                    self._consume((event,))
                    self._reset()
                    self._late_dependent_segment = None
                    return (QuestionDecision("dependent request after a submitted question"),)
                self._delivered_at = None
                self._late_dependent_segment = None
            elif recent:
                self._late_dependent_segment = event.segment_id
        if previous and event.segment_id == self._dependent_segment and not _dependent_event(event):
            # A partial can look dependent until ASR adds a new subject or qualifier.
            del self._segments[event.segment_id]
            self._dependent_segment = None
            previous = None
        if previous:
            self._segments[event.segment_id] = event
        else:
            if self._segments and self._continuation_expired(now):
                decisions.append(QuestionDecision("pending question expired before continuation"))
                self._reset()
            if self._segments and event.timestamp_ms < next(iter(self._segments.values())).timestamp_ms:
                return (*decisions, QuestionDecision("late segment outside the pending question"))
            if not event.text.strip():
                return tuple(decisions)
            kind, _ = _classify(event.text, has_history=self._has_history)
            previous_kind, previous_complete = self._classification()
            dependent = previous_complete and _dependent_event(event)
            contextual = bool(self._segments and _RESUME_PREFACE.match(next(iter(self._segments.values())).text.strip()))
            continues_context = (
                contextual and (not previous_complete or _ADDITIONAL_INTENT.match(event.text.strip()) is not None)
                or previous_kind == "contextual question" and not previous_complete and kind != previous_kind
                # "Which of those projects…?" + "And what was your contribution?" split by ASR at a pause.
                or self._held and _CONJUNCTION.match(event.text.strip()) is not None
            )
            unfinished_list = (
                self.state is QuestionState.COLLECTING
                and re.search(r"\b(?:and|or|including)\W*$", self._pending_text(), flags=re.I) is not None
            )
            continues_request = (
                kind == "explanation request"
                and _MISSING_PREDICATE.fullmatch(_LEAD_IN.sub("", self._pending_text().strip()))
                and _REQUEST.match(event.text.strip()) is not None
            )
            if self._segments and (not (continues_context or dependent) or len(self._segments) >= _MAX_SEGMENTS) and (
                (kind is not None and not (continues_request or unfinished_list))
                or len(self._segments) >= _MAX_SEGMENTS
                or (
                    self.state in {QuestionState.WAITING_FOR_SILENCE, QuestionState.WAITING_FOR_FINAL}
                    and not _CONTINUATION.match(event.text.strip())
                )
            ):
                if (
                    (kind is not None or event.type == "final")
                    and previous_kind is not None and previous_complete and self._all_final()
                ):
                    # A separate utterance can confirm the boundary of the previous final.
                    old = self._detect(previous_kind, "complete wording before a separate utterance", now)
                elif kind is None and event.type == "partial" and len(self._segments) < _MAX_SEGMENTS:
                    return ()
                else:
                    old = self.on_silence(now)
                if old is not None:
                    decisions.append(old)
                if self._segments:
                    decisions.append(QuestionDecision("pending question superseded by a new utterance"))
                    self._reset()
            if kind is None and not self._segments:
                if event.type == "final":
                    self._has_history = True
                    decisions.append(QuestionDecision("no supported question or request opening"))
                return tuple(decisions)
            self._segments[event.segment_id] = event
            if dependent and event.segment_id != next(iter(self._segments)):
                self._dependent_segment = event.segment_id

        text_changed = previous is None or previous.text != event.text
        if text_changed:
            self._updated_at = now
        kind, complete = self._classification()
        if kind is None:
            self._reset()
            return (*decisions, QuestionDecision("revision removed the question opening"))
        self.state = QuestionState.WAITING_FOR_SILENCE if complete else QuestionState.COLLECTING
        last = next(reversed(self._segments.values()))
        if complete and self._all_final() and kind != "résumé question":
            if self._hold_for_continuation(now):
                return tuple(decisions)
            if last.text.strip().endswith("?"):
                return (*decisions, self._detect(kind, "complete wording and final question mark", now))
            if (self._dependent_segment == last.segment_id and last.text.strip().endswith((".", "!"))) or (
                _dependent_suffix(last.text) is not None
            ):
                return (*decisions, self._detect(kind, "complete wording with a dependent request", now))
        if text_changed or self.deadline is None:
            self.deadline = self._updated_at + self.silence
        return tuple(decisions)

    def _hold_for_continuation(self, now: float) -> bool:
        """Give a single-part question about the previous turn a short window for "And what…?"."""
        if self._held or not self._has_history or len(self._segments) != 1:
            return False
        text = self._pending_text()
        if not CONTEXT_REFERENCE.search(text) or _MULTI_PART.search(text):
            return False
        self._held = True
        self.state = QuestionState.WAITING_FOR_SILENCE
        self.deadline = now + _CONTINUATION_GRACE_SECONDS
        return True

    def on_silence(self, now: float) -> QuestionDecision | None:
        if self.deadline is None or now < self.deadline:
            return None
        self.deadline = None
        kind, complete = self._classification()
        if kind is None or not complete:
            return QuestionDecision("incomplete wording after silence; waiting for continuation")
        if not self._all_final():
            self.state = QuestionState.WAITING_FOR_FINAL
            return QuestionDecision("complete partial after silence; waiting for final transcription")
        return self._detect(kind, "complete wording confirmed by silence", now)

    def mark_submitted(self, snapshot: tuple[TranscriptionEvent, ...], now: float | None = None) -> None:
        """Suppress automatic delivery of a question the user already requested with Enter."""
        if snapshot:
            self._delivered_at = now
            self._late_dependent_segment = None
            latest = snapshot[-1]
            if latest.segment_id in self._segments:
                self._consume(tuple(self._segments.values()))
                self._reset()
            else:
                self._consume((latest,))

    def pending_question(self, now: float) -> DetectedQuestion | None:
        """Return complete wording for an explicit Enter request, including partials."""
        if self._continuation_expired(now):
            return None
        kind, complete = self._classification()
        if kind is not None and complete:
            return DetectedQuestion(tuple(self._segments.values()), kind)
        return None

    def _classification(self) -> tuple[str | None, bool]:
        return _classify(self._pending_text(exclude_dependent=True), has_history=self._has_history)

    def _pending_text(self, *, exclude_dependent: bool = False) -> str:
        parts = [event.text.rstrip() for event in self._segments.values()]
        if exclude_dependent and self._dependent_segment is not None:
            while len(parts) > 1 and _dependent_turn(parts[-1]):
                parts.pop()
        preface = _LEAD_IN.sub("", parts[0].strip()) if parts else ""
        if _SCENARIO_PREFACE.match(preface) and len(parts) > 1:
            if not any(_DIRECT.match(clause) or _REQUEST.match(clause) for clause in _scenario_clauses(preface)):
                parts[0] = parts[0].rstrip(".?!") + "."
            parts[1:-1] = [part.rstrip(".?!") for part in parts[1:-1]]
            return " ".join(parts)
        separator = ". " if _RESUME_PREFACE.match(preface) else " "
        parts[:-1] = [part.rstrip(".?!") for part in parts[:-1]]
        return separator.join(parts)

    def _continuation_expired(self, now: float) -> bool:
        return now - self._updated_at > max(_RECENT_QUESTION_SECONDS, self.silence * 3)

    def _all_final(self) -> bool:
        return all(event.type == "final" for event in self._segments.values())

    def _detect(self, kind: str, reason: str, now: float) -> QuestionDecision:
        question = DetectedQuestion(tuple(self._segments.values()), kind)
        self._consume(question.segments)
        self._has_history = True
        self._delivered_at = now
        self._late_dependent_segment = None
        self._reset()
        return QuestionDecision(reason, question)

    def _consume(self, events: tuple[TranscriptionEvent, ...]) -> None:
        self._consumed = {
            key: timestamp for key, timestamp in self._consumed.items() if timestamp >= self._latest_ms - 60_000
        }
        self._consumed.update((event.segment_id, event.timestamp_ms) for event in events)

    def _reset(self) -> None:
        self._segments.clear()
        self.deadline = None
        self.state = QuestionState.LISTENING
        self._dependent_segment = None
        self._held = False
