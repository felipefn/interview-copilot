+++
title = "CI/CD and Observability"
source = "https://sre.google/workbook/canarying-releases/"
version = "Google SRE Workbook; OpenTelemetry signals and versioned SDK conventions"
verified = "2026-12-09"
+++

# CI/CD and Observability

## Build, promote, and release

Continuous integration verifies small changes quickly with repeatable builds and tests. Continuous delivery keeps an artifact ready to deploy, with approval possible at promotion time. Continuous deployment automates production release for changes that pass its gates. Build once from a pinned revision and promote the same immutable artifact. Keep configuration and credentials managed separately so a rollback can select a known artifact and compatible configuration.

## Rollout, rollback, and migrations

A canary starts with a small share of production traffic and compares error and latency indicators against a control. Set minimum sample sizes, time limits, and rollback criteria that account for normal noise. Keep database and service contracts compatible during mixed-version deployment. Add new schema fields, migrate readers and writers, then retire unused fields after the rollback window. Rehearse rollback and remediation for a failed migration, including changes that cannot be undone instantly.

## Signals and verification

Metrics show patterns, traces connect operations across boundaries, and structured logs retain detailed events. Propagate trace context and avoid high-cardinality metric labels such as raw request IDs. Use service objectives to identify customer impact and define paging thresholds. Validate telemetry during staging and canaries with deliberate test traffic, including failing requests and timeouts. Check that logs are redacted and alerts link to a runbook with a realistic recovery action.

See [OpenTelemetry signals](https://opentelemetry.io/docs/concepts/signals/).
