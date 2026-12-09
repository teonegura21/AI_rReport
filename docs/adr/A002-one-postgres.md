# ADR-A002: One Postgres for the index, the graph, the user model, the workflows and the audit

- Status: Accepted (built from A2)
- Date: 2026-12-09
- Supersedes: ADR-0008 (SQLite per library)

## Context

rReport kept a SQLite file per library. Alfred keeps much more:
- a hybrid index of segments (vectors and full text);
- a temporal knowledge graph;
- the user model;
- durable workflows;
- a per-run call memo;
- an audit log of everything that leaves the box.

It is for one user, on one machine. The graph stores in vogue suit it badly:
- KuzuDB was archived in October 2025.
- Graphiti dropped its Kuzu driver, invalidates facts that sources merely
  dispute, and spends about 160 model calls on a 5 KB document.
- Neo4j Community and FalkorDB bring licences and a server to run.

## Decision

- **Postgres 18**, with pgvector 1.0 (HNSW over halfvec) and its built-in
  full text, fused by reciprocal rank. pg_textsearch (true BM25) is adopted
  only if it wins the A5 retrieval suite.
- **The graph is tables** (§5.3), on a `node` supertable so that foreign keys
  hold. Traversal goes hop by hop in application code, with a budget per hop
  and a degree cap. Analytics, such as Leiden communities, run in memory.
- **DBOS** keeps its workflows in the same database (ADR-A006).
- **The vault** (originals) is content-addressed files on disk. restic backs
  up the database and the vault, and a restore drill proves the backups.

## Consequences

- There is one thing to back up and restore. One transaction can span a
  segment, its assertions and the user model.
- Graph queries are SQL and code, not Cypher; Apache AGE can add Cypher
  later if it is ever wanted.

## Alternatives considered

- **A graph database beside Postgres.** Rejected for the reasons above, and a
  second store to keep consistent.
- **SQLite, as before.** Rejected: there is no ANN index of pgvector's class,
  and no durable-workflow library built on it.
