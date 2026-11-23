# 33. Milestone 6A reliability results

## Scope and provenance

User base: `b97d7b341b7e3f22cd2eb1f47f7eeaddc72bbf59` on `milestone-6/live-integration-validation`. Local integration branch: `milestone-6a/pre-rehearsal-reliability`. Codex managed review, integration, verification and documentation. Exactly one implementation worker; no further workers or Fable review.

Requested and metadata-verified actual runtime: **Claude Code (`claudeAgent`) / `claude-opus-5-5`**.

Worker: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A4ced256b-fd5c-4ae7-9c68-eead753764c1%3Adelegate-task%3A70f5b6cd-058e-42c2-a455-8dedaa814a0f>

Worktree `/home/node/.t3/worktrees/Till/t3-73bf5d61`; worker reported initial branch `t3/73bf5d61`, T3 metadata subsequently named it `t3/harden-watcher-runtime`. Clean worker handoff base `6415aa4f2078299fcc4dc256a04f8783fee33064` descends from the exact user base. Source commit `80f54eac7b7096228741de6241c575ca66c30b09` was cherry-picked as `62b3655c65362451234cec502a0e0a2c2e00c14f`. Final integration is the local commit containing this report; its full SHA is provided in the manager handback (a commit cannot contain its own hash).

Worker changed runtime, watcher, a new `runtime_supervision.py` helper and focused tests. Manager review added failure classification propagation, final-page stop/deadline checks, late-response rejection and authoritative clock alignment for the payment page, with eight additional regression cases. Existing acceptance assertions remain intact. Engine, schema, normalization, backend wire contracts, STT finalization, frontend, dependencies and preserved probes are unchanged.

## Verified corrections

- **F1, partial:** failed/unsupported history leaves the entire atomic batch and checkpoint untouched. Retrying from the same durable checkpoint after history becomes valid applies all observations exactly once, including after restart. Internal diagnostics/logs explain blocking without adding a public endpoint. Permanently unsupported records still block indefinitely. No skip, quarantine disposition, checkpoint reset, schema change or bypass exists.
- **F3:** one serialized poller; after `k` failed rounds wait `min(interval × 2^k, max(interval, 20s))`; one verified success resets to the configured interval. Health starts `catching_up`, fails immediately on any unsuccessful poll and also fails when the last successful poll is older than `3 × interval + 15s` (22.5s at interval2.5s). No command-triggered chain polls. Failed history never receives a healthy grace period; existing unhealthy-snapshot draft discard behavior remains.
- **F4:** shared operation lock covers synchronous database steps only. Chain, Telegram, voice and socket waits occur outside it. Ledger/checkpoint atomicity remains inside the engine. Telegram work is serialized and coalesced, with one follow-up run for changes arriving during delivery. Confirm waits at most1.5s for delivery, then later completion broadcasts a fresh snapshot. Per-socket ordered sends build snapshots immediately before delivery, with2s send and4s queued-send bounds; separate clients are delivered concurrently. Tests cover blocked chain/Telegram, unrelated reads, stale acknowledgements and no overlapping poll/send work.
- **F5:** invalid/missing/expired/revoked credentials or malformed authentication frames use4401; origin rejection4403; handshake/send timeouts1013; runtime failures1011. Existing frontend reconnect logic retains its session on non-auth failures. Native exit behavior is untouched.
- **F6:** background round failures are observed and retried when recoverable; cancellation propagates. SQLite BUSY/LOCKED are recoverable; other SQLite failures and unknown runtime bugs latch an error until restart. Failures swallowed into watcher summaries are also passed internally to supervision. Dead/stale supervisors cannot leave healthy status. Shutdown requests watcher stop, cancels async supervision/notifications, and waits up to25s for the poll thread before closing SQLite. If the thread is still running, storage stays open and shutdown is reported incomplete.

## Manager review and test correction

The ordinary worker backend run had553 passes and one failure; its554-pass report used a scratchpad clock override. The manager independently reproduced that failure on the untouched handoff. The application engine had an injected08:00 UTC clock, while the payment-page renderer used real wall time after its08:10 expiry. The renderer now accepts an optional internal clock argument and `/pay` passes the same engine clock used for authoritative expiry. Standalone rendering retains its real UTC default. This aligns existing expiry behavior rather than changing the payment contract. The original acceptance test is unchanged, and a new test verifies active then expired links at the injected deadline.

Manager tests additionally cover poll-thread BUSY versus disk/integrity/unknown faults, fatal latching after a later successful poll, stop/deadline during the **last single page** without any batch/checkpoint write, and rejection of a successful transport result returned after its watchdog expires.

## Verification

All checks use locked existing environments, fabricated chain/Telegram/voice evidence and localhost only. No credentials, external service calls, paid API calls, wallet interaction, tunnel, push or deployment.

| Check | Result |
|---|---|
| `backend/.venv/bin/python -m pytest backend/tests -q --tb=short` | 562 passed,87 subtests passed; one existing Starlette/httpx deprecation warning; normal clock, no override |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | 10 files,86 tests passed |
| `npm --prefix g2-app run typecheck` | Passed |
| `npm --prefix g2-app run pack` (includes typecheck/build) | Passed; package built locally |
| `npm --prefix probes/stt test` | 27 offline tests passed |
| `python3 -m unittest -v` in `probes/ton` | 6 offline tests passed |

The manager reruns the complete verification at the final committed integration SHA. These results establish offline regression behavior, not live provider reliability or native motion acceptance.

## Remaining limits and decisions

1. **F1 contract decision is required before full recovery work.** A permanently unsupported record cannot be bypassed under the approved contract. Candidate next work is a separately reviewed durable, audited non-credit disposition limited to explicitly verified safe record types, or an operator-reviewed recovery design. Unknown incoming value, missing identity and continuity gaps must still block. Neither design nor its implementation is approved by this milestone.
2. **F2 and F7–F12 remain as tracked in docs30.** In particular, receiver deployment/real history compatibility, Telegram retry/idempotency and onboarding responses, live voice behavior, pairing availability and draft TTL are not solved here. F11 expiry allocation remains intentional.
3. The45s poll budget is checked between pages, during normalization and just before atomic commit. It does not forcibly pre-empt an in-flight OS call or a database commit already started. The chain watchdog defaults to twice the per-operation timeout and shuts down an available connection socket, rejecting late successful results. DNS resolution and response-owned sockets can outlive this watchdog; this is not proof of a universal hard transport deadline. The25s shutdown join may therefore leave the engine open, and process exit may wait for an outstanding executor thread. Never close or reset storage under it.
4. Telegram retains10s per-operation transport timeouts without a total deadline. Cancellation ends async waiting, but cannot forcibly stop the transport thread; that thread performs HTTP work only and cannot later acknowledge into a closed engine. No claim of exactly-once external delivery or universal bounded shutdown.
5. Diagnostics remain internal logs/runtime summary. A new authenticated diagnostics endpoint is deferred. A catch-up that cannot finish inside the poll budget remains blocked and retries the same checkpoint.
6. Operator-reported Mac native simulator validation covers IDLE, CONFIRM, WAITING, UNDERPAID, OFFLINE and successful PAID settlement. Exact validation SHA/captures were not supplied; animation timing is visually unverified. Animations remain OFF by default, physical G2 mic gates disabled, with no new native-verified effects claimed.
7. Live rehearsal still requires a Till-owned public receiver and active/deployed status, customer Telegram/testnet wallet/version and funding, approved HTTPS/WSS route, consented browser audio, direct Deepgram/Anthropic account/model availability and separate authorization for each live action. None was supplied or exercised here.

See [execution plan and findings tracker](30-milestone-6-execution-plan.md), [unchanged historical review](31-fable-review-archive.md) and [approved handoff](32-milestone-6a-handoff.md).
