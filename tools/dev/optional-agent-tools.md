# Optional development tools

All paths and commands below are relative to the repository root. Standard checkout and validation instructions are in [CONTRIBUTING.md](../../CONTRIBUTING.md). You can use source search and tests without installing any editor integration.

## Code review graph

Upstream: [tirth8205/code-review-graph](https://github.com/tirth8205/code-review-graph).
Repo wiring: `.cursor/mcp.json` → `tools/dev/crg_mcp_serve.py`; install/build via
`bash scripts/setup_code_review_graph.sh` (see `tools/dev/README.md`).

### Key Tools

MCP tool ids in CRG 2.3.x use a `_tool` suffix. Calling the unsuffixed name
(`detect_changes`) returns **Unknown tool** — that looks like a dead MCP setup.

| MCP tool id | When to use |
|------|----------|
| `detect_changes_tool` | Reviewing code changes — risk-scored analysis |
| `get_review_context_tool` | Need source snippets for review — token-efficient |
| `get_impact_radius_tool` | Understanding blast radius of a change |
| `get_affected_flows_tool` | Finding which execution paths are impacted |
| `query_graph_tool` | Tracing callers, callees, imports, tests, dependencies |
| `semantic_search_nodes_tool` | Finding functions/classes by name or keyword |
| `get_architecture_overview_tool` | Understanding high-level codebase structure |
| `list_graph_stats_tool` | Sanity-check graph is non-empty |
| `refactor_tool` | Planning renames, finding dead code |

Verify locally after setup (real stdio MCP calls, not just `status`):

```bash
python3 scripts/verify_code_review_graph.py
```

### Workflow

1. Ensure the graph exists (`python3 -m code_review_graph status` or setup script above).
2. Use `detect_changes_tool` for code review.
3. Use `get_affected_flows_tool` to understand impact.
4. Use `query_graph_tool` with `pattern="tests_for"` to check coverage.

## Cursor Cloud specific instructions

Cloud env resolution order (Cursor docs): **`.cursor/environment.json` in the
repo** → personal dashboard environment → team environment.

This repo commits `.cursor/environment.json` with:

```json
{ "install": "bash .cursor/cloud-install.sh" }
```

That **update/install** script (idempotent) runs on each new agent boot:

1. Ensure **uv**, then `IRONFLOW_SKIP_NATIVE_BUILD=1 uv sync --frozen --group dev` (committed `uv.lock`; puts `.venv/bin` ahead on `PATH`)
2. `npm --prefix frontend ci`
3. `cargo build --manifest-path rust-engine/Cargo.toml`
4. `bash scripts/setup_code_review_graph.sh` (installs CRG via pip/`requirements-agent.txt`, builds `.code-review-graph/`, verifies MCP tool calls)

You do **not** need to hand-edit the Cloud dashboard Install/Update box for CRG
once this file is on the branch the agent checks out (usually after merge to
`main`). A personal dashboard environment created via “Set up agent” is separate
and was how the original snapshot was made; repo `environment.json` overrides it
when present.

After setup, you should not need to reinstall anything to run tests or the app.
Standard commands live in `CONTRIBUTING.md` (checkout, tests, lint, docs) and [Expected Validation](../../AGENTS.md#expected-validation). The root `README.md` is the user-facing landing page.

Non-obvious caveats for this environment:

- **Prefer `uv run …` or the synced `.venv`** for app/test tools (`pytest`, `ruff`, `ty`, `uvicorn`).
  `uv sync --frozen --group dev` is the primary install path. Transitional:
  `pip install -r requirements-ci.txt` still works. The cloud-install script tries to
  symlink `python` → `python3` when missing. There is no conda on Cloud. CRG and
  other agent extras may still use `pip` with `--break-system-packages` into
  `~/.local` — invoke those as modules, e.g. `python3 -m code_review_graph status`.
- **code-review-graph on Cloud:** use the core package only (see
  `requirements-agent.txt`). Do **not** require `code-review-graph[embeddings]`
  here — structural graph tools work without embeddings. Optional GPU/local
  embeddings remain a desktop opt-in (`tools/dev/README.md`, `CRG_MCP_USE_CONDA=1`
  + `CRG_MCP_CONDA_ENV`).
- **Vite dev server binds to IPv6 `localhost` (`::1`) only.** Open the UI at `http://localhost:4173`,
  **not** `http://127.0.0.1:4173` (the latter refuses the connection). The backend API is at
  `http://127.0.0.1:8000`. API calls use `VITE_API_BASE` when set; the Vite dev server proxies `/api`
  and `/health` to that origin (`frontend/src/api.ts`, `frontend/vite.config.ts`). Backend CORS only
  allows the `4173` origins, so run both together.
- **Running the stack:** start the backend with
  `uv run python -m uvicorn python-shim.src.prefect_compat.server:app --host 127.0.0.1 --port 8000`
  (or `python3 -m uvicorn …` when `.venv` is on `PATH`)
  and the UI with `npm --prefix frontend run dev` (or both via `python3 scripts/ironflow_server.py start`).
  Seed demo runs for the UI with `python3 scripts/ui_e2e_seed.py` (needs the backend up). The local
  worker + scheduler run as daemon threads inside the API process (toggle via `IRONFLOW_ENABLE_LOCAL_WORKER`
  / `IRONFLOW_ENABLE_SCHEDULER`).
- **Python lint:** CI runs `uv run ruff check .` and `uv run ty check` (see root `pyproject.toml`). Prefer `uv sync --frozen --group dev` before running locally. File-LOC ratchet: `python scripts/code_metrics.py`. Contributor guide: root `CONTRIBUTING.md`.
- **Persistence is local files** under `data/` (JSONL history + a stdlib-SQLite read model); there is no
  external database/broker to start. `data/` is git-ignored, but `benchmarks/perf_matrix.py run` overwrites
  tracked `docs/perf_matrix_results.json` / `docs/perf_matrix_summary.md` — revert those unless a benchmark
  change is intended.
