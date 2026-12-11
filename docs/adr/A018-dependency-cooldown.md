# ADR-A018: A two-week cooldown on every dependency

- Status: Accepted (built in A2)
- Date: 2026-12-11
- Related: ADR-A014 (the gateway and supply-chain pinning, to be written in A3)

## Context

Alfred pins every dependency by hash (`uv.lock`, `web/package-lock.json`) and
every image by digest. Pinning makes a build repeatable, but not safe: it
faithfully repeats whatever version was locked. In 2026 LiteLLM's PyPI
releases were poisoned twice, and in October its Docker `latest` tag too. A
poisoned release is usually found and yanked within days. A lock taken in
those days pins the poison.

## Decision

- **Nothing resolves to a file uploaded after a fixed moment**:
  `[tool.uv] exclude-newer` in the root `pyproject.toml`, for direct and
  transitive dependencies alike. It is 2026-11-27, two weeks before A2.
- **The moment moves deliberately**, in the maintenance window, and never
  past two weeks before the day it moves. Moving it re-resolves the lock,
  whose diff is reviewed like code.
- **A pin that has crossed the line steps back** to the newest release before
  it. A2 found one: hypothesis 6.170.35, uploaded on 2026-12-08; it is
  6.170.17 now.

## Consequences

- A release is public for two weeks before Alfred can run it. A fix needed
  sooner (a security release) is taken by an explicit, reviewed exception:
  `exclude-newer-package` for that one package, removed at the next move.
- The cooldown covers Python. The web's npm packages and the images are
  pinned, and their own cooldown is the same rule applied by hand until a
  tool enforces it.

## Alternatives considered

- **A relative duration** ("14 days"). The lock would mean something
  different each day it is resolved; a fixed moment is a decision, recorded.
- **Hash pinning alone.** Repeatable, but it repeats a poisoned version as
  faithfully as a good one.
