# Roadmap

The phases of docs/plan.md (§14), with where each stands, and each finished
phase as built: its commits, and where it differs from the plan.

**The discipline** (the plan's, §14):
- Each phase lands as a reviewed commit series that builds, passes CI and
  updates its docs.
- `native/` keeps mutation testing and fuzzing. Python's invariant modules
  are mutation-tested, with every survivor killed or justified in writing.
- A changed prompt runs its suite.
- An ADR is written when its decision is made.
- No block starts until the previous one has been in daily use for a week.

## S1: the 30-day vertical slice

| Phase | What | Status |
|---|---|---|
| A0 | The box: OS, driver, Docker, gVisor, Tailscale, LUKS, backups; models pinned by checksum | Waiting on the machine (the user's) |
| **A1** | **The remake commit** | **Done (below)** |
| A2 | Storage: Postgres 18 + pgvector, the §5.3 migrations, the vault, labels in the store, the first restore drill | Next |
| A3 | The gateway: engines, the egress proxy, the four privacy locks, the per-run memo, budgets, trajectories, tracing, the fake server | Planned |
| A4 | Capture and ingestion: DBOS, the capture API and the iOS Shortcut, Web Push, the ingest workflows, the thin PWA | Planned |
| A5 | Recall, digests and evals: hybrid retrieval, citations with grounding and entailment, feedback, the eval harness | Planned |
| A6 | The knowledge graph: extraction, entity resolution, contradictions, attributes | Planned |
| A7 | The user model: T3, decisions, SOUL, style rules | Planned |
| A8 | Research and the briefing | Planned |

## S2 to S4, and later

| Block | Phases |
|---|---|
| S2: the cockpit, voice, media, the frank model, lenses | A9 cockpit · A10 voice · A11 media depth · A12 the frank model · A13 lenses |
| S3: self-improvement | A14 sandbox · A15 dreaming · A16 taste and exemplars · A17 skills |
| S4: advisor, optimisation, hardening | A18 code/ML advisor · A19 optimisation · A20 hardening |
| Later, if daily use asks | A21 iOS companion app · A22 browser extension · A23 email, calendar, tasks · A24 lens council · A25 LoRA on preference pairs |

## A1 as built

The plan asked for:
- `rreport-final` tagged;
- `native/` with nanobind and Python tests;
- the `alfred/`, `web/` and `ios/` skeletons;
- CI for all three;
- a README, ADR-A001 to A006, and the old docs archived;
- a telemetry audit.

It is done when CI is green, the grounding checks are callable from Python,
and the mutation drift check covers `native/`.

| Commit | What |
|---|---|
| `2384450` | `native/`: the C++ Alfred keeps (core, text, json, transcript, reason), the rest retired |
| `844c180` | `rr_grounding`: the citation-marker parser and the checks of cited prose (fidelity's successor) |
| `c882365` | `alfred_native`: the trust layer from Python, through nanobind |
| `51d4175` | The `alfred/`, `web/` and `ios/` skeletons, and their CI |
| `3afd066` | CI: `python-native` finds the wheel it built inside the uv workspace |
| `56a3178` | rReport's documents, archived in `docs/archive/rreport/` (a pure move: their history follows) |
| the commit adding this roadmap | This roadmap, the plan, ADR-A001 to A006, the telemetry audit, the README |

Where A1 differs from the plan, and why:
- **`verify_quote()` is `match_quote()`.** It is named as in C++, so the two
  layers read alike.
- **The binding is partial.** Python reaches `grounding` and `text`.
  `transcript`, the JSON spans and `reason` are bound in the phases that
  first call them (A3, A4), with the same offset rules.
- **A bug inherited from rReport was found and fixed.** An unclosed citation
  marker cut short by the parser's 64-byte limit could end inside a
  multi-byte character. Both fuzz targets now require every span to end on a
  code point boundary, which the Python binding relies on.
- **One rule is narrowed.** The evidence's bare "one" now supports a "1".
  rReport ignored a bare "one" on both sides of a check, which was harmless
  while articles kept the transcript's words. Alfred's answers paraphrase.
- **`alfred.core.labels` arrived early.** It is the sensitivity labels that
  every privacy lock rests on, and it is the skeleton's first real code.
  A2 builds the store's label constraints on it.
- **TypeScript is 6.0, not 7.** typescript-eslint supports TypeScript below
  6.1 only. 7 follows when it catches up.
- **uv is 0.11.32 everywhere,** with the matching `uv_build`: the version
  validated here, locally and in CI. Upgrades are deliberate.
- **The `rreport-final` tag exists in the author's clone only.** The session
  that made it could push branches, not tags. Push it once:
  `git push origin rreport-final` (it marks `c05805c`).

Measured at A1:
- `native/`: 308 C++ tests under GCC, Clang with ASan and UBSan, and TSan.
  273 mutants in 6 specs, every one killed by the test that claims its rule.
  The 208 carried over from rReport were run again after the move. The
  drift check covers all 273.
  5 fuzz targets.
- Python: 29 tests, strict pyright, and 3 import contracts.
- `web/`: 2 tests.
