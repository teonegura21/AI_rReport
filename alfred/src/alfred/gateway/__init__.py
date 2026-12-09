"""The model gateway, a service of its own.

One OpenAI-compatible endpoint for every model call: the router, the four
privacy locks, the renderer of hosted requests, the per-run memo, budgets,
priorities and the audit log. Imports core and store only, and no layer imports
it: it is reached over HTTP.

Arrives in A3 (docs/roadmap.md).
"""
