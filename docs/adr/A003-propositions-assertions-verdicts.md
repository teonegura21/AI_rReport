# ADR-A003: A graph of propositions, assertions, verdicts and functional attributes, bi-temporal

- Status: Accepted (built from A6)
- Date: 2026-12-09
- Supersedes: ADR-0005 (closed-world atomization), as the product's premise

## Context

rReport atomized one video in a closed world: everything it said, nothing
else. Alfred's knowledge spans every source it is given, and the user's own
thoughts. Sources disagree. Ideas have histories. "What did I think in
March?" must have an answer.

## Decision

The model is in docs/plan.md, §5.
- A **proposition** is content, deduplicated across sources.
- An **assertion** is someone asserting a proposition: who, where (a
  verified quote), when, about which period, with what stance and modality.
  Two sources that disagree are two assertions, or two propositions linked
  by CONTRADICTS. Neither invalidates the other.
- A **verdict** is what a research run concluded about a proposition. Verdicts
  are append-only.
- An **attribute** is a fact with valid time. Only a predicate the registry
  declares functional is invalidated by a new value: an
  `EXCLUDE USING gist` constraint makes the new value close the old one.
- **System time** is kept on everything, so that Alfred knows when it believed
  what.
- **Entity resolution** works on mentions:
  - strong ids first, then blocking, scoring and a grey band for a model;
  - reversible merges, recorded in an ops log that replays after
    re-extraction;
  - gated on the wrong-merge rate and B³, since a wrong merge poisons the
    graph and a duplicate is cheap.
- The ontology starts small: six entity types and seven relation types. It
  grows only when an eval or a use case asks.

## Consequences

- Perspectives coexist, contradictions are relations, and a re-extraction
  never loses a user's correction.
- Extraction is per window of about 2k tokens, with evidence before content.
  An item whose quote does not verify is dropped.

## Alternatives considered

- **Invalidating a contradicted fact, as Graphiti does.** Rejected: it is
  wrong for sources that disagree, which is the common case.
- **Bare triples.** Rejected: they carry no provenance per assertion, so
  "who said so, where" would be lost.
