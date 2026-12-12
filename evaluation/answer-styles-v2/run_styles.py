"""Generate paired style and language samples through the local live pipeline."""

import asyncio
import json
import os
import sys
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "technical-regression"))
import run as regression
from interview_copilot.adaptive_question import AnswerStyle
from interview_copilot.answer_presentation import EnglishLevel
from interview_copilot.rag.answer_prompt import format_answer_messages
from interview_copilot.rag.inspection import export_inspection


def legacy_prompt(*args, live_instructions=None, **kwargs):
    if live_instructions is not None:
        live_instructions = live_instructions.plan.instructions(
            live_instructions.presentation.style, has_professional_evidence=bool(kwargs.get("professional_block")),
        )
    return format_answer_messages(*args, live_instructions=live_instructions, **kwargs)


async def main(*, follow_up=False):
    os.chdir(regression.ROOT)
    cases = regression.dataset()
    config = regression.settings()
    regression.assert_model_ready(config)
    output = HERE / "results"
    output.mkdir(mode=0o700, exist_ok=True)
    ids = ("tr-widgets", "dev-ai-paraphrase-split", "dev-hybrid-verified-disconnect", "tr-migration")
    work = [(case, AnswerStyle.NATURAL, EnglishLevel.C1, False) for case in ids]
    work += [(case, AnswerStyle.NATURAL, level, False) for case in ids[:2]
             for level in (EnglishLevel.B1, EnglishLevel.B2)]
    work += [(case, style, EnglishLevel.C1, legacy) for case in ids[:2]
             for style in (AnswerStyle.TALKING_POINTS, AnswerStyle.DETAILED) for legacy in (True, False)]
    assert len(work) == 16 and all(cases[case]["split"] != "reserved" for case, *_ in work)
    if follow_up:
        work = [(ids[0], AnswerStyle.NATURAL, EnglishLevel.C1, False),
                (ids[1], AnswerStyle.TALKING_POINTS, EnglishLevel.C1, False)]
    records = []
    opener = regression.open_live_answer_session
    for case, style, level, legacy in work:
        name = f"{case}--{style.value}--{level.value}" + ("--legacy" if legacy else "")
        path = output / (f"{name}--refined.json" if follow_up else f"{name}.json")
        if path.exists():
            records.append(path.name)
            continue
        mode = "adaptive-verified-fixture" if case == "dev-hybrid-verified-disconnect" else "adaptive"
        legacy_control = (patch("interview_copilot.rag.answer.format_answer_messages", legacy_prompt)
                          if legacy else nullcontext())
        with patch.object(regression, "open_live_answer_session", partial(opener, style=style, english_level=level)):
            with legacy_control:
                async with asyncio.timeout(100):
                    result = await regression.generate(cases[case], mode, {}, config)
        result["answer_style"] = style.value
        result["evaluation"]["prompt_revision"] = "refined" if follow_up else "previous" if legacy else "styles_v2"
        export_inspection(path, json.dumps(result, indent=2, ensure_ascii=False))
        records.append(path.name)
        print(f"{len(records)}/{len(work)} {name}", flush=True)
    manifest = "follow-up.json" if follow_up else "manifest.json"
    export_inspection(output / manifest, json.dumps({"new_generations": len(records), "records": records}, indent=2))


if __name__ == "__main__":
    asyncio.run(main(follow_up="--follow-up" in sys.argv))
