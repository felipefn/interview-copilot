+++
title = "Software Testing Strategies"
source = "https://martinfowler.com/articles/practical-test-pyramid.html"
version = "Language-independent test design and delivery practices"
verified = "2026-12-09"
+++

# Software Testing Strategies

## Selecting tests by risk

Unit tests give fast feedback about deterministic rules. Integration tests exercise a real boundary such as query behavior, message serialization, or configuration. Contract tests check compatibility of producer and consumer expectations without deploying an entire environment. Reserve end-to-end tests for high-value user journeys and wiring dependent on real deployment. Select the mix based on cost, reliability, and the kinds of regressions each level can catch.

## Test doubles and behavioral assertions

A stub returns configured results, a fake implements a simplified working contract, and a mock is used to assert interactions. Use doubles at external boundaries and keep important compatibility tests against the real implementation. Assert observable outcomes such as persisted records, published messages, or user-visible behavior. Interaction assertions are appropriate when call count or ordering is part of the requirement. Fakes need contract tests when divergence could hide data or timing failures.

## Reproducibility and confidence

Use deterministic clocks, explicit concurrency coordination, isolated fixtures, and reproducible random seeds. Property-based tests can explore invariants such as serialization round trips and money conservation. Boundary tests benefit from malformed inputs, partial failures, and retry cases. Track flaky test rate and time spent investigating failures. Coverage can show unexercised code, while an assertion against the wrong behavior can pass at any coverage level. Strengthen assertions at the most consequential failure points.
