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
| **A2** | **Storage: Postgres 18 + pgvector, the §5.3 migrations, the vault, labels in the store, the first restore drill** | **Done (below)** |
| A3 | The gateway: engines, the egress proxy, the four privacy locks, the per-run memo, budgets, trajectories, tracing, the fake server | Next |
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

## A2 as built

The plan asked for:
- Postgres 18 with pgvector 1.0, in Compose;
- the migrations of §5.3, tested up and down;
- the vault, with put, get and verify;
- the repositories;
- the label constraints, with property tests;
- restic, and the first restore drill.

| Commit | What |
|---|---|
| `16103ba` | Row ids (UUIDv7) and layered settings |
| `d6676e7` | BLAKE3 from Python (`alfred_native.hashing`), and the vault |
| `0350911` | A two-week cooldown on every dependency; Postgres's packages |
| `d27849d` | The schema, with labels the database keeps |
| `ef0b202` | The repositories |
| `a512810` | Backups and their drill; Postgres as the box runs it, and CI on it |
| `b2ea700` | ADR-A016 to A018, the README, the telemetry audit |
| `8856cc4` | Mutation tests of the label rules and the store's invariants |
| `e61e93e` | The Postgres image, pinned by digest |
| the commit adding this section | This section |

Where A2 differs from the plan, and why:
- **Ids are UUIDv7, not ULIDs** (ADR-A016): the same idea, in a type
  Postgres knows.
- **The database keeps the labels** (ADR-A017), rather than the
  repositories: a forgotten raise in Python cannot leak. This is the plan's
  "label constraints", made into rules no path around the store can skip.
- **One driver, psycopg 3, not asyncpg.** DBOS 3.7, which A4 brings,
  requires psycopg; it also runs the migrations' scripts and the
  application's async code.
- **Repositories are synchronous** functions of a connection, called from
  async code through `AsyncConnection.run_sync`: one implementation for
  scripts, tests and the application.
- **The schema's shape**, where §5.3 left room:
  - A capture is its own table: the user's act (who, from where, what they
    said with it) is personal, the source it captured may be public, and one
    source is captured many times.
  - Embeddings are a table per kind of thing embedded (segment, proposition,
    entity), so that each vector's parent is a foreign key: its label and its
    deletion follow the parent's.
  - Aliases are rows (`entity_alias`), with their folded forms and labels of
    their own: what entity resolution blocks on, and an alias learned from a
    private note stays personal on a public entity.
  - Evidence is link tables (verdicts, attributes and user facts cite
    assertions; relations cite segments), not arrays of ids: foreign keys
    hold, and labels flow through them.
- **The operational tables arrive with their phases**: the call memo, model
  calls, the hosted audit, context packs, declassifications, trajectories and
  feedback (A3 to A5); style rules, SOUL and exemplars (A7, A16); briefings
  and research jobs (A8), with the verdict's research run; lenses (A13);
  skills (A17).
- **Settings hold what A2 needs** (`database`, `vault`, `backup`). The plan's
  routing, budgets, schedules, privacy and engines arrive with their phases.
- **Backups are logical**: pg_dump into restic, then the vault. Point-in-time
  recovery (a base backup and the WAL) is A20's; until then a restore is as of
  the last nightly run (docs/runbooks/storage.md).
- **The backup tooling is Python** (`alfred.store.backup`), not shell
  scripts: typed, tested end to end with a real repository, one error model.
- **CI runs the box's own Compose file**, first-boot script and all, rather
  than a service container: it migrates the box's database as Alfred's own
  role, then runs every test that needs Postgres.
- **Development used Postgres 16**, with pgvector 1.0 built from source: the
  environment that built A2 could not reach Postgres's apt repository. CI and
  the box run 18. The schema uses nothing either version lacks.
- **Postgres 19 is out** (autumn 2026). Alfred starts on 18, with a year of
  fixes behind it; moving is a `pg_upgrade` in a maintenance window.
- **Mutation testing of the Python and the SQL uses specs**, as `native/`
  does, rather than mutmut's generated mutants: a mutant of a trigger is an
  edit of the migration, which no Python mutator makes, and each spec names
  the test that guards its rule. The fast half (every mutant still finds its
  code and its test) runs in every CI run; the mutants themselves are run by
  hand when a rule changes.
- **A cooldown, new** (ADR-A018): nothing resolves to a file uploaded within
  two weeks of the lock. hypothesis stepped back from 6.170.35 to 6.170.17.

Found along the way:
- **A label lowered to its floor was quietly undone, not refused.** Postgres
  fires a table's triggers in the order of their names, and the raise to the
  parents' labels ran first. The refusal now runs first, by its name, and a
  mutant holds the order.
- **restic 0.16 saves a snapshot of an empty stdin**, with exit status 3: what
  a pg_dump that fails at once leaves. A failed run now forgets every
  snapshot it made.
- **A test of the capture race was flaky**: `pg_stat_activity` is read once
  per transaction, so a watcher that kept a transaction open read a stale
  snapshot. It polls in autocommit now; eight runs in a row pass.

Measured at A2:
- The schema: 26 tables, 18 enum types, 20 PL/pgSQL functions, 52 triggers,
  75 CHECK constraints, 35 foreign keys.
- Python: 168 tests in `alfred/` with Postgres (115 without it) and 41 in
  `native/`, strict pyright, 3 import contracts. The label property test
  passed 5000 random worlds before the schema was committed.
- 61 mutants (22 of the label rules' SQL, 39 of the Python's invariants),
  every one killed by the test that claims it.
- CI: 12 jobs, the new one running Postgres 18 as the box does.
- `native/`: unchanged at 308 C++ tests and 273 mutants; the binding gained
  BLAKE3, which passes clang-tidy and GCC's warnings as errors.

