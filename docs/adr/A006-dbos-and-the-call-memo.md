# ADR-A006: DBOS durable workflows, and the per-run call memo

- Status: Accepted (built from A3 and A4)
- Date: 2026-12-09
- Supersedes: ADR-0004 (artifacts are truth). It keeps ADR-0020 (resume by call memo).

## Context

rReport resumed a job from its artifacts' hashes, and replayed the model calls
of an unfinished stage from a per-job memo (ADR-0020). Alfred's workflows
(capture, ingestion, understanding, research, dreaming, the briefing) must
survive a crash or a reboot as well, and the overnight ones run unattended.
The box should run no workflow servers beyond Postgres.

## Decision

- **DBOS Transact**, a library over the same Postgres (ADR-A002), runs the
  workflows. Each step is checkpointed. GPU work goes through prioritised
  queues with concurrency limits, so overnight batches never starve voice.
  Schedules are DBOS cron.
- **The call memo is kept, scoped to one workflow run.** Its key is a BLAKE3
  hash of the weights, engine, quantization, template id and version,
  parameters, messages and seed. DBOS decides whether a *step* finished; the
  memo replays the *calls* inside a step that did not. It is deleted when the
  run completes.
- **Redeploys.** Workers are versioned. New code ships in the maintenance
  window, after the queues drain, and runs finish on the version that
  started them.

## Consequences

- There is no Temporal, Redis or NATS to run.
- A kill-and-resume test at six points proves resumption (A4).

## Alternatives considered

- **Temporal.** Rejected: a server to run, for one user.
- **Redis Streams or NATS.** Rejected: queues without durable execution.
- **Celery.** Rejected: no checkpoints within a task.
