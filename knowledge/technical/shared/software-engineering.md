+++
title = "Shared software engineering fundamentals"
source = "Interview Copilot starter knowledge"
version = "1"
+++

# Shared software engineering fundamentals

## Software architecture

Define module boundaries around responsibilities and keep dependencies pointed
toward stable domain contracts. Start with the simplest deployment that meets
the constraints. An independently deployed service can help when scaling or
release isolation matters, while adding operational and consistency overhead.

## Design patterns

Use a strategy when interchangeable algorithms share one interface, such as
pricing rules selected at runtime. Use an adapter to translate an external API
into the system's own contract. Introduce a pattern when it removes a specific
source of change or coupling.

## System design

Clarify load, latency, availability, and consistency requirements before
choosing components. Write and read paths can have different constraints. A
queue absorbs bursts but introduces delayed completion and must tolerate
duplicate delivery. Define what the user sees when each dependency fails.

## Git

Use small commits with one purpose and validate changes before merging.
Rebase changes on a private branch when a linear history is useful. On a
shared branch, revert a bad commit with a new commit so collaborators keep a
common history.

## Testing

Use fast unit tests for business rules, integration tests for real boundaries
such as database transactions, and a few end-to-end tests for critical flows.
Test failure paths, including timeouts and retries. Prefer assertions about
observable behavior over assertions about private implementation.

## Databases

Choose a relational schema for structured data that needs constraints and
transactions. Index columns according to measured queries and consider the
write and storage costs. Use isolation and uniqueness constraints to protect
invariants when more than one request writes concurrently.

## Networking

Name timeouts and retry limits explicitly, and use backoff with jitter to avoid
synchronized retries. Retrying a write can repeat its effect. Use an idempotency
key when a client may resubmit a logical operation, then test what happens if a
response is lost after the write succeeds.

## DevOps

Build a versioned artifact once and promote it across environments. Automate
test and deployment checks in CI, monitor health during a gradual rollout, and
keep rollback or roll-forward steps ready. Use logs, metrics, and traces to
link a change to its production effect.
