+++
title = "System Design Fundamentals"
source = "https://sre.google/sre-book/handling-overload/"
version = "Language-independent system design and Google SRE service practices"
verified = "2026-12-09"
+++

# System Design Fundamentals

## Requirements and rough capacity

Clarify traffic shape, payload sizes, latency targets, durability, and what users consider failure. Size peak demand separately from averages. At 2,000 requests/s and 100 ms average time in a stable system there are roughly 200 requests in flight, following Little's Law. Tail latency and traffic spikes matter when setting headroom. Trace one read and one write through the interface, storage, and async processing. Estimate limits by identifying the component whose load grows first.

## Partitioning, caching, and backpressure

Scale reads with caching or replicas where stale data is acceptable. Choose cache keys, TTL, invalidation, and a plan for simultaneous misses on hot keys. Partition storage by a key that distributes real traffic and still supports critical queries. Use a queue when slow work can outlive a request, with bounded backlog and a clear overload policy. Put timeouts at dependency boundaries and retry only eligible operations within the caller's deadline. Unbounded retries can amplify traffic during partial failure.

## Reliability and test design

Define what a client sees when a dependency is slow, down, or serving stale reads. Set service-level targets and use metrics such as latency, error rate, queue lag, and saturation to detect when assumptions fail. Load-test with realistic variation, hot keys, and cache warm-up. Test burst recovery and data restoration under load, and compare measured bottlenecks with the original capacity estimate before adding components.

See the [AWS Builders' Library on timeouts, retries, and jitter](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/).
