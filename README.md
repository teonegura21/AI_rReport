# Alfred

A personal cognitive OS, for one person on their own machine.

- **Capture** anything in one tap from the iPhone or the browser, acknowledged
  in under two seconds.
- **Understand** it in layers (gist, key ideas, structure, full text), and keep
  it in a temporal knowledge graph of who asserted what, across every source,
  with contradictions surfaced.
- **Know** its user: goals, projects, decisions and their outcomes, each fact
  with its confidence, validity and evidence.
- **Work overnight**: deep research on what was flagged, memory consolidation,
  and a three-layer briefing by morning (audio, map, dossier).
- **Talk**, voice first, and think through lenses ("what would Jung do?").
- **Tell the truth.** Every factual sentence cites its evidence, code verifies
  the citations, and nothing private leaves the box.

The design is [docs/plan.md](docs/plan.md); where each phase stands is
[docs/roadmap.md](docs/roadmap.md). **A1 and A2 are done**: the structure, the
trust layer from Python, the skeletons and their CI (A1); and the storage (A2):
Postgres with the plan's tables and sensitivity labels the database itself
keeps, the content-addressed vault, the repositories, and backups with a
restore drill that proves them. The rest arrives phase by phase.

## The repository

| Path | What |
|---|---|
| `alfred/` | The application, in Python 3.13: fifteen layers held apart by import contracts (`alfred/src/alfred/__init__.py`) |
| `native/` | The trust layer, in C++23: text made comparable, transcripts, votes, and **grounding**, the checks of cited prose. It reaches Python through nanobind (`native/python/`) as the `alfred-native` wheel |
| `web/` | The cockpit, a PWA (React, TypeScript) |
| `ios/` | Capture from the iPhone: the "Send to Alfred" Shortcut |
| `config/` | `alfred.toml`: every setting, as the code defaults it |
| `deploy/` | How the box runs Alfred: Postgres in Docker Compose, and the systemd timers of the backups and their drill |
| `docs/` | The plan, the roadmap, the decisions (`docs/adr/`), the runbooks (`docs/runbooks/`), the telemetry audit, and rReport's archive |

## Building

Ubuntu 24.04. The system packages first; `--with-clang` adds what the
sanitizer, fuzzing and clang-tidy builds need:

    sudo scripts/install-deps-ubuntu.sh --with-clang

**The C++ (`native/`).** Each preset builds in `native/build/<preset>`:

    cd native
    cmake --preset dev && cmake --build --preset dev && ctest --preset dev

| Preset | Build |
|---|---|
| `dev` | GCC, debug |
| `dev-clang` | Clang, with AddressSanitizer and UBSan |
| `tsan` | Clang, with ThreadSanitizer |
| `tidy` | clang-tidy on every translation unit, warnings as errors |
| `fuzz` | the libFuzzer targets (`cmake --build --preset fuzz --target rr_fuzzers`) |
| `release` | GCC, optimised |
| `ci-fetch` | dependencies from their pinned git tags only |

Mutation testing puts each rule's bug back and checks that a test catches it
(`native/tests/mutants/`). Never run it beside another build:

    cd native && scripts/mutate.py tests/mutants/grounding.toml

**The Python** is a uv workspace: `alfred`, and `alfred-native` built from
`native/`. Its tools are pinned in `pyproject.toml`:

    uv sync --all-packages
    uv run ruff check && uv run ruff format --check
    PYRIGHT_PYTHON_IGNORE_WARNINGS=1 uv run pyright
    uv run lint-imports
    uv run --directory alfred pytest
    uv run --directory native pytest

The tests that need Postgres run with `--postgres`: a server of version 16 or
later with pgvector 1.0, reached through Alfred's own settings, as a user who
may create databases and the `vector` extension. The backup tests also need
the server's client tools (`pg_dump` of its major version) and restic:

    ALFRED_DATABASE__USER=postgres ALFRED_DATABASE__NAME=postgres \
      uv run --directory alfred pytest --postgres

**The cockpit (`web/`):**

    cd web && npm ci
    npm run typecheck && npm run lint && npm test && npm run build
    npm run dev    # a development server

CI runs all of this on every push (`.github/workflows/ci.yml`).

## From rReport

This repository was **rReport** until commit `c05805c`, tagged
`rreport-final`. rReport turned a YouTube video into a *Retold Article*,
proven faithful by a Fidelity Ledger. Its tested C++ lives on in `native/`,
as Alfred's trust layer. Everything else is in its history and in
[docs/archive/rreport/](docs/archive/rreport/), with its design documents and
decisions.
