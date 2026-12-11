# Architecture decisions

Alfred's decisions, the A series. Each is written when its decision is made
(docs/plan.md, §17), as its context, the decision, its consequences and the
alternatives rejected.

| ADR | Decision | Supersedes |
|---|---|---|
| [A001](A001-python-typescript-and-cpp-components.md) | Python orchestration, a TypeScript PWA, C++ components through nanobind | ADR-0002 |
| [A002](A002-one-postgres.md) | One Postgres for the index, the graph, the user model, the workflows and the audit | ADR-0008 |
| [A003](A003-propositions-assertions-verdicts.md) | A graph of propositions, assertions, verdicts and functional attributes, bi-temporal | ADR-0005, as the premise |
| [A004](A004-hybrid-compute-and-privacy-locks.md) | Hybrid compute, behind four privacy locks and default-deny egress | ADR-0017 |
| [A005](A005-verified-citations.md) | Citations verified by code and by an entailment model, anchored by W3C selectors | ADR-0006, ADR-0009 |
| [A006](A006-dbos-and-the-call-memo.md) | DBOS durable workflows, and the per-run call memo | ADR-0004; keeps ADR-0020 |
| [A016](A016-uuidv7-ids.md) | Row ids are UUIDv7, made by Alfred before the row is written | — |
| [A017](A017-labels-in-the-database.md) | The database keeps the sensitivity labels: they only rise, and rises flow on | — |
| [A018](A018-dependency-cooldown.md) | A two-week cooldown on every dependency | — |

To be written as their phases decide them, from the plan's §17:
- A007, capabilities by role and approvals;
- A008, skills and their lifecycle;
- A009, the eval method and gold budgets;
- A010, budget classes and the escalation ladder;
- A011, voice;
- A012, capture;
- A013, serving;
- A014, the gateway and supply-chain pinning;
- A015, Hermes Agent as a source of ideas.

A016 onwards are decisions the plan did not foresee, numbered as they are made.

## rReport's decisions

ADR-0001 to ADR-0020 are rReport's, archived in
[docs/archive/rreport/adr/](../archive/rreport/adr/). `native/` still cites
some of them by number, such as ADR-0007 (errors as `std::expected`) and
ADR-0012 (how dependencies are acquired). For that code they still stand.
