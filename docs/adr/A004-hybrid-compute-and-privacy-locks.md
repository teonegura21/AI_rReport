# ADR-A004: Hybrid compute, behind four privacy locks and default-deny egress

- Status: Accepted (labels built in A1; the locks in A3)
- Date: 2026-12-09
- Supersedes: ADR-0017 (local models only)

## Context

rReport ran local models only. For Alfred the user chose hybrid compute:
- **Qwen4-35B-A3B**, with embeddings, reranking and speech, runs on their
  machine.
- **DeepSeek V4.1 Flash**, hosted, runs only on public work, where its
  quality pays.

Personal data must never reach it, by construction, not by care.

## Decision

The details are in docs/plan.md, §11.

- **Labels come from provenance**, never from a caller. They are public,
  personal and secret. What is derived from items carries the highest of
  their labels, and what is derived from nothing is an error: the rule fails
  closed. This is `alfred.core.labels`, built in A1.
- **Four locks**:
  1. A task allowlist. Conversation, voice, lenses, the user model and
     dreaming are never eligible for the hosted model.
  2. Explicit declassification. A local model turns personal input into a
     public task spec. The spec is stored and shown in the audit view.
  3. Gateway-side rendering. A hosted request carries no free text, only a
     template id and a context pack id. The gateway re-reads every item's
     label, renders the messages, and writes the audit row before sending.
     Any non-public item fails closed.
  4. A kill switch, the audit log, and a nightly replay of it.
- **Default-deny egress.** Every container sits on an internal network.
  Outbound traffic passes a logging proxy with a per-service allowlist.
  Telemetry is off everywhere (docs/telemetry.md).

## Consequences

- The privacy eval is a hard gate from day one: zero non-public items in any
  off-box request, held by property tests, mutation tests and a red team.
- Some tasks run slower, locally, than they would hosted.

## Alternatives considered

- **Local only.** The user declined: it caps research and verdicts at the
  local model's quality.
- **Labels declared by callers.** Rejected: a forgotten label would fail open.
