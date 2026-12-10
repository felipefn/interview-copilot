+++
title = "LLM Evaluation, Hallucinations, and Observability"
source = "https://arxiv.org/abs/2305.14251"
version = "FActScore (2023); OpenTelemetry GenAI convention stability varies by release"
verified = "2026-12-09"
+++

# LLM Evaluation, Hallucinations, and Observability

## Evaluation at the claim and task levels

Test factual support, task completion, adherence to output constraints, and abstention when evidence is insufficient. Use representative tasks with known evidence, counterexamples, and labeled failure cases. Long responses can be decomposed into atomic claims and checked against reliable sources, as in FActScore. Fluency and citation presence alone fail to establish factual support. A model judge should be checked against human ratings and evaluated for sensitivity to answer ordering and verbosity.

## Diagnosing hallucinations

Distinguish missing evidence, evidence that was retrieved but dropped, and a claim contradicted by the final context. Record which passages were available with their document revisions. Check citation-to-claim alignment and include examples where the right behavior is to acknowledge uncertainty. Fix retrieval, context assembly, or generation separately based on the observed failure mode. Roll out changes against a versioned evaluation set and inspect regressions for high-value slices.

## Production observability and regression gates

Correlate retrieval and generation spans through a request trace. Capture model revision, prompt and corpus versions, token counts, first-visible-token latency, and error categories. Log raw prompts or tool outputs only under an appropriate data policy with redaction, access controls, and retention limits. Use stable IDs to connect offline failures to sampled production traces. Test that metric labels are bounded and that telemetry cannot leak sensitive content. Pin the OpenTelemetry GenAI convention version because field names and maturity may change.

See the [OpenTelemetry GenAI semantic conventions](https://github.com/open-telemetry/semantic-conventions-genai).
