"""Opt-in numeric probes for the stability replay. Production imports are unchanged."""

import json
import os
import sys
import time

destination = os.environ.get("IC_STABILITY_TELEMETRY")
if destination and "live" in sys.argv:
    from interview_copilot.conversation import ConversationContextManager
    from interview_copilot.rag.live_answer import LiveAnswerSession

    log = open(destination, "a", encoding="utf-8", buffering=1)

    def record(kind, **values):
        log.write(json.dumps({"type": kind, "unix_s": time.time(), "pid": os.getpid(), **values}) + "\n")

    original_apply = ConversationContextManager.apply
    original_prepare = LiveAnswerSession.prepare
    last_sample = 0.0

    def apply(self, event):
        global last_sample
        accepted = original_apply(self, event)
        now = time.monotonic()
        if now - last_sample >= 10:
            last_sample = now
            record("context", segments=len(self._segments), finalized_ids=len(self._finalized),
                   utf8_bytes=sum(len(item.text.encode()) for item, _ in self._segments.values()))
        return accepted

    def prepare(self, snapshot):
        packed = original_prepare(self, snapshot)
        record("prompt", snapshot_segments=len(snapshot), prompt_tokens=packed.prompt.prompt_tokens,
               context_window=packed.prompt.runtime.context_window, method=packed.prompt.runtime.counter.method,
               output_reserved=self.settings.max_tokens)
        return packed

    ConversationContextManager.apply = apply
    LiveAnswerSession.prepare = prepare
    record("observer.ready")
