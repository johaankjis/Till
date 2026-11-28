# M12 writable paths (docs/88)

| Owner | Branch | Exclusive writable paths |
|---|---|---|
| Backend: claudeAgent / `claude-opus-5-5` | `m12/backend` | `backend/app/` recursively; new `backend/tests/test_m12*.py`; new `backend/tools/` (benchmark only); **and only** the mechanical schema-version/object-list pin edits to existing backend tests authorised in docs/88 §3.A, each listed in the report |
| Frontend: opencode / `openrouter/z-ai/glm-5.3` | `m12/frontend` | `g2-app/src/` recursively (including `types.ts`); `g2-app/index.html`; new `g2-app/tests/m12*.test.ts` |
| Manager: Claude Opus 5.5 | `m12/integration` | `FILE_OWNERSHIP.md`; `docs/` recursively; the external Mac simulator kit `/home/node/artifacts/till-m7b-sim/` |
| Reviewer: antigravity / `gemini-4-argon` | read-only clean worktree | none |

**Protected (no owner in M12):**
- existing tests, except the §3.A pin edits;
- `backend/requirements*`, `g2-app/package*.json`, `vite.config.ts`, `app.json`;
- `deploy/`, `probes/`;
- every merchant/assistant contract module whose wire shape is not changed by docs/88 §2.1.

**Shared interface owners:**
- docs/88 §2.1 (`order_detail.exceptions`): backend owns the serialization; frontend owns the decoding (`types.ts`); the manager owns the written contract.

**Rules:**
- No worker edits another owner's paths, branch or worktree.
- A blocked owner reports the path and the reason, and waits for an explicit sequential handoff.
- The manager audits every commit's added, deleted, renamed and modified files before integration.
