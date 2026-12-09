# Alfred — remaking rReport into a personal cognitive OS

> Approved on 2026-12-09, at `c05805c` (tag `rreport-final`), the last commit of rReport.
> This is the plan as approved. What the build has changed since is recorded where it happened:
> decisions in docs/adr/, and each phase as built in docs/roadmap.md.
> Built from:
> - a file-by-file analysis of the repo;
> - web research against primary sources (Dec 2026);
> - the user's answers;
> - an independent architecture review, whose findings are integrated.
>
> UNVERIFIED marks a fact with a single secondary source. Each one is re-checked in the phase that depends on it.

## 0. Context

**Why.** rReport (this repo: phases P0–P29, 51.8k lines of production C++23, 37k lines of tests) is a careful machine for one job. It
turns a YouTube video into a *Retold Article* that keeps 40–80% of the transcript, proven by a Fidelity Ledger. The diagnosis the user
brought is right on the essentials: it is a hyper-precise **copyist**, not a **thinking partner**. Its cost goes into verifying every
sentence of one video, and its value stops at that video's edge. It also lacks the parts a second brain needs:
- no memory across sources;
- no model of the user;
- no proactivity and no voice;
- every interaction is CLI → wait → long page.

It has also **never run on a real model**.

**What we build instead: Alfred**, a single-user *personal cognitive OS*:
1. **Capture anything in one tap** from the iPhone share sheet or the PWA, acknowledged in < 2 s.
2. **Understand it in minutes, in layers** (gist → key ideas → structure → full text), linked into a **temporal knowledge graph of
   propositions and who asserted them**, across every source, with contradictions surfaced and the history of ideas kept.
3. **Know the user**: goals, projects, decisions and their outcomes, preferences; each fact with confidence, validity and evidence.
4. **Work overnight**: deep research on what was flagged, memory consolidation ("dreaming"), and a **3-layer morning briefing**
   (3–5 min audio · interactive map · full dossier).
5. **Talk**: voice-first, full duplex, about 1 s to first audio, launching background research mid-sentence.
6. **Think through lenses**: "What would Jung do in my situation?", grounded in Jung's own texts and the user's real history.
7. **Advise on code/ML with evidence**: run code in a sandbox, fetch current benchmarks, run baselines.
8. **Improve itself** without retraining: taste rules, exemplars, user-approved skills, eval-driven routing; trajectories kept for RL later.
9. **Tell the truth**:
   - every factual sentence cites a source;
   - code verifies quotes and numbers, and an entailment check verifies support;
   - uncertainty is stated;
   - no refusal theatre on legitimate hard topics;
   - **nothing private leaves the box.**

**Decisions made by the user (2026-12-09):**
| Topic | Decision |
|---|---|
| Compute | **Hybrid.** Qwen4-35B-A3B, embeddings, reranker and speech on the user's machine, always on. DeepSeek V4.1 Flash through a hosted API **only for public work**, behind a privacy router. |
| Machine | **RTX PRO 6000 Blackwell 96 GB workstation** at home (CUDA → vLLM). |
| Capture | **Private:** an iOS Shortcut in the share sheet + the PWA, straight to the box over Tailscale. **No Telegram** (its bot chats are not end-to-end encrypted). |
| Phone | **iPhone.** |
| Web search | **Self-hosted SearXNG** (after the scholarly APIs). |
| Language | **English only.** |
| rReport code | **Keep parts as C++ components** called from Python via nanobind; retire the rest (a tag keeps it; no data to migrate). |
| Stack | **Python** for orchestration, agents, ingestion and memory; **TypeScript** for the PWA; **C++** for the trust layer and hot paths. |
| Models | **Qwen4-35B-A3B** (local, FP8) and **DeepSeek V4.1 Flash** (hosted; latest checkpoint `DeepSeek-V4.1-Flash-1017`). |

## 1. The diagnosis, fact-checked

### 1.1 Against the repo
| # | Claim | Verdict | Evidence | What Alfred does instead |
|---|---|---|---|---|
| 1 | C++ rigor on an I/O-bound orchestration layer | **TRUE** | `rr/core/result.hpp:34` `std::expected`; ASan/UBSan/TSan + fuzzing in CI; mutation testing since P10 | Python orchestration; C++ kept as the tested trust layer (§13) |
| 2 | "Retelling 40–80%" is the wrong product | **PARTLY** | "40–80% *of the transcript*", a typical outcome (`docs/plan.md:101`); the premise is "nothing dropped" (ADR-0005) | **Layered compression**: gist → key ideas → structure → full text on demand |
| 3 | Test-time compute makes every video expensive | **PARTLY** | Built: 3 atomize samples, 4 drafts, cross-family sentence judging (`config/tiers/max.toml`). **3-way transcription voting was never built**, though the README advertises it. Fusion is built but off. **Nothing was measured** (R6 never ran) | Budgets per job class; extra compute only where an eval shows a gain; heavy work overnight |
| 4 | Fidelity Ledger over insight | **TRUE** | `src/eval` is the largest module (9.2k lines, 324 mutants), with no gold, no labels and an uncalibrated panel | Keep the *method* (§10), re-aimed at retrieval, graph, grounding, usefulness |
| 5 | Isolated jobs, static HTML, no cross-source memory | **PARTLY** | One HTML file per job: TRUE. The "Idea Map" **was never built**. No cross-source layer: TRUE | A temporal knowledge graph across all sources (§5) |
| 6 | Bound to YouTube's linear format | **Mostly TRUE** | Captions are the only input; anchors are timeline-only (ADR-0009); synced frames were never built | Anchors as W3C selectors (quote · position · time · page); many source kinds |
| 7 | GPU-pod friction | **PARTLY** | The hub starts and stops the pod itself, but every model step waits for it | An always-on box at home + a hosted reasoner for public work |
| 8 | "Uncensored" only at the quote level | **TRUE** | `must_quote` is checked by code (`fidelity/ledger.cpp:133`); stock instruct models (`docs/plan.md:179`) | A locally abliterated model with a refusal eval (§4.3) |
| 9 | Hostile UX | **Mostly TRUE** | CLI only, not even a queue; one long page | 1-tap capture, voice, PWA cockpit, briefings |
| 10 | Avionics discipline on a 10-milestone scope | **TRUE** | M0–M10 + extension + SaaS (`docs/plan.md:538-555`) | A **30-day slice in daily use**; rigor proportional to risk |

### 1.2 The diagnosis's own technical claims, checked against primary sources
| It said | What is true (Dec 2026) | So Alfred |
|---|---|---|
| Use Hermes Agent's `write_approval`, Holographic memory "with trust and decay", `agent-dreaming`, Atropos RL | Hermes Agent v1.0.0 (2026-12-08, MIT, ~270k stars) **has** staged `memory.write_approval` / `skills.write_approval` (diff → approve), SOUL.md, a Curator (skills go stale at 14 days and are archived at 30; pin, lock, rollback), and Holographic trust scores (+0.05 / −0.10) **but no decay**. "agent-dreaming" is **not official** (an open PR). **Atropos RL was removed** (2026-05-15). About 22k commits landed in one release cycle | **Borrows the ideas and the Agent Skills format; no fork.** Exposes an MCP server so that Hermes, or any agent, can use Alfred's knowledge, through the gateway |
| A temporal KG on KuzuDB / Graphiti | **KuzuDB archived** (2025-10-10). **Graphiti removed its Kuzu driver** (v0.32, Nov 2026). Graphiti *invalidates* a contradicted fact (wrong for disagreeing sources) and spends ~160 LLM calls on a 5 KB document | Its own graph in Postgres (§5), extracted per window, not per edge |
| Neo4j / FalkorDB | FalkorDB is SSPL/AGPL; Neo4j Community is GPLv3 with Graph Data Science capped at 4 cores | Not needed for one user. Apache AGE (Apache-2.0) if Cypher is ever wanted |
| Redis Streams / Temporal / NATS as the bus | **DBOS Transact 3.7** (MIT): durable workflows, queues and cron as a *library* on our Postgres; PydanticAI integrates it natively | DBOS + PydanticAI, with no extra servers |
| A model gateway (implied) | **LiteLLM was supply-chain-compromised twice in 2026**: in March, and on Oct 21, when Docker `latest` was compromised too | Its own thin gateway; everything pinned by hash or digest |
| Abliterated models | heretic v2.1 (AGPL tool; repo archived 2026-11-28). Ready Qwen4-35B-A3B heretic variants report refusals falling from 88 to 2 of 100, with KL divergence ≈ 0.045–0.05 | Phase A12 measures the stock model first, then the ready variants |
| Micro-VM sandboxes (Daytona…) | Daytona's open repo is unmaintained (core closed since June 2026); microsandbox is beta | **Docker + gVisor (`runsc`)** with hardening flags |
| Pipecat / LiveKit for voice | Pipecat 1.18 (BSD-2) offers peer-to-peer **SmallWebRTC** (no media server) and Smart Turn v3.2; LiveKit needs its own server | Pipecat |
| RL on weights for one user is a trap | Agreed: there are too few preference pairs and a better base arrives every 4–6 months | Learning in memory and orchestration first (§9); alternatives logged so pairs exist later |

### 1.3 What rReport got right, and Alfred keeps
- Resumability: a stage cache keyed by the *hashes* of its inputs, and a per-job call memo with derived seeds (ADR-0004, ADR-0020).
- The eval method: A/A noise floors, the paired bootstrap, frozen cross-family judges, calibration against a person's labels.
- The prompt discipline: a manifest, versions by hash, known failure modes, evidence before verdict, citation markers (ADR-0006).
- The text and transcript algorithms: punctuation projection, numbers by value, Smith–Waterman verbatim-quote alignment.
- Confidence read only from categorical tokens (P28 left free text out on purpose).
- Fault-injection testing (the oracle and FaultyProvider) and the kill-and-resume end-to-end test.
- Model hash pinning: `scripts/model-hashes.py` ports as is.

**The lesson Alfred is built around: real use first.** The slice is in daily use by day 30, and every later phase is judged by evals on the
user's own data.

## 2. Product specification

### 2.1 The loops
| Loop | Latency | What happens |
|---|---|---|
| Capture | < 2 s ack | input → vault (immutable) → `source` → durable workflow → notification "Got it: *title* · ready in ~N min" |
| Understanding | minutes | parse → transcribe/OCR → segment → embed → extract → integrate into the graph → layered digest + "why this matters to you" → Web Push |
| Conversation | voice ≈ 1 s · text first token < 2 s | context pack → answer with verified citations → may queue background work |
| Overnight 01:00–06:30 | hours | research · dreaming · evals · weekly taste compilation · briefing composed by a **hard 06:30 deadline** (partial results still ship) · 07:00 delivery |
| Learning | daily / weekly | signals → trajectories → style rules, exemplars, skill proposals (approval), routing updates from evals |

### 2.2 Use cases and acceptance criteria (each one is an eval suite, §10)
- **UC1 Overnight deep research.** In the evening the user shares a link (YouTube, TikTok/Reels, article, paper, PDF, screenshot) and dictates
  ~10 s ("check if he's bullshitting and find alternative methods"). By 07:00 there are three layers:
  - **L1:** a 3–5 min audio briefing.
  - **L2:** a map of what changed since the last briefing, **highlighting contradictions with what the user already knew**.
  - **L3:** a dossier giving every checked proposition a verdict (supported · contested · unsupported · unverifiable) with primary sources,
    a steelman of the opposite view, and 2–3 adjacent topics.

  *Accept:* every displayed quote verified by code (quote **yield** tracked); verdict accuracy ≥ 85% once its gold budget is met (§10.4);
  median user rating ≥ 4/5 over 2 weeks.
- **UC2 Lens analysis.** "What would Jung do in my situation?" Alfred answers in four parts:
  1. It restates the situation from memory and lists the user facts it used, which the user can edit.
  2. It applies ≥ 3 of the thinker's concepts, each cited to the thinker's own texts.
  3. It runs a devil's-advocate pass.
  4. It ends with concrete questions or experiments.

  **Local only.** *Accept:* a judge calibrated on the user's labels gives ≥ 4/5 on specificity and on faithfulness.
- **UC3 Code/ML advisor.** "Top 3 models for my problem" → profile the data in the sandbox, fetch current benchmarks, run
  time-boxed CPU baselines (GPU only off-peak), compare on the user's real constraints. *Accept:* every number reproducible from the attached
  code and logs; ≤ 20 min.
- **UC4 Recall.** "What did that video about X say about Y?" → answer with timestamped deep links in < 5 s; recall@10 ≥ 0.9 at its gold budget.
- **UC5 Voice.** A walking conversation (with the screen on until the native app, §8.1) with barge-in; "dig into this tonight" queues a job.
  *Accept:* p50 ≤ 0.9 s and p95 ≤ 1.4 s voice-to-voice, **measured end to end over Tailscale**.
- **UC6 Briefing.** Each morning:
  - overnight results;
  - surprising connections;
  - decisions due for review;
  - contradictions touching active projects;
  - ideas resurfaced on a spaced schedule;
  - **"3 things I learned about you"** to confirm or reject in one tap;
  - ≤ 2 minutes of one-tap labels where Alfred is least sure.

## 3. Architecture

```
 iPhone: Shortcut "Send to Alfred" (share sheet, offline outbox) · PWA (cockpit, voice, Web Push) ─┐
 Laptop: PWA (later: browser extension) ────────────────────────────────────────────────────────────┤ Tailscale (WireGuard)
                                                                                                     ▼ nothing public
┌──────────────── The box: RTX PRO 6000 96 GB workstation, always on ─────────────────────────────┐
│ EDGE       `tailscale serve` HTTPS → api (FastAPI: capture, REST, SSE, Web Push) · voice (Pipecat)│
│ WORKFLOWS  DBOS on Postgres: capture · ingest_* · understand · research · dreaming · briefing ·  │
│            taste · skills · evals   (checkpointed steps · prioritised GPU queues · cron)          │
│ AGENTS     PydanticAI, capabilities by role: conversation · extractor · research · lens ·        │
│            advisor · reviewer;  run_task = schema · checks · repairs · samples · ladder · budget  │
│ KNOWLEDGE  retrieval · graph · memory (T3, SOUL, decisions, style, exemplars) · declassify      │
│            grounding · text · transcript · reason ◄── alfred_native (C++ via nanobind)           │
│ GATEWAY    OpenAI-compatible service: router · PRIVACY LOCKS · per-run call memo · budgets ·     │
│            priorities · traces                                                                    │
│   ├─ vLLM: Qwen4-35B-A3B FP8 (+MTP) · Qwen3-Embedding-4B · Qwen3-Reranker-4B · NLI checker      │
│   ├─ speech: streaming + batch STT · diarization · TTS · VAD/turn detection                      │
│   └─ hosted, gateway-rendered public tasks only: DeepSeek V4.1 Flash (zero-data-retention host)  │
│ STORES     Postgres 18 (pgvector 1.0 · full-text · DBOS · T1–T3 · memo · audit) · vault (T0)     │
│ SIDECARS   sandbox (Docker + gVisor) · SearXNG · OTel collector + Jaeger · EGRESS PROXY           │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
        └── restic (encrypted, deduplicated) ──► off-site storage
```

**Principles:**
- **One box, one database.** Postgres holds the index, the graph, the user model, the workflows, the memo and the audit log: one thing to back
  up, and transactions that span a segment, its assertions and the user model.
- **Every model call goes through the gateway.** Privacy, memoisation, budgets, priorities and traces live in one place.
- **Hosted requests are rendered by the gateway itself** from public items and versioned templates (§11.1); no free text can reach them.
- **Default-deny egress.** Containers have no route out except through a logging egress proxy with per-service allowlists.
- **Untrusted content never meets a privileged capability.** Tool arguments drawn from retrieved text need the user's confirmation.
- **The C++ trust layer and the entailment checker verify what models say before anyone reads it.**
- **Rebuildable.** T1 and T2 can be rebuilt from T0 plus the operations log; embeddings are keyed by model, so a new model can run beside the old.

## 4. Models and serving

### 4.1 Roles
| Role | Model | Engine and settings | Notes |
|---|---|---|---|
| **Local LLM**: chat, extraction, vision, routing | `Qwen/Qwen4-35B-A3B-FP8` (Apache-2.0; 35B + ~20B n-gram table + 2B MTP; ~3–3.8B active; text/image/video in; 1M context) | vLLM 0.35.x, image pinned by digest; `--enable-auto-tool-choice --tool-call-parser qwen4 --reasoning-parser qwen4`; MTP speculative decoding (3 draft tokens); prefix caching; priority scheduling; **n-gram table in host RAM**; 128k default context | ~178 tok/s single stream on an RTX PRO 6000 at FP8 (UNVERIFIED). The hybrid attention (Gated DeltaNet + 1 sparse layer in 4) keeps the KV cache tiny (64k ≈ 0.65 GiB at FP8), but **reuses the prefix cache only from checkpoints** (rReport saw this with hybrid Qwen models, `docs/design/prompts.md:22`), so A3 measures it on Qwen4 |
| **Frank variant** (A12) | the best ready heretic variant (e.g. `GabrielVidal/Qwen4-35B-A3B-heretic`, refusals 88→2/100, KL 0.051) or our own heretic v2.1 run | as above | **One 35B resident, never two.** It becomes *the* local model if non-inferior on the tool and extraction suites; otherwise the abliteration ships as a **LoRA delta** (rank-1 per matrix) if vLLM supports LoRA on Qwen4's MoE layers (checked in A12) |
| Fallback LLM | `Qwen/Qwen3.6-35B-A3B` | vLLM profile | if Qwen4 serving proves unstable in its first weeks |
| **Hosted reasoner** (public only) | `DeepSeek-V4.1-Flash-1017` (MIT; 552B + 196B Engram; 8B prefill / 16B decode active; 1M context; image input; tools) | through a **zero-data-retention host** (OpenRouter ZDR routing or DeepInfra); DeepSeek's own API (`deepseek-flash`) as an opt-in | thinking effort low/high/max. DeepSeek API off-peak: $0.15/M input (cache miss), $0.003/M cached, $0.60/M output; peak ×2. May return no log-probs in thinking mode |
| Embeddings | `Qwen/Qwen3-Embedding-4B` (2560 dims, Matryoshka-truncatable; Apache-2.0) | vLLM pooling runner | challengers in the A5 suite: harrier-oss-v1-0.6b, Qwen3-Embedding-8B, EmbeddingGemma 2 |
| Reranker | `Qwen/Qwen3-Reranker-4B` (Apache-2.0) | vLLM | challenger: bge-reranker-v2-m3 |
| **Entailment (NLI) checker** | a small local NLI cross-encoder (chosen in A5) + the LLM at `deep`/`max` | CPU or GPU | "does this quote *support* this sentence?" |
| Multimodal retrieval (A11) | `Qwen3-VL-Embedding-2B` | vLLM | "find the slide that showed X" |
| Batch STT | `nvidia/parakeet-tdt-0.6b-v2` (English, word timestamps) | NeMo or sherpa-onnx | challengers: parakeet v3, Canary-1B-v2, Whisper large-v3-turbo |
| Streaming STT (voice) | Nemotron 3.5 ASR Streaming 0.6B · Nemotron-Labs Unified ASR 0.6B | sherpa-onnx 2.0.4 | chosen in A10 by WER on the user's own recordings and by latency |
| Diarization | `nvidia/Nemotron-3-Diarization` (~100M params, streaming + offline, ≤ 8 speakers; DIHARD III DER 12.73) | NeMo | fallback: pyannote community-1 |
| TTS | candidates: Kokoro-82M (fast baseline) · Qwen3-TTS (streaming) · Chatterbox (expressive) · dots.tts (54–85 ms to first audio) | small FastAPI services | briefing voice by a **blind listening test** (A8); voice-mode TTS by latency + quality (A10) |
| Turn-taking | Silero VAD + **Smart Turn v3.2** (8 MB, CPU, 10–100 ms) | Pipecat | — |
| OCR specialist (only if A11 needs it) | PaddleOCR-VL-1.6 (0.9B, Apache-2.0) or GLM-OCR (0.9B, MIT) | vLLM | Qwen4's native vision comes first |

### 4.2 The gateway (`alfred.gateway`, a service on the box)
- **Interface:** OpenAI-compatible `/v1/chat/completions`, `/v1/embeddings` and `/v1/rerank`, so PydanticAI, DSPy, Pipecat and an external
  agent all work unchanged. Alfred headers: `X-Alfred-Task`, `X-Alfred-Budget` (`reflex`·`normal`·`deep`·`max`), `X-Alfred-Run`
  (workflow run id), `X-Alfred-Render` (the hosted path, §11.1). **A request without a render header is local-only.**
- **Router:** task kind × budget class × privacy → engine and parameters, from `[routing]` in `alfred.toml`. Routing tables are updated
  from eval results, not by a bandit.
- **Priorities:** voice > interactive > overnight batch (vLLM priority scheduling). A barge-in **aborts** the engine request.
- **Call memo (ADR-0020, kept as it was).**
  - It is scoped to one workflow run and deleted when the run completes.
  - Key: BLAKE3(weights hash, engine, quantization, template id@version, params, messages, seed).
  - The DBOS checkpoint is authoritative for *step* completion; the memo replays *calls* inside an unfinished step.
  - Long-lived logs (`model_call`, trajectories) have a retention policy. Test cassettes come from the fake server only, never from real calls.
- **Budgets:** per-class token, GPU-second and dollar ceilings, plus a daily cap on hosted spend with an alert.
- **Traces:** an OTel span per call and per workflow step, and *write-ahead* rows in `hosted_audit`.
- **No LiteLLM** (compromised twice in 2026): the gateway is ~1k lines over the official `openai` SDK.

### 4.3 The frank model (no refusal theatre)
Hosted DeepSeek is not abliterated. Conversation, lenses and anything personal therefore run on the **local** model, which is also the
private one.

A12 runs two kinds of suite:
- the `refusal` suite: legitimate sensitive prompts (psychology, ethics, contested history, medicine, drugs, sexuality), plus checks for
  **silent omissions in JSON answers** (ADR-0017 decision 4);
- the capability suites: extraction F1, tool-call accuracy, a small reasoning set.

It measures the **stock model first**, then the candidates, and keeps the variant with the fewest refusals that is **non-inferior** on capability.

Licence: Apache-2.0 derivatives keep the LICENSE and NOTICE files and are marked as modified. heretic's AGPL applies to the tool, not to the weights
(our reading, UNVERIFIED).

## 5. Data model

### 5.1 The four tiers
| Tier | Holds | Store | Rule |
|---|---|---|---|
| **T0 Cold vault** | originals: media, PDFs/EPUBs, screenshots, audio, captions, keyframes, raw transcripts, HTML snapshots | content-addressed files (`vault/ab/cd/<blake3>`), restic-backed | immutable; never pasted raw into a prompt (ADR-0004 kept) |
| **T1 Hybrid index** | segments with anchors; embeddings in `embedding(object_id, model_id, vec halfvec)` | Postgres 18: **pgvector 1.0** (HNSW on halfvec; iterative scans on by default for filtered search) + built-in full-text (`english` tsvector) fused by RRF. **pg_textsearch 1.6** (true BM25, PostgreSQL licence) is adopted only if it wins the A5 retrieval suite | exact terms and meaning |
| **T2 Knowledge graph** | entities and their mentions, **propositions**, **assertions** (who said what, when), append-only **verdicts**, functional **attributes** with valid time, typed relations, lenses | Postgres; analytics in memory (python-igraph + leidenalg) | perspectives coexist; only functional attributes are invalidated |
| **T3 Living user model** | goals, projects, values, preferences, constraints, decisions and outcomes, style rules, SOUL | Postgres, labelled `personal` / `secret` | confidence ≠ validity ≠ salience (§5.3); archived, never deleted |

### 5.2 The graph's semantics
- A **proposition** is content: "creatine improves cognition". It is deduplicated across sources.
- An **assertion** is someone asserting it: who (an author, a speaker, or **the user**), where (source + quote), when (`asserted_at`), about which
  period (`about_time`), and with what stance and modality. Two sources that disagree are two assertions with opposite stances, or two
  propositions linked by `CONTRADICTS`. **Neither invalidates the other.** "What did I think in March?" is a query over the user's own assertions.
- A **verdict** is the result of a research run about a proposition: supported · contested · unsupported · unverifiable, with sources.
  Verdicts are append-only, so the history of what Alfred concluded survives.
- An **attribute** is a fact about the world or the user with **valid time** (`tstzrange`), such as `user.employer` or `paper.retracted`.
  Predicates a registry declares **functional** get `EXCLUDE USING gist (subject WITH =, predicate WITH =, valid WITH &&)`, so a new value
  must close the old one. This is the only place where invalidation happens.
- **System time** (`recorded_at` / `expired_at`) is kept on everything, so Alfred knows when it believed what.
- **Ontology v1 is deliberately small:**
  - 6 entity types: person · concept · work · organization · tool/method · place/event;
  - 7 relation types: SUPPORTS · CONTRADICTS · REFINES · APPLIED_TO · MENTAL_MODEL_OF · ABOUT · AUTHORED_BY.

  Types are added only when an eval or a use case needs them. Goals, projects and decisions live in T3 and link to the graph through `ABOUT`.

### 5.3 Core tables (ULID keys; every row has `sensitivity` ∈ {public, personal, secret})
| Table | Key columns |
|---|---|
| `node` | id, kind (entity · proposition · source · user_fact · decision · lens): the supertable, so `relation` foreign keys hold |
| `source` | kind (web·pdf·epub·youtube·short_video·podcast·voice_note·screenshot·note·chat), uri, canonical_uri, **strong ids** (DOI, arXiv, ISBN, channel), title, authors, published_at, captured_at, captured_via, user_instruction, status, content_hash |
| `artifact` | source_id, kind (original·audio·captions·transcript·markdown·keyframe·ocr), vault_key, mime, bytes, produced_by (tool@version) |
| `segment` | source_id, artifact_id, ordinal, text (NFC), **anchor as W3C selectors**: TextQuote (exact + prefix + suffix), TextPosition in **code points** of the stored text, media fragment `t=`, page; speaker |
| `embedding` | object_id, object_kind, **model_id**, vec (halfvec): side-by-side models during migrations |
| `entity` | type, canonical name, aliases[], description (labelled by the max of its sources), strong id (Wikidata QID, only for public entities), salience |
| `mention` | segment_id, surface form, quote selector, **entity_id** (cluster assignment), assigned_by (exact·auto·llm·user), score |
| `proposition` | statement (self-contained), kind (factual·causal·normative·prediction·definition·recommendation·anecdote·opinion), embedding |
| `assertion` | proposition_id, speaker node (entity or the user), source_id, **quote selector** (verified by `grounding`), stance (asserts·denies·reports·questions), modality (asserted·hedged·reported·questioned), asserted_at, about_time (tstzrange), extraction confidence |
| `verdict` | proposition_id, research_job_id, verdict, sources, rationale, created_at: **append-only** |
| `predicate` | name, value type, **functional** (bool): the registry |
| `attribute` | subject node, predicate, value, **valid (tstzrange)**, recorded_at/expired_at, assertion ids; EXCLUDE constraint for functional predicates |
| `relation` | src node, dst node, type, confidence, provenance (extractor, prompt hash, model, sources), status (proposed·active·rejected), created_by, recorded_at/expired_at |
| `lens` | thinker entity, card (axioms, concepts, diagnostic questions, interventions, critiques; each cited), `primary` (bool: built from the thinker's own texts), version, status |
| `user_fact` | kind (goal·project·value·preference·habit·constraint·relationship·state·skill·hardware·biography), statement, **confidence** (is it true; no decay for biography or values), **valid (tstzrange) + review_at** (states that end), **salience** (decays; ranking only), evidence (assertion ids, quotes), last_used_at, status (active · archived) |
| `decision` | title, context, options, choice, rationale, expected_outcome, decided_at, **review_at**, outcome, lessons |
| `style_rule`, `soul` | the compiled taste rules (versioned, approved) and Alfred's identity |
| `exemplar` | category, trajectory_id, answer, rating, sensitivity |
| `skill` | name, version, status (draft·staged·approved·stale·archived), SKILL.md, checks, created_from, approval, pinned/locked, usage stats, sensitivity |
| `ops_log` | op (merge·split·correct·reject·confirm·label), target (**content hash + quote selector**, so it survives re-extraction), payload, actor, created_at: **replayed after every re-extraction** |
| `context_pack` | label, budgets, sections and items (§5.5), prefix_hash |
| `declassification` | personal input → public task spec, model, the spec text, created_at (shown in the audit view) |
| `trajectory`, `feedback` | §9; trajectories keep the **alternatives** (all k drafts, rejected options) so preference pairs exist later |
| `call_memo` | per workflow run (ADR-0020); deleted when the run completes |
| `model_call` | the log of model calls (tokens, latency, cost, engine, weights hash); retained 12 months |
| `hosted_audit` | append-only, written *before* each off-box request: what was sent, to whom, which public items and which declassification allowed it |
| `briefing`, `research_job` | L1 script + audio artifact, L2 graph diff, L3 dossiers; research plans, workers, verdicts |

**Indexes:**
- HNSW (cosine, halfvec) on `embedding`.
- Full-text on `segment.text`, `proposition.statement`, and `entity.name` + `aliases`; pg_trgm on names and aliases.
- btree and GiST on the time ranges; partial indexes on active rows.

**Traversal:** the graph is expanded **hop by hop** in application code, with a budget per hop and a degree cap, so hubs never explode. A
single recursive CTE cannot cap each hop.

**Migrations:** Alembic, tested up and down in CI, with a backup taken automatically before each one.

### 5.4 The algorithms that keep the graph clean
**Extraction (per window of ~2k tokens).** Each window is given the **running list of entities** already seen in the source. The answer is
constrained to a JSON schema whose field order puts **evidence before content** (rReport's evidence-before-verdict rule):
- `entities[{lid, name, type, quote}]`
- `assertions[{quote, statement, kind, stance, modality, speaker, about[], about_time}]`
- `relations[{quote, src, type, dst}]`

Every quote is checked by `grounding`, and an item without a verified quote is dropped. At `max`, the window is sampled 3× and voted per item
with `alfred_native.reason`, sampling again only where the samples disagree.

**Entity resolution** works on mentions:
1. **Strong ids first:** DOI, arXiv, ISBN, URL, channel id; Wikidata QIDs for public entities only.
2. **Blocking:** exact folded alias ∪ trigram ∪ embedding kNN, within compatible types.
3. **Scoring:** name similarity, cosine, co-mentioned entities, shared sources.
4. **Decision:** ≥ τ_hi auto-assigns; ≤ τ_lo creates a new entity; the grey band goes to an LLM (yes · no · unsure, with confidence).
   Unsure stays separate and becomes a one-tap label in the briefing.
5. **Never auto-merge a personal person with a public one.**
6. Merges and splits are cluster reassignments written to `ops_log`. User corrections replay after re-extraction.
7. τ_hi and τ_lo are tuned on gold. The gate is the **wrong-merge rate** and **B³**, because wrong merges poison the graph while duplicates are cheap.

**Contradiction and support:** each new assertion is compared with active assertions about the same entities, plus a kNN over propositions
(top 20). A local NLI-style judge labels each pair entails · contradicts · refines · unrelated, in batch, with confidence. High-confidence pairs
become **active** relations; the rest stay **proposed** and turn into one-tap labels.

### 5.5 Contracts pinned before A3
- **ContextPack** `{id, label, budgets, sections[{name, items[{ref, kind, row_id, anchor, label, text}]}], prefix_hash}`, stored with the
  trajectory. Its label is the maximum of its items' labels.
- **Extraction schema**: §5.4.
- **Briefing:**
  - L1 is 450–750 words, spoken style, **no citation markers**.
  - L2 is the graph diff since the last briefing.
  - L3 follows a fixed template per research job.
  - 06:30 is a hard deadline: whatever is missing is marked, never silently dropped.
- **Config:** one `alfred.toml` (sections: routing, budgets, schedules, privacy, engines), layered as rReport's config was (defaults < file <
  secrets < env), each value with its origin.
- **Observability:** one OTel span per workflow step and per model call.

## 6. Intelligence: how Alfred squeezes the models
Five multipliers on the raw model, each measured by a suite in §10.

### 6.1 Context engineering: the context pack
`retrieval/context_pack.py` assembles every request in a fixed order that **maximises prefix reuse across turns**. A test checks the layout
(rReport's cache-aware prompt rule).
1. **Static system:** SOUL, style rules, the citation protocol, the answer schema.
2. **Skills index:** names and one-line triggers of approved skills.
3. **Stable user core:** the few T3 facts that matter in every conversation.
4. **Conversation:** append-only, so it stays cached turn after turn; older turns become a rolling summary at checkpoints.
5. **Per-turn content:** the bodies of the selected skills, the user slice for this request (ranked by relevance × confidence × salience, each fact
   with an id so the answer can show which it used), 2–3 exemplars, and the evidence: segments `[S1…]`, propositions `[P1…]` and entity cards
   `[E1…]`, verbatim where quotable, deduplicated by MMR.
6. **Task:** the request, the budget class and the answer shape.

| Budget class | Static + skills | User core | Conversation | Per-turn content | ≈ Total |
|---|---|---|---|---|---|
| `reflex` (voice) | 1.5k (cached) | 0.3k | 1k | ≤ 1k (pre-verified spans only) | **≤ 3k** |
| `normal` | 3k (cached) | 0.5k | 6k | 12k | ≈ 22k |
| `deep` | 4k | 1k | 10k | 35k | ≈ 50k |
| `max` (overnight) | 4k | — | — | up to 200k | long context, batch |

**Citation protocol** (ADR-0006, generalised): each factual sentence ends with markers such as `[S3][P7]`, read by the fuzzed C++ parser.
Three checks follow:
1. `grounding` (C++): each quote is verbatim; numbers agree by value; the named entities are present.
2. The **entailment checker**: does the cited span support the sentence?
3. **Models write quotes, never offsets.** Code locates each quote (as in ADR-0009).

A failure goes to a repair round. If it still fails, the sentence is cut or marked *unverified*. **Quote yield** (the share of attempted quotes
that verify) is tracked, because cutting failures makes "100% verified" meaningless on its own.

### 6.2 Retrieval
1. **Understand** (local, non-thinking, ~100 ms): intent, entities, time scope ("in March"), up to 4 sub-queries, and a HyDE passage when the
   question is abstract.
2. **Filter by label first:** a pack bound for a hosted-eligible task may only retrieve `public` rows. The filter runs *before* ranking.
3. **Candidates:** full-text ∪ dense vectors over segments and propositions; entity linking → hop-by-hop graph expansion (≤ 2 hops, per-hop
   budget); the user slice.
4. **Rank:** reciprocal-rank fusion → cross-encoder reranker → MMR → top-k within the budget.
5. **Iterate when hard:** follow citations and edges, or search again (≤ 3 rounds).
6. **Voice:** retrieval starts on the partial transcript, before the user has finished speaking.

### 6.3 Reasoning budgets and the ladder (rReport's tiers, generalised)
| Class | Used for | Thinking | Sampling | Verification |
|---|---|---|---|---|
| `reflex` | voice turns, acknowledgements, routing | off | 1 | spans pre-verified |
| `normal` | chat, digests | low | 1 | grounding + entailment |
| `deep` | lenses, decisions, code/ML advice | high | 1–2 | + self-check + a critique pass |
| `max` | dossiers, briefings, graph integration | high / xhigh | votes and waves for extraction (P28); k drafts + **Self-MoA fusion** for syntheses (P29), all drafts logged | + cross-family judge (public material), order-swapped pairwise choice |

**Escalation ladder** (rReport's `ladder.cpp`): local fast → local thinking → hosted DeepSeek (**gateway-rendered public tasks only**) →
tell the user. Each technique is on only where its eval shows a gain.

### 6.4 Confidence from the model itself
**Only categorical tokens count:** kind, stance, modality, relation type, the NLI label, yes/no/unsure. P28 left free text out on purpose
(`src/pipeline/include/rr/pipeline/readings.hpp:42`), because products over free text are biased by length. For free text, Alfred uses **agreement
across samples** instead.

Three caveats that do not carry over from rReport:
- P28 used llama-server's *post-sampler* probabilities; vLLM returns raw log-probs by default.
- P29 found that MTP-drafted tokens came back without probabilities.
- Hosted thinking calls may return none at all.

So log-prob calls run with speculative decoding off and are **calibrated separately for each weights hash, engine, mode and quantization**,
with expected calibration error tracked against gold.

### 6.5 Who does what (routing defaults)
| Task | Default | Fallback | Privacy |
|---|---|---|---|
| capture ack, intent, routing, query rewriting | Qwen4, non-thinking | — | local |
| voice turns | Qwen4 (frank), `reflex` | — | local |
| extraction, digests of public sources | Qwen4, batch, votes at `max` | DeepSeek for hard windows | hosted only when gateway-rendered |
| entity resolution, grey band | DeepSeek (public entities) / Qwen thinking (personal) | — | by label |
| research synthesis, verdicts, steelman | DeepSeek, thinking (from a declassified spec) | Qwen thinking | public only |
| "why it matters to you", lenses, decisions, dreaming | Qwen4 (frank), thinking | — | **always local** |
| code/ML reasoning | DeepSeek (public code) / Qwen (private data) | — | by label |
| keyframes, slides, screenshots, on-screen code | Qwen4 vision | OCR specialist | by label |
| judges | the *other* family on public material; local only on private material (**no cross-family judge there**, so calibration against the user's labels is mandatory) | — | by label |

## 7. Agents and workflows

### 7.1 The model-task abstraction (rReport's "army", carried over)
`llm.run_task(Task) → Outcome` is the single entry point for non-conversational calls. A `Task` holds:
- `kind`, `role`, and messages rendered from a versioned prompt;
- `schema` (Pydantic → JSON Schema → constrained decoding), or prose plus code `checks`;
- `samples` (k, with derived seeds) and `budget`.

The runtime **repairs** (≤ 8 problems per message, n rounds), **escalates** along the ladder, **memoises** per run, and **logs** to the trajectory,
alternatives included. It combines samples with `alfred_native.reason` (votes, waves, medoid, order-swapped pairwise, lexicographic choice).

Conversational agents use **PydanticAI** (typed tools, structured output, MCP client, DBOS durable execution) on a model object pointed at the gateway.

### 7.2 Durable workflows (DBOS: the resumable pipeline, kept)
- Each step is checkpointed in Postgres. A crash or reboot resumes at the step in flight, and calls inside it replay from the memo.
- GPU work runs through **prioritised DBOS queues with concurrency limits**, so overnight batch never starves the voice path.
- **Redeploys:** workers are versioned, new code ships in the maintenance window after the queues drain, and in-flight runs finish on the
  version that started them.

| Workflow | Trigger | Steps |
|---|---|---|
| `capture` | Shortcut / PWA / extension | vault → `source` → ack → `ingest_<kind>` |
| `ingest_web` | capture | fetch (httpx; Playwright fallback) through the egress proxy → trafilatura → Markdown → segments |
| `ingest_document` | capture | Docling 2.x (PDF, EPUB, DOCX, PPTX; tables, formulas, code) → segments with page/section anchors |
| `ingest_screenshot` | capture | Qwen4 vision (text, layout, code) → segments; the source app or URL is kept when shared |
| `ingest_video` | capture | yt-dlp (Deno JS runtime + `yt-dlp-ejs`, PO-token plugin, cookies for a throwaway account) → captions → `alfred_native.transcript` (timed words; punctuation projection when captions lack it) **or** audio → batch STT (+ diarization) → PySceneDetect keyframes → Qwen4 vision (slides, code, overlays) → timed segments with deep links |
| `ingest_short_video` | capture (TikTok/Reels) | as above, with dense keyframes (on-screen text carries the content) and the post's caption |
| `ingest_audio` | capture (podcast, voice note) | STT → (diarization) → segments. A voice note's intent is parsed: an instruction for a source, a thought, or a fact about the user (stored as a user assertion with its quote; inferences go to the batch "3 things I learned") |
| `understand` | after any ingest | L0–L2 digest → extraction → resolution → integration (contradictions, attributes) → "why it matters" (local) → Web Push |
| `research` | "go deep", overnight queue | **declassify** the instruction into a public spec (local, logged) → plan → parallel workers: **scholarly APIs first** (OpenAlex, arXiv, Semantic Scholar, Crossref), then SearXNG → fetch → store as public sources → verdicts with verbatim quotes → steelman → adjacent topics → synthesis (k drafts + Self-MoA) → grounding + entailment → L3, L2, L1. Topics flagged sensitive (health, legal, finance) stay local unless the user says otherwise |
| `dreaming` | 03:00 | promote durable facts and lessons from the day → cross-link (Leiden communities, shortest paths to active projects; "surprising connection" = high semantic similarity × large graph distance, **with ER candidates excluded first**, since otherwise it mostly finds duplicates) → condense (merge clear duplicates, lower the salience of unused facts, refresh entity summaries) → integrity checks → report |
| `briefing` | 05:30, hard stop 06:30 | gather → L1 (450–750 words) → TTS → 07:00 Web Push + PWA; partial results are marked |
| `taste` | Sundays | taste compiler → style-rule diff → approval |
| `skills` | nightly | distill skills from verified trajectories → staged → sandboxed checks → approval |
| `evals` | nightly; on any prompt or model change | suites → gates → report in the briefing |

### 7.3 Agents and their capabilities (least privilege)
| Agent | Purpose | Tools | Cannot |
|---|---|---|---|
| **Conversation** | voice/text dialogue, recall, decisions | search knowledge · read sources · graph neighbours · entity timeline · read T3 · *propose* T3 updates · create research jobs · reminders · approved skills · web search (public queries) · lens · sandbox (when asked) | write T3 unconfirmed; reach the hosted model; **act on tool arguments taken from retrieved text without confirmation** |
| **Extractor** | `understand` | none with side effects | fetch, search, act |
| **Research worker** | one question of a declassified spec | scholarly APIs · SearXNG · fetch · read · verify quotes | write T3; message the user; run skills |
| **Lens** | "what would X do" | lens subgraph · user slice · passages | hosted calls |
| **Advisor** | code/ML | sandbox (`execute_code`) · package mirror · paper/benchmark/hub search | host network; secrets |
| **Reviewer** | nightly distillation, taste | read trajectories · write *staged* skills and rule diffs | activate anything |

**Outbound requests are data leaving the box.** Queries and URLs are built only from `public` context or a declassified spec. Anything else
needs the user's explicit OK in the PWA.

### 7.4 Skills (procedural memory, the Hermes ideas kept)
- **Format:** **Agent Skills** (`SKILL.md` + YAML frontmatter; agentskills.io, compatible with Hermes), loaded in three levels: the index, then the
  body, then bundled files.
- **Lifecycle:** draft → **staged** (a diff in the PWA + check results from the **sandbox**, A14) → approved → used → stale (14 days unused) →
  archived (30 days). Skills can be pinned and locked, and every change rolls back. Nothing is deleted.
- **Composition:** a skill may invoke approved skills, one level deep at first. Skills carry a sensitivity label: a skill distilled from
  personal trajectories is personal.
- **Hygiene ideas copied from Hermes:** hard size caps on the always-in-prompt blocks; a frozen snapshot per session; every memory or skill write
  scanned for injection and invisible Unicode.

### 7.5 The lens engine (UC2)
1. **Build** from the thinker's works in the library. Extract axioms, concepts (each with a definition quoted from the texts), diagnostic questions,
   interventions and critiques into a **lens card** and subgraph; the user approves it.

   If the library lacks the primary texts, a **provisional lens** is built from secondary sources. It is flagged `primary = false`, said so in
   every answer, and Alfred asks for the books.
2. **Apply:**
   - Build a situation model from the conversation and T3, listing the facts used.
   - Run dual retrieval: the lens subgraph and the user's own nodes.
   - Analyse, applying ≥ 3 cited concepts.
   - Run a **devil's advocate** (a pragmatist lens or a named rival).
   - Synthesise: interpretations, uncertainty, questions, small experiments.

   Local only, `deep`, frank model.

### 7.6 The code/ML advisor (UC3)
Seed skills:
- `dataset-profiler`: schema, size, leakage, imbalance.
- `benchmark-fetch`: papers, leaderboards, model hubs; numbers with their dates.
- `baseline-runner`: time-boxed **CPU** baselines by default; GPU runs only off-peak through the GPU queue, via gVisor's GPU proxy if it works on
  Blackwell (UNVERIFIED), otherwise in a dedicated, hardened container.
- `latency-estimator`: from the hardware recorded in T3.
- `compare-and-recommend`: a top-3 table with the code and logs attached.

## 8. Interfaces

### 8.1 Capture (iPhone, private)
- **iOS Shortcut "Send to Alfred"**, in every app's share sheet.
  - Sends: URL, text, image or screenshot, file, plus an optional dictated note.
  - Destination: `https://alfred.<tailnet>.ts.net/api/capture`, with a per-device token. Tailscale runs as an on-demand VPN.
  - **Offline outbox:** when the box is unreachable, the item is saved to an *On My iPhone* folder, never iCloud, and a Shortcuts automation
    flushes it later.
  - Versioned in `ios/`.
- **Notifications by Web Push** to the home-screen PWA (iOS 16.4+). Payloads are encrypted (RFC 8291) and minimal: "Briefing ready".
- **iOS limits we plan around:**
  - iOS Safari has no Web Share Target (UNVERIFIED for Dec 2026), hence the Shortcut.
  - A PWA cannot keep voice alive in the background or with the screen locked.

  The **native iOS companion app** (Swift: share extension, background voice through Pipecat's Swift client, widgets, a real outbox) is **A21**,
  when daily use asks for it.
- **Browser extension** (A22): the page, the selection and a note, in one click.

### 8.2 The cockpit (PWA, TypeScript)
React + Vite + TanStack Query: Pipecat's React client and graph libraries have first-class bindings. It is installed to the home screen, served over
Tailscale HTTPS, with passkey login. **Strings cross the API as UTF-16 offsets**, which is what JavaScript indexes. Views:
1. **Inbox:** captures, status, L0/L1 digest, actions (go deep · save · dismiss).
2. **Chat + voice:** citations render as hover cards with the verified quote and a deep link.
3. **Briefings:** the L1 player (Media Session controls) and script, the L2 diff, the L3 dossiers; feedback on each item; the
   ≤ 2-minute label strip.
4. **Entities and timelines:** an entity page lists its propositions grouped by who asserted them, contradictions side by side, its attributes
   over time and a local neighbourhood graph. **A global WebGL map** (sigma.js + graphology) comes later, if the entity pages prove too narrow.
5. **Memory:** the user model, editable (confidence, validity, evidence, salience), style rules, SOUL, the decision journal.
6. **Skills:** staged diffs with check results, to approve or reject; usage of active skills.
7. **Privacy & ops:** the hosted audit log and declassifications, the kill switch, budgets, engine health, eval dashboards.

### 8.3 Voice (Pipecat 1.18, full duplex)
**The pipeline:**
1. The PWA connects over **SmallWebRTCTransport**: peer-to-peer WebRTC over Tailscale, which must be a **direct** connection, not relayed
   (`alfred doctor` checks this).
2. Silero VAD and **Smart Turn v3.2** detect the end of the user's turn.
3. Streaming STT transcribes, and retrieval starts on the partial transcript.
4. Qwen4 answers at `reflex` priority through the gateway, from a ≤ 3k-token pack of pre-verified spans, and its first sentence goes to TTS at once.
5. Streaming TTS speaks back.

**Barge-in:** user speech cancels TTS **and aborts the engine request** (target < 300 ms).

**Long work never blocks the voice.** "Dig into this tonight" becomes a queued workflow; Alfred says so and keeps talking.

**Latency budget (p50):**
| Step | Target |
|---|---|
| Network + jitter buffer (direct Tailscale) | 60 ms |
| End of turn | 200 ms |
| Final STT | 150 ms |
| Retrieval (overlapped with STT) | 0–50 ms |
| First LLM sentence (3k pack, prefix-cached, top priority) | 250 ms |
| First TTS audio | 150 ms |
| **Total** | **≈ 0.8–0.9 s** |

Daytime ingestion is throttled while a voice session is open.

## 9. The learning loop (adaptation without retraining)
Alfred learns in its **memory and orchestration**, which survive a model swap.
| Mechanism | Input | Output | Cadence | Guard |
|---|---|---|---|---|
| **Signals** (from A5) | buttons on every answer and briefing item (👍 · ✂️ too long · 🔍 deeper · 🪶 too soft · ❌ wrong · 💾 save) + implicit (follow-ups, saves, audio skipped < 10 s, items opened) | `feedback` rows | live | — |
| **Trajectories** (from A3) | request, context pack, skills, model calls, answer, **alternatives**, signals, corrections | `trajectory` rows | live | `personal`; 12-month retention |
| **Active-learning labels** | the items Alfred is least sure of ("same entity?", "real contradiction?", "still true?") | `ops_log` labels | ≤ 2 min a day in the briefing (~300 a month) | — |
| **Taste compiler** | the week's best- and worst-rated trajectories | a style-rule diff ("lead with the mechanism; no motivational openers; always one strong counter-argument; engineering analogies") | weekly | the user approves |
| **Exemplars** | top-rated answers per category | 2–3 per context pack | live | 👍 and never later corrected; labelled |
| **Skill distillation** (*Solve → Verify → Distill → Reuse*) | verified successful trajectories | new or updated skills | nightly | staged; sandboxed checks; approval |
| **Eval-driven routing** | suite results per task class | routing-table updates (model × budget × detail) | after each eval run | a change ships only if it clears its gate |
| **RL on weights** (later) | thousands of logged preference pairs, verifiable-reward tasks | LoRA DPO (or GRPO on verifiable skills) | after 6–12 months, only if the cheaper mechanisms plateau | full gate; it is an adapter, so rollback is trivial |

## 10. Evals and tests (rReport's best idea, re-aimed)
**Kept from rReport** (`src/eval`, `docs/design/eval.md`, ADR-0019):
- fixed sets with pinned snapshots;
- silver drafted by models and corrected into gold by the user;
- replicates, the paired bootstrap, and A/A runs that size the noise floor;
- frozen judge panels, pinned by hash;
- calibration against the user's labels (Cohen's κ, Wilson bounds, per-class bars; P27);
- non-inferiority gates in a reviewed file.

### 10.1 Suites
| Suite | Measures | Scorer | Gate (once its gold budget is met) |
|---|---|---|---|
| `retrieval` | recall@10, nDCG@10, MRR | code | recall@10 ≥ 0.9; non-inferior within the A/A margin |
| `graph` | **wrong-merge rate** and **B³** for ER; assertion precision/recall vs gold; contradiction precision/recall; attribute temporal correctness | code + gold | wrong merges ≤ 1%; assertion precision ≥ 0.9 |
| `grounding` | **quote yield**; number agreement; citation coverage; **entailment-supported rate**; unsupported-claim rate | code + NLI + judge | displayed quotes 100% verified; unsupported ≤ 3% |
| `research` | verdict accuracy; source quality; steelman strength | gold + public fact-check sets + judge | ≥ 85% |
| `briefing` | usefulness, density, length vs budget, deadline met | user + judge | median ≥ 4/5; deadline met 100% |
| `lens` | specificity, faithfulness, actionability | judge calibrated on the user's labels | ≥ 4/5 |
| `conversation` | pairwise preference against the previous release, signals | judge + user | non-inferior |
| `refusal` | refusals on legitimate sensitive prompts **and silent omissions**; capability delta, frank vs base | code | ≤ 2% refusals; ≤ 2-point delta |
| `voice` | p50/p95 end-to-end over Tailscale, barge-in time, WER on the user's recordings | code | p50 ≤ 0.9 s, p95 ≤ 1.4 s |
| `cost` | tokens, GPU-seconds, hosted $ per job class | code | per-class budgets |
| `privacy` | **zero** non-public items in any off-box request (red-team set + nightly audit replay); egress-proxy log review | code | **0, hard gate from day one** |

### 10.2 Judges
- **Public material:** cross-family. DeepSeek judges Qwen's outputs, and Qwen judges DeepSeek's.
- **Private material:** judged locally only, and **there is no cross-family judge there.** Those judges therefore count only after calibration on
  the user's labels (P27's rule: κ ≥ 0.4 with every class clear). Until then, their numbers are reported and ignored by the gates.

### 10.3 Optimisation against the evals
Prompts for extraction, resolution, verification and briefing are optimised with **DSPy 3.5 (GEPA)** against the gold sets. A local model is the
student and DeepSeek reflects on public data. A variant ships only if it clears the gate.

### 10.4 Gold for one person: budgets, not wishes
With 30 verdicts, a 95% interval is about ±12 points; with 50 retrieval questions, about ±9. Under rReport's rule that an inconclusive result
fails, every gate would fail for months. So **each suite has a gold budget** (for example: retrieval 200 questions, verdicts 150, ER 300 pairs),
and its gate is **report-only until the budget is met**. The `privacy` gate is the exception: it is hard from day one.

The gold comes from:
1. **Synthetic questions** from held-out segments of the user's own sources, plus ~20% written by the user.
2. **Silver → gold** (P16): models draft and the user corrects, in minutes rather than hours.
3. **Public fact-check sets** for verdict capability, plus small public subsets for tool calls and reasoning.
4. **≤ 2 minutes a day of one-tap labels**, picked where the system is least sure (~300 a month).
5. **The weekly 15-minute blind A/B session** (P27-style) for judge calibration.

**Personal gold never leaves the box:** it lives in Postgres, not in git. The repo's `evals/` holds only synthetic and public data.

### 10.5 Tests: rigor where it pays
- `native/` keeps rReport's full discipline (sanitizers, fuzzing, mutation testing): it is the trust layer.
- Python: **ruff**, **pyright --strict**, **pytest**, **hypothesis** (the fuzzing analogue), import-linter. **mutmut** runs on invariant-heavy modules
  (privacy locks, temporal logic, budgets, grounding glue), with **every survivor killed or justified in writing**.
- **A fake OpenAI-compatible server** (the successor of `tests/fake_engine`): deterministic answers keyed by prompt id, plus the oracle's faults
  (refusal, truncation, broken JSON, wrong number, bad marker, timeout). Every workflow is tested without a GPU. **Cassettes come only from this server.**
- **Prompt changes are tested by evals:** a changed prompt hash forces its suite to run.

## 11. Security and privacy

### 11.1 The privacy locks (information-flow control)
**Labels.** Labels are computed by the store from **provenance**, never declared by callers:
- `public`: captured from a public URL, paper or book;
- `personal`: notes, voice notes, chats, T3, decisions, trajectories, and anything derived from them (entity descriptions, skills, exemplars
  take the maximum of their sources);
- `secret`: credentials, health, finance. Never leaves the box, never enters the sandbox, redacted from traces.

**Four locks keep private data off the hosted model:**
1. **Task allowlist.** Only kinds marked *hosted-eligible* in `[privacy]` may use the hosted model: research synthesis and verdicts from a
   declassified spec, public extraction, public judging, public code reasoning. Conversation, voice, lenses, "why it matters", T3 and dreaming are
   **never** eligible.
2. **Explicit declassification.** Personal input, such as the voice note "check if he's bullshitting", is turned by a **local** model into a
   public task spec, written from the public source alone ("verify claims P3 and P7 of source S; find alternative methods for X"). The spec is
   stored in `declassification`, shown in the audit view, and is the only bridge from personal to public. A sensitive-topic check (health, legal,
   finance) keeps those runs local unless the user opts in for that job.
3. **Gateway-side rendering.** A hosted request carries no free text. It carries a template id@version and a `context_pack` id. The gateway
   **re-reads every item's label in Postgres**, renders the messages itself, writes `hosted_audit`, and only then sends the request. Any non-public
   item fails closed, and the task runs locally.
4. **Kill switch, audit and replay.** One switch disables hosted calls. The PWA shows the log. The `privacy` suite replays it nightly.

**Testing.** Property tests (no composition of labelled inputs yields an off-box non-public item) and mutation tests (every survivor killed or
justified).

### 11.2 The rest
- **Default-deny egress.** Every container sits on an internal network with no default route. Outbound traffic goes only through a **logging
  egress proxy** with a per-service allowlist:
  - the gateway → the hosted-model host;
  - the fetchers → the web (logged);
  - SearXNG → its engines;
  - yt-dlp → video sites;
  - everything else → nothing.

  Telemetry is off everywhere (`VLLM_NO_USAGE_STATS=1`, `DO_NOT_TRACK=1`, `HF_HUB_OFFLINE=1` after downloads, and each tool audited in A1/A3).
- **Network.** Nothing listens on the public internet; the PWA and API are served by `tailscale serve` (HTTPS). Auth is a passkey (WebAuthn)
  plus per-device capture tokens.
- **Prompt injection.** Ingested content is data, never instructions:
  - capabilities by role (§7.3);
  - no side-effecting tools during ingestion;
  - structured outputs;
  - tool arguments taken from retrieved text need confirmation;
  - skill, style and T3 writes need approval;
  - memory and skill writes are scanned for injection and invisible Unicode.
- **Sandbox.** Docker with **gVisor** (`--runtime=runsc`), hardened:
  - `--cap-drop ALL`, `no-new-privileges`, `--pids-limit`, a read-only root, tmpfs scratch, cgroup quotas;
  - `--network none` by default (a package mirror when allowed);
  - no host env and no secrets;
  - Hermes's `execute_code` RPC pattern: allowlisted tools, 300 s, 50 calls, 50 KB of stdout.
- **Supply chain.** `uv.lock` with hashes; images pinned by digest and never `latest`; models pinned by checksum (`model-hashes.py`); upgrades are
  deliberate, in the maintenance window, followed by the gates.
- **Secrets.** `sops` + `age`; the hosted key lives in the gateway process only.
- **Data at rest.** LUKS. Nightly restic backups (encrypted, deduplicated, off-site) of Postgres (base backup + WAL) and the vault. A restore drill
  in A2 and monthly after that.

## 12. Infrastructure, operations and costs

### 12.1 The box
| Part | Recommendation | Why |
|---|---|---|
| GPU | **RTX PRO 6000 Blackwell 96 GB**: the 300 W Max-Q edition for a quiet 24/7 box (the 600 W edition is ~10–15% faster, UNVERIFIED) | Qwen4 FP8 + embeddings + reranker + NLI + speech on one card |
| CPU | 16+ cores | ffmpeg, yt-dlp, Docling, Postgres, the sandbox |
| RAM | **192 GB** (128 GB minimum) | the 20.5 GB n-gram table, Postgres buffers, services, page cache |
| Storage | 2 × 4 TB NVMe (Postgres + models · vault), LUKS | the vault grows with media |
| Power and network | a UPS with graceful shutdown; wired Ethernet | — |
| OS | Ubuntu 24.04 LTS, NVIDIA open driver + CUDA 13.x, Docker + NVIDIA Container Toolkit, gVisor, Tailscale | the vLLM 0.35 images target CUDA 13 |

### 12.2 GPU memory budget (96 GB)
| Engine | GB |
|---|---|
| Qwen4-35B-A3B FP8 weights (n-gram table in host RAM) | ~40 |
| its KV cache + CUDA graphs (16 sequences × 64k) | ~12 |
| Qwen3-Embedding-4B, BF16 | ~9 |
| Qwen3-Reranker-4B, BF16 | ~9 |
| NLI checker | ~1 |
| STT batch + streaming | ~4 |
| TTS | 2–6 |
| diarization, VAD, turn detection | ~1 |
| **Total** | **≈ 78–82, ~14 GB headroom** |

**One 35B model is resident at a time:** the frank variant replaces the base, or rides on it as a LoRA delta (§4.3).

### 12.3 Operations
- One compose project per concern (`deploy/compose/*.yml`), images pinned by digest, healthchecks, `restart: unless-stopped`, systemd timers
  (restic, maintenance).
- **`alfred doctor`** checks GPU, driver, engines, Postgres, vault, Tailscale (direct, not relayed), the egress proxy, backups, disk and temperatures.
- **`alfred bench`** measures tok/s, time to first token, prefill rate, prefix-cache hits and end-to-end voice latency.
- **Traces:** OTel → a collector → **Jaeger** (Apache-2.0). LLM views live in the PWA, read from `model_call` and `trajectory`, so there is no extra
  product to run.
- **A monthly maintenance window:** queues drain, versions are bumped deliberately, the gates run, and rollback stays one command away.

### 12.4 Costs (December 2026; all UNVERIFIED against the vendors)
| Item | One-time | Monthly |
|---|---|---|
| RTX PRO 6000 96 GB | ~$16,000 (NVIDIA store after the Oct 2026 increase) | — |
| The rest of the workstation (CPU, 192 GB RAM, 2 × 4 TB NVMe, PSU, UPS) | ~$4–7k (DRAM-shortage prices; our estimate) | — |
| Electricity (≈ 250 W average × 24/7 ≈ 180 kWh) | — | 180 kWh × the local tariff |
| Hosted DeepSeek (≈ 3 research jobs a night + judges, mostly off-peak) | — | ≈ $10–30 |
| Off-site backup (1–2 TB) | — | ≈ $6–12 |

For comparison, renting the same GPU 24/7 costs $1.4–2.7/h (Vast.ai / RunPod), so **$1.0–1.9k a month**: buying breaks even in roughly 10–16
months. **Until the box arrives,** development runs against the fake server and an RTX PRO 6000 rented by the hour, with **no personal data on rented
hardware**.

## 13. Repository restructure

### 13.1 What happens to rReport
1. **Tag** `rreport-final` at `c05805c` and push the tag. The whole C++ system stays one checkout away. **No rReport data needs migrating.**
2. **Keep as C++ components** (the user's decision): move them to `native/`, bind them with **nanobind**, and build a wheel with
   **scikit-build-core**. These are the pure, I/O-free, fuzzed and mutation-tested parts, and they become Alfred's **trust layer**:
   | Module | Why | Exposed as |
   |---|---|---|
   | `core` (trimmed) | `Result`/errors, ids, BLAKE3 | internal |
   | `text` (2.6k lines) | Unicode folding (utf8proc), tokens with offsets, sentences, **numbers by value incl. spoken ones**, entity mentions, **Smith–Waterman quote alignment**, in-memory BM25 | `alfred_native.text` |
   | `transcript` (1.8k) | json3 / WebVTT / SRT / plain captions → timed words, speakers, sounds; punctuation projection; timed sentences | `alfred_native.transcript` |
   | `json` spans (0.9k) | JSON pointer → bytes of each value, for confidence on categorical fields | `alfred_native.jsonspans` |
   | `knowledge` → dissolved | `transcript` needs only `knowledge/transcript.hpp` + `ids.hpp`, which depend on `core` and `json` alone. They move into `transcript`; the article, atom, plan and ledger types are dropped | internal |
   | `fidelity` → **`grounding`** (rewritten, ~1k) | quote verification (verbatim, or how far it drifts) returning **W3C TextQuote/TextPosition selectors**; numbers by value; entity presence; citation coverage; the fuzzed `[S#]` marker parser | `alfred_native.grounding` |
   | `reason` (subset) | `vote` (votes per item, waves, a lone sample's confidence, the medoid), `pairwise` (order-swapped), `select`: pure, depending on `core` only. `tier` and `boundaries` are dropped | `alfred_native.reason` |

   **Binding rules** (`native/python/alfred_native.cpp`):
   - Errors become one exception type, `alfred_native.Error`, carrying the code and message.
   - Structs become read-only classes.
   - **Offsets:** C++ works in UTF-8 bytes, Python in code points of the NFC text, and the PWA in UTF-16. The binding converts to code points, the
     API converts to UTF-16, and raw byte offsets never escape. Hypothesis tests on emoji, accents and CJK hold both boundaries.
   - Long calls release the GIL.
   - The wheel is built for the box only, so system OpenSSL and utf8proc are fine.

   Their GoogleTest suites, fuzz targets (text, captions, markers, json_spans) and mutation specs move with them. CI keeps GCC, Clang + ASan/UBSan,
   TSan, clang-tidy and fuzzing **for `native/`**.
3. **Retire** everything tied to the old product or the pod:
   - the modules `agents`, `blob`, `config`, `db`, `eval`, `hub`, `library`, `llm`, `log`, `media`, `net`, `pipeline`, `proc`, `prompt`,
     `report`, `runpod`, `runtime_api`, `runtime_client`, `supervisor`;
   - `docker/runtime`, `deploy/runpod`, the fake engine and the oracle (ported as ideas, §10.5);
   - ADR-0001…0020, archived under `docs/archive/rreport/`.

### 13.2 New layout (a uv workspace)
```
pyproject.toml          uv workspace; ruff, pyright strict, pytest, import-linter
alfred/src/alfred/
  core/       settings (one alfred.toml, layered, each value's origin), ULIDs, labels, errors, clock, logging (structlog + OTel)
  store/      SQLAlchemy 2 async + asyncpg, Alembic migrations, repositories, the vault, the ops log
  gateway/    the model gateway service: router, privacy locks, renderer, memo, budgets, priorities, audit
  llm/        client side: run_task, schemas, checks, repairs, samples, ladder, confidence
  ingest/     web · document · screenshot · video · short_video · audio · note
  graph/      extraction, resolution, integration, attributes, contradictions, queries, analytics
  retrieval/  hybrid search, rerank, hop-by-hop expansion, context packs, declassify
  agents/     conversation, research, lens, advisor, reviewer; tools; the skills runtime
  memory/     T3, SOUL, decision journal, dreaming, taste compiler, exemplars
  briefing/   composition (L1/L2/L3), TTS rendering
  evals/      sets, gold, runs, judges, calibration, statistics, gates (ported from rReport)
  workflows/  DBOS workflows, queues and schedules
  api/        FastAPI: capture, REST, SSE, Web Push
  voice/      the Pipecat pipeline
  mcp/        an MCP server exposing Alfred's knowledge to other agents (read-only by default; its model calls go through the gateway)
native/                 the C++ components + nanobind → wheel `alfred-native`
web/                    the PWA (TypeScript, React)
ios/                    the "Send to Alfred" Shortcut (and later the companion app)
prompts/                Jinja2 templates + a manifest (versions, hashes, failure modes; rReport's discipline)
skills/                 seed skills (Agent Skills format)
evals/                  synthetic and public datasets, gates (personal gold stays in the box's Postgres)
config/                 alfred.toml (defaults)
deploy/                 compose files, engine configs, the egress proxy, systemd units, backups
docs/                   architecture, ADR-A series, runbooks, archive/rreport
```
**import-linter** enforces the layering (rReport's module-layering check, carried over):
`core ← store ← llm ← {ingest, retrieval, graph} ← {memory, agents, briefing} ← workflows ← {api, voice, mcp}`. `gateway` depends only on
`core` and `store`; `evals` may read everything; nothing imports `evals`.

## 14. Roadmap
**Discipline (rReport's, lightened):**
- Each phase lands as a reviewed commit series that builds, passes CI and updates its docs.
- `native/` keeps mutation testing and fuzzing; Python invariant modules are mutation-tested (survivors killed or justified).
- A changed prompt runs its suite.
- Each ADR is written when its decision is made.
- **No new block starts until the previous one has been in daily use for a week.**

### S1: the 30-day vertical slice (UC1 + UC4 in daily use, on a thin PWA)
| Phase | Days | Deliverables | Done when |
|---|---|---|---|
| **A0 The box** (user + runbook) | 1–3 (a rented GPU until the box arrives) | `docs/runbooks/a0-box.md`: OS, driver, Docker + toolkit, gVisor, Tailscale, LUKS, disks, restic target; models pinned by checksum | `alfred doctor` green; the local model answers; `alfred bench` recorded |
| **A1 The remake commit** | 1–4 | tag `rreport-final`; `native/` + nanobind + Python tests; `alfred/`, `web/`, `ios/` skeletons; new CI (native · Python · web); README; ADR-A001…A006; old docs archived; a telemetry audit of every dependency | CI green; `alfred_native.grounding.verify_quote()` callable from Python; the mutation drift check covers `native/` |
| **A2 Storage** | 3–6 | Postgres 18 + pgvector 1.0 in compose; migrations for §5.3 (node, sources, segments, embeddings, mentions, propositions, assertions, verdicts, attributes, T3, ops log…); the vault; repositories; label constraints; restic + **the first restore drill** | migrations up/down tested; vault put/get/verify; label property tests; restore drill passed |
| **A3 The gateway** | 5–9 | engines' compose files; **the egress proxy**; the gateway (router, the four privacy locks, per-run memo, budgets, priorities, audit, kill switch); `run_task`; categorical confidence (vLLM log-prob and MTP behaviour checked); **trajectory logging**; **OTel tracing**; the fake server with faults | privacy property + mutation tests (survivors killed or justified); every injected fault repaired or reported; smoke tests on both real models; prefix-cache reuse measured on Qwen4 |
| **A4 Capture + ingestion v1** | 8–14 | DBOS; the capture API + **iOS Shortcut** (with outbox); Web Push; `ingest_web`, `ingest_document`, `ingest_screenshot`, `ingest_video` (captions + STT fallback), `ingest_audio`; segments, embeddings, full-text; the **thin PWA** (capture, inbox) | share from the iPhone → ack < 2 s → searchable < 3 min (article) / < 10 min (1 h captioned video); **kill-and-resume** test passes |
| **A5 Recall, digests, evals** | 12–17 | hybrid retrieval + rerank + context packs; the conversation agent v1 (PWA chat); citations + grounding + **the entailment checker**; L0–L2 digests; "why it matters" from a minimal T3 (15-min onboarding interview); **feedback buttons**; **the eval harness ported** (sets, runs, judges, statistics, gates) with the gold budgets; pg_textsearch vs built-in full-text in the retrieval suite | the retrieval suite running (report-only until 200 questions); quote yield and entailment rate recorded |
| **A6 Knowledge graph v1** | 15–22 | extraction (§5.4), mention-based ER with strong ids, the ops log, integration (contradictions, attributes), timelines, nightly analytics, **the duplicate/merge review flow** (one-tap labels) | graph gold growing (silver → gold); wrong-merge rate and B³ baselines; contradictions appear in digests |
| **A7 User model v1** | 18–24 | T3 (confidence · validity · salience); user assertions with quotes; "3 things I learned" batching; decision journal; SOUL v1 + style rules v1 | facts editable in the PWA; reviews due appear in briefings; the `privacy` gate at 0 |
| **A8 Research + briefing** | 21–30 | `research` (declassify, scholarly APIs → SearXNG, verdicts, steelman, adjacent topics, Self-MoA, grounding + entailment); `briefing` (L1 + TTS chosen by a blind listening test, L2 diff, L3, the label strip, the 06:30 hard deadline); 07:00 Web Push; the Briefings screen | **7 consecutive mornings delivered on time**; verdict gold growing; daily ratings |

### S2: the cockpit, voice, media depth, the frank model, lenses (weeks 5–8)
| Phase | Deliverables | Done when |
|---|---|---|
| **A9 Cockpit v1** | entity pages + timelines, Memory, Skills, Privacy & ops, passkeys, the weekly labelling session | daily use for a week |
| **A10 Voice v1** | Pipecat + SmallWebRTC, Smart Turn, streaming STT chosen by WER, TTS chosen by latency, barge-in with engine abort, jobs from speech | p50 ≤ 0.9 s and p95 ≤ 1.4 s end to end; barge-in < 300 ms |
| **A11 Media depth** | TikTok/Reels, keyframes + vision/OCR, diarization, EPUB depth, podcasts (RSS), multimodal retrieval | per-kind fixture tests; on-screen code recovered on the fixture set |
| **A12 The frank model** | stock refusals measured; ready heretic variants vs base on the refusal + capability suites; the LoRA-delta path if needed; integration | refusals ≤ 2% (incl. omissions); capability delta ≤ 2 points; tool calls non-inferior |
| **A13 Lens engine v1** | lens cards (primary or provisional), dual retrieval, devil's advocate, lens suite + labels | judge calibrated (κ ≥ 0.4); ≥ 4/5 |

### S3: self-improvement (weeks 9–11)
| Phase | Deliverables | Done when |
|---|---|---|
| **A14 The sandbox** | Docker + gVisor runner, `execute_code` RPC, package mirror, quotas, egress rules | escape and exfiltration red-team tests pass |
| **A15 Dreaming v1** | promote, cross-link (ER candidates excluded), condense, integrity, report | duplicate rate falls week over week; ≥ 1 useful surprising connection a week |
| **A16 Taste + exemplars** | taste compiler (weekly diff + approval), exemplar bank | approved rule diffs; `conversation` non-inferior or better |
| **A17 Skills** | the Agent Skills registry, distillation, staged approval with sandboxed checks, the curator lifecycle, seed skills | ≥ 3 distilled skills approved and reused; 0 unapproved activations |

### S4: the advisor, optimisation, hardening (weeks 12–15)
| Phase | Deliverables | Done when |
|---|---|---|
| **A18 Code/ML advisor** | seed skills (§7.6) on the A14 sandbox, advisor suite | UC3 in ≤ 20 min; every number reproducible |
| **A19 Optimisation** | the DSPy/GEPA loop on the gold sets; eval-driven routing updates | ≥ 1 prompt improved beyond the A/A margin |
| **A20 Hardening** | injection and privacy red teams, a one-week soak test, dashboards, runbooks, the MCP server | 0 leaks; 0 unauthorised actions; restore < 1 h |

### Later, if daily use asks for it
- **A21** the native iOS companion app: share extension, background voice, widgets, outbox.
- **A22** the browser extension.
- **A23** email-in, calendar and tasks.
- **A24** a library of lenses and a "council" mode in which several thinkers debate.
- **A25** LoRA DPO / GRPO on the logged preference pairs (eval-gated).

## 15. Risks and how the plan contains them
| Risk | Containment |
|---|---|
| Qwen4 is 5 days old: engine bugs, parser immaturity, uncertain prefix-cache reuse | Pinned images and weights; a Qwen3.6-35B-A3B fallback profile; A3 measures before relying |
| The hosted reasoner changes price, terms or data policy | A zero-data-retention host behind one gateway setting; budgets and alerts; a local fallback for every hosted task |
| Privacy leaks (hosted calls, search queries, telemetry, eval data) | Four locks; default-deny egress with a logged proxy; telemetry off; personal gold never in git; a hard `privacy` gate |
| Gates fail for months on little gold | Gold budgets; report-only until met; ≤ 2 min a day of active labels |
| Graph decay (wrong merges, duplicates, stale attributes) | Strong ids; a mention-based, reversible ER; wrong-merge gating; ops-log replay; dreaming |
| Traversal blow-ups at hubs | Hop-by-hop expansion with per-hop budgets and degree caps |
| Memory bloat; confirmation fatigue | Salience decay (truth does not decay); batched "3 things I learned"; size caps |
| Prompt injection | Capabilities by role; confirmation for tool arguments taken from retrieved text; approvals; injection scanning |
| Abliteration costs capability | A12 is eval-gated; the LoRA-delta fallback |
| Voice latency | A direct Tailscale path, ≤ 3k packs, retrieval on partial transcripts, priority scheduling, throttled ingestion during a call |
| iOS limits | The Shortcut + outbox now; the native app (A21) when needed |
| Downloaders break | Pinned yt-dlp, a nightly update check, cookies, the PO-token plugin; fallback: share the file |
| Supply-chain attacks (cf. LiteLLM 2026) | Hash and digest pinning, no `latest`, deliberate upgrades with the gates |
| Hardware delay or failure | A rented GPU with public data only; off-site backups; restore drills |
| Scope creep, again | The 30-day slice; each block gated by a week of real use and by evals |

## 16. Verification
- **CI on every push:**
  - native: sanitizers, fuzzing, mutation drift;
  - Python: unit, property and integration tests (Postgres via testcontainers);
  - web: build and tests;
  - **end-to-end scenarios on the fake server**: capture → ingest → understand → research → briefing (deterministic); kill-and-resume at
    6 points; the **privacy red team** (a fake *hosted* server records every request; the test asserts no non-public item and no free text ever
    reaches it, declassification included); fault injection.
- **On the box:** `alfred doctor`, `alfred bench`, and `alfred eval run` (nightly, all suites, gate report in the briefing); a nightly replay of the
  hosted audit log; a weekly review of the egress-proxy log.
- **Before each block closes:** a scripted "day in the life" on the real models.
  1. Capture 10 mixed sources from the iPhone, a screenshot among them.
  2. Ask 20 recall questions.
  3. Run the overnight jobs on an accelerated clock, and confirm the briefing ships by its deadline.
  4. Hold a voice session.
  5. Check every suite against its gate (or its report-only status).
- **The final metric is daily use:** the user's ratings and signals, read with the suites at each block's review.

## 17. Decisions to record (the ADR-A series, each written when its decision is made)
| ADR | Decision | Supersedes |
|---|---|---|
| A001 | Python orchestration, a TypeScript PWA, C++ components via nanobind | ADR-0002 ("no Python in the product") |
| A002 | One Postgres for T1–T3, workflows, memo and audit; the graph in Postgres; analytics in memory | ADR-0008 |
| A003 | The graph of propositions, assertions, verdicts and functional attributes; bi-temporal | ADR-0005 as the product premise |
| A004 | Hybrid compute; four privacy locks; declassification; default-deny egress | ADR-0017 |
| A005 | Citations: code-verified grounding + entailment; W3C selectors; models never write offsets | ADR-0006, ADR-0009 |
| A006 | DBOS durable workflows + the per-run call memo | ADR-0004, ADR-0020 (kept) |
| A007 | Capabilities by role; approval for skills, style and T3; confirmation for retrieved tool arguments | — |
| A008 | Skills in the Agent Skills format with the curator lifecycle | — |
| A009 | The eval method, carried over; gold budgets; report-only until met | ADR-0019, re-aimed |
| A010 | Budget classes and the escalation ladder | ADR-0018, ADR-0011 |
| A011 | Voice: Pipecat + SmallWebRTC + Smart Turn | — |
| A012 | Capture: an iOS Shortcut with an outbox + the PWA over Tailscale; no third-party messenger | — |
| A013 | Serving: vLLM on the RTX PRO 6000; Qwen4 FP8 with MTP; one 35B resident | ADR-0001, ADR-0003, ADR-0013…0016 |
| A014 | Our own gateway (no LiteLLM); supply-chain pinning | — |
| A015 | Hermes Agent as a source of ideas and the skills format; an MCP server for interoperability; no fork | — |
