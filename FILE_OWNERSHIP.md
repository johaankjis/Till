# M13 writable paths (docs/91)

| Owner | Branch | Exclusive writable paths |
|---|---|---|
| Backend: claudeAgent / `claude-opus-5-5` | `m13/backend` | `backend/app/` recursively; `backend/tools/`; new `backend/tests/test_m13*.py`; new `deploy/m13/`; **sequential handoff (manager decision, 2026-11-28):** `deploy/m6c/nginx.conf`, only the one-line gateway route for `/merchant/*` and `/session/*` (docs/91 B-11) |
| Frontend: opencode / `openrouter/z-ai/glm-5.3` | `m13/frontend` | `g2-app/src/` recursively; `g2-app/index.html`; `g2-app/app.json`; new `g2-app/tests/m13*.test.ts`; new `release/evenhub/` |
| Manager: Claude Opus 5.5 | `m13/integration` | `FILE_OWNERSHIP.md`; `docs/` recursively (incl. `docs/m13-screenshots/`); external packages under `/home/node/artifacts/` |
| Reviewer: antigravity / `gemini-4-argon` | read-only clean worktree | none |

**Protected (no owner in M13):**
- every existing test file;
- `backend/requirements*`, `g2-app/package*.json`, `vite.config.ts`;
- `deploy/m6c/` (except the `nginx.conf` handoff above), `probes/`, root `README.md`.

**Frozen interfaces:** docs/91 §3 (no wire, schema or capability change; schema v7).

**Rules:**
- No worker edits another owner's paths, branch or worktree.
- A blocked owner reports the path and the reason, and waits for an explicit sequential handoff.
- The manager audits every commit's added, deleted, renamed and modified files before integration.
