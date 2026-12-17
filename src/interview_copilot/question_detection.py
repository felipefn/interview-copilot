"""Conservative, local detection of English interview questions from ASR revisions."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import Enum, auto

from .transcription.source import TranscriptionEvent

DEFAULT_QUESTION_SILENCE_MS = 850
_MAX_SEGMENTS = 5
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

    @property
    def original(self) -> str:
        return "\n".join(event.text for event in self.segments)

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
    phrase = _WH_CONTRACTION.sub(lambda match: f"{match[1]} {_CONTRACTED_AUXILIARIES[match[2].lower()]}", phrase)
    if has_history and _BARE.fullmatch(phrase):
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
        return None, False

    body = _WORD.findall(phrase[match.end():].lower())
    if _BEHAVIORAL.search(phrase):
        kind = "behavioral question"
    if (
        not body or body[-1] in _DANGLING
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


def contextual_manual_question(recent: tuple[TranscriptionEvent, ...]) -> DetectedQuestion | None:
    if len(recent) < 2:
        return None
    before, last = recent[-2:]
    if not _RESUME_PREFACE.match(before.text.strip()) or _classify(before.text, has_history=True)[1]:
        return None
    if _classify(last.text, has_history=True)[1]:
        return DetectedQuestion((before, last), "résumé question")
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
            contextual = bool(self._segments and _RESUME_PREFACE.match(next(iter(self._segments.values())).text.strip()))
            continues_context = contextual and (
                self.state is QuestionState.COLLECTING or _ADDITIONAL_INTENT.match(event.text.strip()) is not None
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
            if self._segments and (not continues_context or len(self._segments) >= _MAX_SEGMENTS) and (
                (kind is not None and not (continues_request or unfinished_list))
                or len(self._segments) >= _MAX_SEGMENTS
                or (
                    self.state in {QuestionState.WAITING_FOR_SILENCE, QuestionState.WAITING_FOR_FINAL}
                    and not _CONTINUATION.match(event.text.strip())
                )
            ):
                previous_kind, complete = self._classification()
                if (
                    (kind is not None or event.type == "final")
                    and previous_kind is not None and complete and self._all_final()
                ):
                    # A separate utterance can confirm the boundary of the previous final.
                    old = self._detect(previous_kind, "complete wording before a separate utterance")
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

        text_changed = previous is None or previous.text != event.text
        if text_changed:
            self._updated_at = now
        kind, complete = self._classification()
        if kind is None:
            self._reset()
            return (*decisions, QuestionDecision("revision removed the question opening"))
        self.state = QuestionState.WAITING_FOR_SILENCE if complete else QuestionState.COLLECTING
        last = next(reversed(self._segments.values()))
        if complete and last.text.strip().endswith("?") and self._all_final() and kind != "résumé question":
            return (*decisions, self._detect(kind, "complete wording and final question mark"))
        if text_changed or self.deadline is None:
            self.deadline = self._updated_at + self.silence
        return tuple(decisions)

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
        return self._detect(kind, "complete wording confirmed by silence")

    def mark_submitted(self, snapshot: tuple[TranscriptionEvent, ...]) -> None:
        """Suppress automatic delivery of a question the user already requested with Enter."""
        if snapshot:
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
        return _classify(self._pending_text(), has_history=self._has_history)

    def _pending_text(self) -> str:
        parts = [event.text.rstrip() for event in self._segments.values()]
        separator = ". " if parts and _RESUME_PREFACE.match(parts[0].strip()) else " "
        parts[:-1] = [part.rstrip(".?!") for part in parts[:-1]]
        return separator.join(parts)

    def _continuation_expired(self, now: float) -> bool:
        return now - self._updated_at > max(4.0, self.silence * 3)

    def _all_final(self) -> bool:
        return all(event.type == "final" for event in self._segments.values())

    def _detect(self, kind: str, reason: str) -> QuestionDecision:
        question = DetectedQuestion(tuple(self._segments.values()), kind)
        self._consume(question.segments)
        self._has_history = True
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
