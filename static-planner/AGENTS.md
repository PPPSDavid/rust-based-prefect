# AGENTS — static-planner

Ownership: static graph IR, forecast, analyzable `@flow` body subset.

Read first: root `AGENTS.md`, `COMPATIBILITY.md` (Phase 2), `docs/concepts/dag-and-forecast.md`.

## In scope

- AST extraction for submit/map/wait_for / bounded loops
- Manifest + forecast fields consumed by API/UI

## Validate

```bash
python3 -m pytest static-planner/tests
```

Keep fallback behavior (`fallback_required`, runtime DAG) explicit when narrowing or expanding the analyzable subset.

## Source analysis

Use `analyze_flow_source` for new static work. Keep Python symbol resolution
in the source adapter, framework-neutral facts in core, and JSON projection in
contracts. Add regression cases for uncertainty as well as successful extraction.
Maintain `compile_flow_source`, `compile_and_forecast` and their legacy helpers
for existing runtime callers until a separately tested migration. Keep new
features off that path.
