+++
title = "Applied AI engineering"
source = "Interview Copilot starter knowledge"
version = "1"
+++

# Applied AI engineering

## Machine learning and evaluation

Start with a measurable task and a baseline. Split the data in a way that
matches production, such as a time-based split for forecasting. Keep evaluation
examples separate from tuning and use a Python pipeline to reproduce feature
transforms, model versions, and metrics. Compare gains with the cost of serving
and maintaining the model.

## Retrieval-augmented generation

Split source documents into coherent passages, embed them, and retrieve relevant
passages before calling the language model. Track retrieval quality separately
from answer quality. Recall at k can reveal whether the necessary source is
among the retrieved passages. Evaluate answer grounding independently and use
a fallback when the sources provide insufficient evidence.

## Agents and tool interfaces

Use an agent when the model must choose between multiple steps or tools. Give
tools narrow, typed inputs and handle tool errors explicitly. MCP can expose
tools and resources through a standard interface. Bound execution by time and
step count, and require explicit approval for sensitive writes. Evaluate tool
selection and task outcomes separately.

## LLMOps

Version models, prompts, and retrieval indexes together with evaluation data.
Track response quality, latency, and cost for each release. Compare changes on
a fixed evaluation set and a sample of recent cases before rollout. Keep a
rollback path for serving, prompt, and index changes.
