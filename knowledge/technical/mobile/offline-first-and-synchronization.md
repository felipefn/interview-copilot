+++
title = "Mobile Offline-First Architecture and Synchronization"
source = "https://docs.flutter.dev/app-architecture/design-patterns/offline-first"
version = "Flutter 3.x architecture guidance; synchronization rules are application-defined"
verified = "2026-12-09"
+++

# Mobile Offline-First Architecture and Synchronization

## Local reads and durable writes

Have the screen observe a local database through a repository. A refresh updates local rows and the observer receives the changes. Expose freshness and pending state so a stale but usable result remains distinguishable from a sync failure. For offline edits, commit the local mutation and an outbox operation with a persistent ID in the same transaction. The outbox survives process termination. Replay according to entity ordering rules and apply acknowledgement atomically with marking the outbox entry complete.

## Conflict, deletion, and retry policy

Send a stable operation ID to a server that deduplicates replay. A lost acknowledgement otherwise turns an application retry into a duplicate mutation. Track the authoritative entity revision on each edit. If the server has a newer revision, choose an explicit policy such as merging independent fields, showing the conflict, or using a server-assigned last-write rule for low-value data. Client timestamps are vulnerable to clock skew. Represent deletions with tombstones or a sync protocol that prevents an older peer from resurrecting an item.

## Testing restart, reconnect, and migration

Model connectivity as a hint and verify remote reachability through requests. Mobile background scheduling is opportunistic, so also support foreground reconciliation and persist progress. Test airplane mode, a crash between local commit and acknowledgement, expired credentials, two devices editing the same record, and migration of a database containing queued operations. Use a fake server with controllable revisions, delays, and lost responses so convergence is observable without relying on network timing.
