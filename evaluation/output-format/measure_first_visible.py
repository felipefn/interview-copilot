"""Measure local processing up to the first nonblank delta, without calling a model."""

from statistics import median
from timeit import repeat

from interview_copilot.rag.answer_output import AnswerOutput
from interview_copilot.rag.answer_prompt import CitationStream

QUESTION = "How does indexing work?"
CONVENTIONAL = {
    "prose": ("Start with the index key.", " Then traverse the tree."),
    "separate whitespace": ("\n ", "Use the index.", " Continue."),
    "Talking Points": ("- **Locate** the key.", "\n- Read the matching pages."),
    "fenced Python": ("````", "python\n", "return {'key': 'value'}\n", "````"),
}


def first_visible(pieces, *, normalized, citations):
    output = (AnswerOutput(QUESTION, ("E1",) if citations else ()) if normalized
              else CitationStream() if citations else None)
    for index, piece in enumerate(pieces, 1):
        visible = output.feed(piece) if output is not None else piece
        if visible.strip():
            return index, visible


def measure(action):
    trials = repeat(action, number=20000, repeat=7)
    return median(trials) * 1_000_000 / 20000


if __name__ == "__main__":
    for citations in (False, True):
        for name, pieces in CONVENTIONAL.items():
            def before():
                return first_visible(pieces, normalized=False, citations=citations)

            def after():
                return first_visible(pieces, normalized=True, citations=citations)

            first, second = before(), after()
            before_us = measure(before)
            after_us = measure(after)
            print(f"{name}, citations={citations}, delta {first[0]} → {second[0]}, "
                  f"{before_us:.2f} → {after_us:.2f} µs")
