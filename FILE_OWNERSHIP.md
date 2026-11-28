# M11 writable paths

| Owner | Branch | Exclusive writable paths |
|---|---|---|
| Claude backend | m11/backend | backend/app/ recursively, backend/tests/test_m11*.py |
| OpenCode frontend | m11/frontend | g2-app/src/ recursively, g2-app/index.html, g2-app/tests/m11*.test.ts |
| Codex manager | m11/integration | FILE_OWNERSHIP.md, docs/ recursively, external Mac simulator kit |
| Argon reviewer | isolated integrated revision | None |

Each row grants only changes necessary for docs/84. Existing tests, package manifests, dependencies, deployment files, and other paths are protected. Backend owns server wire serialization, schema, operator CLI, and runtime composition. Frontend owns browser decoding, UI state and native presentation. Codex owns the written wire contract. No branch edits across owners. A blocked owner reports the path and reason and waits for an explicit sequential handoff. Codex audits every commit including additions, deletions and renames before integration.
