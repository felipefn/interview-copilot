#!/bin/sh
set -eu
shift 2
exec "${IC_JI_REAL_PYTHON:?Set the real project Python path}" -c '
from interview_copilot import main
from interview_copilot.llm.client import LLMClient

async def forbidden(*args, **kwargs):
    raise AssertionError("This deterministic replay must not contact the generation endpoint")
    yield

LLMClient.astream_messages = forbidden
main()
' "$@"
