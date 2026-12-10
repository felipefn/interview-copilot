+++
title = "Distributed Systems and Microservices"
source = "https://martinfowler.com/articles/patterns-of-distributed-systems/"
version = "Language-independent distributed systems patterns; CAP per Gilbert and Lynch"
verified = "2026-12-09"
+++

# Distributed Systems and Microservices

## Independent failure and consistency

A remote timeout leaves the caller uncertain whether the operation ran or the reply was lost. Set deadlines and assign durable request identities for retryable effects. A partition can prevent a system from simultaneously providing linearizable behavior and serving every request on reachable nodes under the CAP theorem's model. Choose behavior per operation. A strict balance update may wait or fail during partition, while a cached product listing can remain available with explicitly stale data.

## Service data ownership and event delivery

A service should own its write model and publish a versioned contract. In a transactional outbox, the local data change and event record commit together, then a relay delivers the record. A relay may deliver an event more than once, so consumers persist a deduplication key or make changes idempotent. A saga coordinates local transactions through recoverable steps with business-level compensation. Compensation itself can fail and needs retries or reconciliation, especially for irreversible effects.

## Failure injection and boundaries

Test duplicate and reordered events, a relay crash after publish, dependency timeouts after commit, and old consumers processing newer event versions. Assign event and correlation IDs so participants can recover a workflow without relying on one log. Use partition or latency simulations to test queue growth and recovery. Independently deployable services add coordination and operating costs, so validate that local changes really can release independently before expanding the service graph.

See [Gilbert and Lynch's perspective on CAP](https://dspace.mit.edu/entities/publication/dfcb6512-af44-4fc9-8e8b-1a8f28f1b53a).
