"""Alfred: a personal cognitive OS.

Alfred captures anything in one tap, understands it in layers, and remembers
it in a temporal knowledge graph of who asserted what. It knows its user,
researches overnight, briefs every morning and talks. It tells the truth:
every factual sentence cites its evidence, and code checks the citations
(alfred_native). The plan is docs/plan.md.

The layers, each importing only those below it (lint-imports holds them to
it, from the contracts in the workspace's pyproject.toml):

    api · voice · mcp            the ways in
    workflows                    the durable workflows
    memory · agents · briefing
    ingest · retrieval · graph
    llm                          model calls, the client side
    store                        Postgres and the vault
    core                         settings, ids, labels, errors, clock, logging

The gateway is a service of its own, on core and store, reached over HTTP.
The evals read everything, and nothing imports them.
"""
