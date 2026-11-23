# 31. Archived Milestone 4.1 Fable review

Historical worker report reproduced below, unedited. Reviewed SHA: `feadd3922d6e73cd8e797c46cecae9437180185e`; this is not a new review of M6. Manager independently verified runtime `claudeAgent / claude-fable-5-2` from completed T3 metadata. Some original availability statements are superseded by operator Mac simulator validation. Recommendations are review proposals, not implemented policy; see [M6 reconciliation](30-milestone-6-execution-plan.md).

Thread: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A3318534b-589d-4875-8666-1ccc069378e9%3Adelegate-task%3A466911a1-12d6-4dba-abf9-5f9057375986>

---

# Till Milestone 4.1 architecture review

**Verdict:** the offline fallback is sound and demo-ready as far as static inspection can tell; the live testnet path is not ready, and four code-level issues (F1–F4) should be fixed before a live rehearsal. I found no Critical finding and no defect in nano arithmetic, ledger deduplication or state-transition atomicity.

## Provenance and checkout

| Item | Value |
|---|---|
| Requested provider / model | Fable (single read-only reviewer) |
| Actual provider / model | Claude Code harness, model ID `claude-fable-5-2`, as stated by my runtime configuration. I could not read T3 metadata, so the manager should verify independently. |
| Thread link | Not accessible from inside this session |
| Worktree | `/home/node/.t3/worktrees/Till/t3-1e529dca` |
| Branch | `t3/1e529dca` at start; T3 relabelled it `t3/fable-architecture-review` during the session. `milestone-4/live-testnet-readiness` points at the same commit. |
| Reviewed SHA | `feadd3922d6e73cd8e797c46cecae9437180185e` |
| Start check | HEAD matched, `git status --porcelain` empty, no `AGENTS.md` or `CLAUDE.md` in the repo |
| End check | HEAD unchanged, zero tracked or untracked changes |

Nothing was run, installed, started or modified; this is static inspection only.

## Coverage limits

- **Read in full:** all of `backend/app/*.py` and `schema.sql` except `live_checks.py`; `g2-app/src` `api.ts`, `config.ts`, `storage.ts`, `money.ts`, `ws-client.ts`; docs 05, 19, 21, 22.
- **Read in part (targeted sections or grep only):** `flow-state.ts`, `main.ts`, `live_checks.py`, docs 02, 08, 13, 14, 16, 20 and `probes/ton/README.md`.
- **Not read:** `sdk-bridge.ts`, `voice-audio.ts`, `probe.ts`, `mock-transport.ts`, `types.ts`, the root and `g2-app` READMEs, the STT probes, and docs 03, 04, 06, 07, 15, 17, 18. Test files were grepped for coverage, not read.
- **Claude parser:** I checked the request shape against the bundled API reference; no live call was made.
- Everything about real Toncenter, Telegram, Deepgram, Tonkeeper and G2 behaviour is unverified. The 528 backend and 56 frontend tests are mock evidence at their stated revision.

## Findings, in priority order

### F1 — One unsupported inbound transaction permanently stops the live watcher
- **Severity:** High
- **Status:** CONFIRMED DEFECT (behaviour is by design and documented, but there is no recovery path).
- **Evidence:**
  - `backend/app/watcher.py:456-466` raises `WatcherError` for any row the normaliser marks `unsupported`, before `process_batch`, so the checkpoint never passes it.
  - `backend/app/payments.py:249-260, 265-270, 296-310, 342-350` marks as unsupported anything that is not a plain text-comment or empty transfer: non-text payloads, token notifications, aborted or bounced records, skipped compute.
  - `backend/app/main.py:347, 357, 378` then refuses every charge with "Watcher unavailable; charge disabled".
  - `docs/21-live-demo-setup.md:48` forbids the only escape (a new database for the same receiver).
  - `backend/tests/test_adapters_watcher.py:594` asserts the block; nothing tests recovery.
- **Impact:** the receiver address is shown to every customer on the pay page. One odd transfer, accidental or deliberate, stops charging for the rest of the demo with no in-policy fix.
- **Minimal remediation:** quarantine instead of block. Treat an unsupported row as non-allocating, count it, surface it as a seller-visible problem, and let the checkpoint advance. That can never credit a payment falsely. Failing that, add an operator command that skips one explicit `(lt, hash)`.
- **Regression tests:**
  - An unsupported row between two valid coded payments leaves both allocated and the checkpoint at head.
  - The quarantined row appears in snapshot problems.
  - No ledger row is allocated from a quarantined record.

### F2 — Receiver wallet state is an undocumented prerequisite that triggers F1
- **Severity:** High
- **Status:** UNVERIFIED CONCERN (depends on real chain and wallet behaviour I could not observe).
- **Evidence:**
  - `backend/app/payments.py:101` always encodes pay links as bounceable (`0x91`).
  - `payments.py:299-300` rejects skipped compute and `:253-256` rejects aborted or bounce records.
  - `probes/ton/README.md:34` already lists "skipped compute (including potentially credited uninitialized wallets)" as unsupported.
  - `payments.py:265-268` checks `bounced is not False` and `value_extra_currencies != {}` before the external-message skip at `:275-279`. If the real API returns `null` there for external messages, any outgoing transfer from the receiver is also unsupported.
  - `docs/21` does not say the receiver must be a deployed wallet.
- **Impact:** with a fresh, never-deployed receiver, the first customer payment would bounce or be credited with skipped compute. Either way the watcher hits F1 and the customer's payment is not recorded.
- **Minimal remediation:** add "receiver must be a deployed wallet; do not send from it during the demo" to `docs/21` §1. Confirm with one authorised read-only `ton-account` check of a deployed wallet's history, including one outgoing record.
- **Regression tests:** fixture rows for an uninitialised-account credit, a bounced bounceable transfer, and an external message with null `bounced`, each asserting the intended disposition after F1.

### F3 — A single failed poll disables charging and discards in-progress drafts
- **Severity:** High for the live demo
- **Status:** CONFIRMED DEFECT for the zero-tolerance logic and missing backoff; the frequency of provider rate-limiting is UNVERIFIED.
- **Evidence:**
  - `backend/app/main.py:85-92`: any poll failure sets the watcher to error immediately.
  - `main.py:151-155`: fixed-interval loop with no backoff, although `docs/05-payment-flow.md:53` promises bounded backoff and `:47` a 2.5 s interval. `backend/app/config.py:79` allows 1.0 s.
  - `main.py:284, 390, 393`: every confirm and cancel triggers an extra poll on top of the periodic one.
  - `backend/app/watcher.py:243-244`: any non-200, including 429, is an error.
  - `g2-app/src/flow-state.ts:1127-1135`: a snapshot with a non-healthy watcher aborts the voice session and drops the draft.
- **Impact:** on a shared anonymous endpoint, one throttled or slow response mid-charge flips the lens to "watcher error", kills the draft and refuses the next charge until a later poll succeeds.
- **Minimal remediation:**
  - Report `error` only after N consecutive failures or when the last success is older than about 15 s.
  - Back off after failures.
  - Stop polling the chain from confirm and cancel; only sync Telegram and broadcast there.
  - Default the live interval to 2.5 s or more and supply a Toncenter key.
- **Regression tests:**
  - One failed poll between two good ones keeps status healthy and the draft intact.
  - N consecutive failures flip to error.
  - Confirm does not call `fetch_page`.
  - The interval grows after a failure.

### F4 — The global operation lock is held across all external network calls
- **Severity:** Medium–High
- **Status:** CONFIRMED DEFECT
- **Evidence:**
  - `backend/app/main.py:148-155` holds `operation_lock` for the whole cycle.
  - `main.py:88` runs the poll under it (10 s timeout per page, up to 100 pages: `watcher.py:203, 393`).
  - `main.py:95` then runs Telegram sync under it, sequentially per order with a 10 s timeout each (`telegram.py:166, 235-246`).
  - The same lock gates the public pay page and order status (`main.py:245, 252`), the webhook (`:225`) and every seller command (`:341`).
  - `listen_start` also waits up to 5 s for the speech connection inside it (`main.py:350`, `voice_connection.py:118`).
- **Impact:** a slow Toncenter or Telegram response freezes the customer's pay page and every lens command for seconds to tens of seconds. The client's 5 s confirm timeout (`flow-state.ts:51`) will fire routinely; the retry is idempotent, so this is a UX and reliability problem, not a double charge.
- **Minimal remediation:** do the network fetch and Telegram calls outside the lock and take it only for engine mutation and broadcast. The engine already serialises itself. At minimum, remove the lock from `GET /orders/{code}` and `/pay/{code}`.
- **Regression tests:**
  - With a chain client that blocks, `/pay/{code}` and `request_snapshot` still answer promptly.
  - With a Telegram transport that blocks, confirm still returns a snapshot.

### F5 — Close code 4401 is used for non-auth failures and makes the client delete its session
- **Severity:** Medium
- **Status:** CONFIRMED DEFECT
- **Evidence:**
  - `backend/app/main.py:80-83` closes with 4401 on a 2 s send timeout or `RuntimeError` during broadcast.
  - `main.py:405-407` closes with 4401 on a handshake timeout.
  - `g2-app/src/ws-client.ts:81, 499-510` treats 4401 as auth rejection and stops reconnecting.
  - `g2-app/src/main.ts:179-180` then clears the stored session.
- **Impact:** a two-second network stall on the phone forces a re-pair, which needs the operator to issue a new code from a terminal mid-demo.
- **Minimal remediation:** use 4401 only when `authenticate` raises. Use 1011 or 1013 for send timeouts so the client reconnects with its existing token.
- **Regression tests:**
  - A broadcast send timeout closes with a non-auth code and the client keeps its session and reconnects.
  - A revoked token still yields 4401.

### F6 — The background cycle task has no exception guard
- **Severity:** Medium
- **Status:** CONFIRMED DEFECT (structural); likelihood of triggering is low.
- **Evidence:**
  - `backend/app/main.py:151-157`: the loop has no try/except.
  - Inside `cycle`, `expire_orders` (`:93`), the fallback handler (`:97-98`) and `broadcast` (`:99`, which catches only four exception types at `:80`) can all raise.
  - `watcher_status` (`:64-65`) would keep reporting the last value.
- **Impact:** one unexpected exception silently ends polling, expiry and notifications while the lens still shows a healthy watcher. Combined with the late-payment rule, payments sent afterwards are recorded only after a restart and then flagged late.
- **Minimal remediation:** wrap the loop body in a catch-all that sets `poll_error = True` and continues. Derive health from "last successful poll within X seconds".
- **Regression tests:**
  - Inject an exception into `expire_orders` once and assert the loop keeps running.
  - Assert status turns to error when polls stop.

### F7 — Failed Telegram notifications are retried every cycle forever
- **Severity:** Medium
- **Status:** CONFIRMED DEFECT for the retry logic; provider throttling is UNVERIFIED.
- **Evidence:**
  - `backend/app/orders.py:900-906` leaves `telegram_sync_pending = 1` with no attempt count or next-attempt time.
  - `backend/app/telegram.py:241-246, 279-281` retries on every cycle.
  - `main.py:96-98` marks all pending orders failed on any sync exception.
  - An edit that succeeded but whose response was lost is retried with identical content (`telegram.py:277`), which I'd expect Telegram to reject as unmodified.
- **Impact:** a customer who blocks the bot, or one lost response, produces a permanent error and a request every poll interval. Under F4 each one also holds the global lock.
- **Minimal remediation:** keep a per-order next-attempt time in memory with exponential backoff and a cap. Treat a "not modified" edit as success.
- **Regression tests:**
  - A transport that always fails is called a bounded number of times across N cycles.
  - An identical-content edit rejection clears pending.

### F8 — The live voice path is likely to fail closed on first contact
- **Severity:** Medium (live voice only; offline voice unaffected)
- **Status:** UNVERIFIED CONCERN (needs the paid provider checks, which are not authorised).
- **Evidence:**
  - `backend/app/stt.py:529-541, 691-692` requires a final result carrying `from_finalize: true` within 3 s or the session fails. The module's own header says that flag is "not guaranteed".
  - The Claude request (`backend/app/charge_parser.py:366-375`) sets `max_tokens` 4096 and no effort level, on models where thinking is on by default. `backend/app/voice_connection.py:169` caps parsing at 8 s regardless of the parser's 15 s timeout.
  - The request shape itself (version header `2026-10-21`, strict tool, `tool_choice` auto with parallel calls disabled, no sampling parameters) matches the current API reference.
- **Impact:** every live utterance could end in "Could not resolve a charge".
- **Minimal remediation:**
  - Accept either the finalize acknowledgement or a final result plus a short quiet period.
  - Set `output_config.effort` to `low` and pick a fast model.
  - Run `app.speech_check` once when authorised.
- **Regression tests:**
  - A mock server that never sends `from_finalize` still yields a proposal after the quiet period.
  - The parser request body includes the effort setting.
- **Recommendation:** for a seven-day deadline, demo with simulated voice text and defer live voice.

### F9 — No Telegram reply after `/start`
- **Severity:** Low–Medium (demo UX)
- **Status:** CONFIRMED DEFECT against the documented contract.
- **Evidence:**
  - `docs/08-api-reference.md:89` specifies instruction replies.
  - `backend/app/telegram.py:343-353` only upserts.
  - `backend/app/main.py:224-227` sends nothing.
- **Impact:** the customer presses Start and sees nothing. A customer without a username is registered but can never be charged and is never told.
- **Minimal remediation:** send one message after `handle_update`: "Registered with <seller>" or "Set a Telegram username to receive requests".
- **Regression tests:** a `/start s_1` update produces exactly one send; a sender without a username gets the guidance text.

### F10 — Unauthenticated callers can burn the active pairing code
- **Severity:** Low
- **Status:** CONFIRMED DEFECT
- **Evidence:** `backend/app/auth.py:49-53` applies one global limit of five attempts per minute, and `:58-63` consumes the active code after five wrong guesses from anyone.
- **Impact:** brute force is infeasible, but anyone hitting the public `/pair` can keep the seller from pairing.
- **Minimal remediation:** defer. If touched, rate-limit per client address and lengthen the code instead of consuming it.
- **Regression test:** five bad attempts from one address do not invalidate a code used from another.

### F11 — Payments processed after expiry are permanently "late"
- **Severity:** Low as code; a known documented limitation.
- **Status:** CONFIRMED (by design).
- **Evidence:** `backend/app/orders.py:662, 745-746`; `docs/05-payment-flow.md:41`.
- **Impact:** only matters when F3, F4 or F6 delay processing. Fixing those shrinks the exposure.
- **Minimal remediation:** none this week beyond disclosure. Do not change the rule.
- **Regression test:** existing coverage is adequate.

### F12 — Charge drafts have no server-side lifetime
- **Severity:** Low
- **Status:** CONFIRMED
- **Evidence:** `backend/app/voice_connection.py:191-198` and `backend/app/main.py:359-370` keep a draft valid for the life of the connection.
- **Impact:** a confirm tap minutes later still creates the order. Membership and username are re-validated at `orders.py:551-558`, so the exposure is small.
- **Minimal remediation:** defer, or reject drafts older than about 60 s.
- **Regression test:** a confirm after the limit returns "Unknown or discarded voice draft".

## Areas reviewed with no defect found

- **Payment correctness:** integer-only nano parsing and formatting on both sides; ledger identity uniqueness; single-transaction batch with checkpoint advance; partial, top-up and overpayment transitions enforced by triggers; idempotent confirm by `draft_id`; terminal orders never reopen.
- **Live safety:** fixed testnet endpoint; synthetic receiver rejected in `testnet-demo`; database and receiver alignment checked before any service call; demo endpoints return 404 in live mode; default app cannot go live from environment alone.
- **Security:** hashed session tokens re-checked on every frame; webhook secret compared in constant time before the body is parsed; private-chat-only onboarding; credential files must be private regular files; payment page output is escaped.
- **Voice:** amount cap, exact username match, currency rejection, explicit confirmation, and draft discard on disconnect or new listen.

## External prerequisites (not code defects)

- Till-owned, deployed testnet receiver: not provided.
- Phone with Telegram and a testnet wallet: unconfirmed.
- Physical G2: unavailable.
- Browser and native simulator: blocked on missing system libraries; a supported desktop is still unverified.
- Bot token, HTTPS tunnel and origins, Toncenter key, Deepgram and Anthropic access: none supplied or authorised.

## Readiness and priorities

**Offline fallback:** ready to demo on the evidence available, subject to visual verification on a supported host. None of F1–F4 or F7 bites in mock mode.

**Live testnet demo:** not ready. It is unproven end to end, and F1–F4 make a first live session fragile even once prerequisites arrive.

**Fix before a live rehearsal:**
1. F1 quarantine, plus the F2 documentation line and one read-only check.
2. F3 failure tolerance and backoff, and no chain poll on confirm or cancel.
3. F4 lock scope, at least for the public pay and status routes.
4. F5 close codes and F6 loop guard; both are small changes.

**Fix if time allows:** F7 and F9.

**Defer:** F8 (demo with simulated voice text), F10, F11, F12.

**Acceptance checks still missing once prerequisites exist:** one real coded payment through to PAID and the in-place receipt; partial plus top-up; restart mid-order; one deliberately odd transfer to prove F1 recovery; a watcher outage of about 30 s during an open order.

No fixes were made; manager or user approval is required before any change.
