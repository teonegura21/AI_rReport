# Telemetry: what each dependency sends, and how it is stopped

Alfred's rule (docs/plan.md, §11.2): nothing personal leaves the box, and
nothing phones home. This audit covers every dependency A1 brought in. Each
later phase adds its own here, with its switch. The plan already names some:
`VLLM_NO_USAGE_STATS=1` for vLLM, `HF_HUB_OFFLINE=1` for Hugging Face once
models are downloaded, and `DO_NOT_TRACK=1`.

The audit keeps two things apart:
- **Telemetry**: a tool reporting on itself or on the project to someone.
- **Fetching**: downloading the pinned packages a build asks for.

How each finding is known is stated: **read** in the source, **seen** in this
repository's own runs, or taken from the project's **documentation**. A3's
egress proxy will check the documented claims against logged traffic.

## At run time, on Alfred's machine

| Dependency | Sends anything? | Known by |
|---|---|---|
| alfred-native: rReport's C++, utf8proc, BLAKE3, OpenSSL's libcrypto, nlohmann_json, jsoncons | No. These are libraries without network code; libcrypto is used for hashing. | read |
| nanobind (inside the extension) | No. | read |
| React and React DOM (the cockpit) | No. | documentation |
| SQLAlchemy, Alembic and its Mako, greenlet, psycopg (with the libpq and OpenSSL its binary wheel bundles), pgvector's Python types (A2) | No. They connect to the database they are given, and nowhere else: no module opens a URL or a socket of its own (A2 searched their sources for `urlopen`, `http.client`, `requests`, `httpx`, `socket.create_connection` and the usual telemetry names; the one hit is an example in a docstring). | read |
| Postgres 18 and pgvector 1.0, in `pgvector/pgvector:1.0.0-pg18-trixie` (A2) | No. pgvector's C sources call no network function; the server speaks only to its clients. | read (pgvector), documentation (Postgres) |
| restic (A2) | Nothing but the backups, to the repository it is given: encrypted before they leave. | documentation |
| httpx, httpcore, h11, anyio, certifi, idna (A3) | No. They send the requests they are asked to send, and nothing else (A3 searched their sources as A2 did; every hit is a docstring). certifi is a CA bundle and idna an encoder, with no network code. Two of httpx's defaults still say too much. First, it names itself and its version in `User-Agent` (`python-httpx/0.29.0`). Second, with `trust_env` on, it takes proxies and CA files from the environment: `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`, `SSL_CERT_FILE`, `SSL_CERT_DIR`. It reads `.netrc` only when the caller passes `NetRCAuth`. The gateway's clients set both themselves (A3.3). | read |
| Starlette, uvicorn (A3) | No. uvicorn names itself in a `server: uvicorn` header unless it is passed `server_header=False`, which the gateway does. Starlette's OpenTelemetry middleware is opt-in, and reports only to the tracer it is given. | read |

## In development and CI

| Tool | What it sends | Stopped by | Known by |
|---|---|---|---|
| pyright, through its PyPI wrapper | A version check, GET `https://pypi.org/pypi/pyright/json`, whenever it may warn about a newer pyright (`pyright/_utils.py`, `_should_warn_version`). It uses its bundled pyright when the versions match, so it downloads no Node and no npm package. | `PYRIGHT_PYTHON_IGNORE_WARNINGS=1`, set in CI; set it locally too | read, and seen ("there is a new pyright version available") |
| npm | `npm audit` sends the dependency tree to the registry; the update notifier checks for a newer npm; `fund` prints appeals | `web/.npmrc`: `audit=false`, `fund=false`, `update-notifier=false`; CI also passes `--no-audit --no-fund` | read (npm's configuration) |
| uv, ruff, pytest, Hypothesis, import-linter, scikit-build-core, CMake | Nothing beyond fetching. Hypothesis keeps its examples in `.hypothesis/`, which git ignores. | — | documentation |
| Vite, Vitest, TypeScript, ESLint, typescript-eslint, jsdom, Testing Library | Nothing beyond fetching. | — | documentation |

## Fetching, at build time

- **Python packages** come from PyPI, pinned with hashes by `uv.lock`. Build
  tools are pinned in `build-system.requires`.
- **npm packages** come from the registry, pinned with integrity hashes by
  `web/package-lock.json`.
- **CMake's FetchContent** fetches the C++ dependencies the system lacks from
  GitHub, at pinned tags (`native/cmake/RrDependencies.cmake`).
- **CI** installs uv from PyPI (`pipx install uv==0.11.32`), and Node through
  `actions/setup-node`, at the version in `web/.nvmrc`.
- **The Postgres image** comes from Docker Hub, pinned by digest
  (`deploy/compose/postgres.yml`); its client tools for the backups, on the box
  and in CI, from Postgres's own apt repository, and restic from Ubuntu's.
- **The cooldown** (ADR-A018): no Python package resolves to a file uploaded
  after `exclude-newer` in the root `pyproject.toml`.
