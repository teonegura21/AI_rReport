# ADR-A001: Python orchestration, a TypeScript PWA, C++ components through nanobind

- Status: Accepted (built in A1)
- Date: 2026-12-09
- Supersedes: ADR-0002 (C++ core, TypeScript edges), archived in docs/archive/rreport/adr/

## Context

rReport was C++23 end to end: 51.8k lines, I/O-bound orchestration included.
The diagnosis that started Alfred found that rigor spent on the wrong layer
(docs/plan.md, §1.1). What Alfred needs is mostly in Python, and well
maintained there: PydanticAI, DBOS, Pipecat, vLLM's clients, Docling,
trafilatura. Its interface is a PWA, which means TypeScript.

Some of rReport's C++ is the opposite case. It is pure, I/O-free code,
fuzzed and mutation-tested, that decides what Alfred may call verified: text
made comparable, numbers by value, quote alignment, the citation-marker
parser.

## Decision

- **Python 3.13** (a uv workspace, `alfred/`) holds orchestration, agents,
  ingestion and memory. Its layers are held by import-linter contracts. ruff
  runs with every rule, pyright runs in strict mode, and pytest runs with
  hypothesis.
- **TypeScript and React** (`web/`) hold the cockpit.
- **C++** (`native/`) holds only the trust layer and hot paths, bound by
  **nanobind** into the `alfred-native` wheel. The boundary's rules are
  stated in native/python/alfred_native.cpp:
  - offsets are code points in Python (UTF-16 units for the browser);
  - a bad argument raises ValueError before the C++ can assert on it;
  - the C++'s errors raise `alfred_native.Error`;
  - every call releases the GIL.

## Consequences

- There are three toolchains in CI, each held to its strictest settings.
- The boundary converts every offset. Hypothesis properties hold the
  conversion, and three mutants of it were each killed.
- The C++ keeps rReport's whole discipline: sanitizers, fuzzing and
  mutation testing, where a wrong answer costs the most.

## Alternatives considered

- **All C++, as rReport was.** Rejected: the ecosystem Alfred needs is
  Python, and orchestration gains nothing from C++.
- **All Python.** Rejected: rewriting the trust layer would discard its
  fuzzing and mutation-testing record for no gain.
- **pybind11.** Rejected for nanobind, which compiles faster, makes smaller
  modules, and generates type stubs from the built module.
