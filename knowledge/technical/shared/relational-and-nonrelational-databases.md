+++
title = "Relational and Non-Relational Databases"
source = "https://www.postgresql.org/docs/17/transaction-iso.html"
version = "PostgreSQL 17 transaction semantics; MongoDB Server data modeling guidance"
verified = "2026-12-09"
+++

# Relational and Non-Relational Databases

## Model data around invariants and query shape

A relational database can enforce unique, foreign-key, and other constraints close to the data. Use transactions where a set of updates must commit together and indexes that match common predicates and orderings. Document stores can keep related fields in a single aggregate for common reads and atomic single-document changes. Separate large, unbounded collections and choose references when independent update patterns make duplication expensive. Review the consistency and transaction guarantees of the chosen engine rather than assuming them from its category.

## Isolation and query plans

PostgreSQL 17 defaults to Read Committed, where each ordinary statement can see a newly committed snapshot. A read-then-write decision that spans statements can race. Prefer a constraint or atomic SQL statement when possible. Use appropriate locks or Serializable isolation with whole-transaction retry for multi-step invariants. Inspect query plans with `EXPLAIN`. An index can reduce reads while introducing write cost and storage overhead. Compare selective and broad query shapes on data with realistic distribution.

## Load, migration, and recovery tests

Use concurrency tests for competing transactions, duplicate IDs, and serialization retries. Test migrations on representative data volume and validate rollback behavior or a forward repair path. With replicas, exercise lag and read-your-writes requirements. Run actual backup restorations to verify recovery time and tolerated data loss, and measure query latency under write load as well as against a quiet test database.

See [PostgreSQL query plans](https://www.postgresql.org/docs/17/using-explain.html) and [MongoDB data modeling](https://www.mongodb.com/docs/manual/data-modeling/).
