# 32. Milestone 6A bounded reliability handoff

Exact user base: `b97d7b341b7e3f22cd2eb1f47f7eeaddc72bbf59` (`milestone-6/live-integration-validation`). Integration branch: `milestone-6a/pre-rehearsal-reliability`. Read [archived review](31-fable-review-archive.md), [M6 plan](30-milestone-6-execution-plan.md), approved docs02/05/06/08/19/21 and current engine/watcher/runtime/voice/Telegram/tests before changes.

One isolated editing worker: Claude Code provider `claudeAgent`, exact model `claude-opus-5-5` verified in T3 catalogue. No substitutes/delegates/additional workers/Fable. Codex owns review, shared docs/tracker, integration and final regression. Worker owns backend runtime/reliability helpers and focused tests; may edit `backend/app/main.py`, `watcher.py`, `telegram.py` or add backend runtime helpers/tests when required. Preserve `orders.py`, `db.py`, `schema.sql`, `payments.py`, public config/voice/API contracts, existing tests, frontend, dependencies/locks and probes unless a necessary boundary is reported to manager first. No credential discovery/read, populated operator databases, external calls, paid API, wallet interaction, tunnel, installs, push/deployment/main merge. Mock/loopback tests only; use locked existing environments without mutation.

## F1 contract boundary

Unsupported/unresolved history MUST continue blocking checkpoint advancement and new charges. No automatic quarantine-as-skip, operator skip command, schema/ledger reclassification, checkpoint reset or normalizer broadening. Missing identity/history discontinuity/uncertain credited value are not harmless. Implement only bounded diagnostics/retry/recovery from the SAME preserved checkpoint when the provider history becomes valid again, with atomicity/dedup/restart tests. Do not label permanently unsupported-record availability solved. If full F1 resolution requires changing approved recovery/payment contracts, STOP that correction and return the exact user decision needed; continue independent authorized fixes only. No contract change is approved here.

## F3 polling/retries

Bounded capped backoff after transient errors, reset after verified successful catch-up, single serialized poller, no extra external chain polls under seller command locks. Keep immediate fail-closed behavior on known unsuccessful poll/invalid history; do not introduce a grace that labels failures healthy or permits charging with unresolved history. Establish conservative freshness/liveness checks that can only make health stricter, with clock-driven tests; document actual thresholds. Preserve public watcher status shape. Commands may consume a fresh healthy state, but unhealthy/stale/busy initial catch-up must block charges. Payment observation/checkpoint and expiry remain authoritative and atomic.

## F4 network waits and concurrency

No external chain/Telegram/voice/socket network await under the shared operation lock. Separate bounded provider I/O, serialized work ownership, engine mutation and committed snapshot delivery. Engine's own lock/transactions still serialize financial changes; never split atomic ledger/checkpoint batch. Do not run overlapping pollers or Telegram notification send/edit races; stale ack must not clear newer pending notification. Public pay/status/readiness/snapshot requests and unrelated clients remain responsive during blocked external services. Failed/slow broadcasts cannot hold shared state locks. Preserve M2 command confirmation/idempotency/ordering and voice discard/stale-generation safety; no artificial order or settlement.

## F5 authentication close semantics

4401 only for actual invalid/revoked/expired authorization. Transient send/handshake timeout/runtime disconnect uses non-auth close code (e.g.1011/1013) so existing frontend reconnects with stored token. Origin rejection remains4403. Verify server semantics and existing frontend auth/transient behavior; no frontend changes required without evidence.

## F6 supervision/shutdown

Background failures must be observed; health cannot stay healthy after task death/staleness. Handle recoverable iteration errors visibly and continue bounded retries, preserve cancellation. Storage/integrity/unknown runtime failure blocks charging rather than claiming success. Graceful shutdown cancels/joins async work and cannot close SQLite while a thread-backed chain poll still accesses it; thread cancellation is not thread termination. Bound real transports, avoid abandoned tasks/threads or broadcast work. Test delayed operations, failure injection and shutdown ordering.

## Acceptance and handback

Keep all528 backend tests and86 frontend tests; add focused deterministic regressions for preserved checkpoint/unsupported restart/recovery; capped retry/reset; single-flight poll/notification; stale/unhealthy block; blocked network concurrency; auth/non-auth close distinction; unexpected task error/liveness and cancellation/shutdown. Never weaken prior assertions to make changed timing pass. Record why any test adaptation is a valid behavior assertion.

Commit owned source/test changes locally with full provenance, clean starting handoff/base ancestry, exact requested/actual provider/model/worktree/branch/source SHA, changed files, actual tests, actual retry/freshness/timeout policy, F1 residual/decision and any concerns. Manager reviews/integrates, updates findings tracker and runs backend/frontend localhost regression/typecheck/build/pack at final integration SHA. No live claim or native visual/mic change.
