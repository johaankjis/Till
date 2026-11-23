# 25. Milestone 5A static glasses design system

Integration branch: `milestone-5a/glasses-design-system`. User-approved M4 base: `feadd3922d6e73cd8e797c46cecae9437180185e`. Shared handoff: `306590e286281fb35db4d3d990dc6a78eca12381`. Reviewed code reference: `58600a3f284348ed0c73b0bb60232956d530d984`; subsequent final documentation SHA is recorded in the manager handback. Evidence date: 2026-11-23.

At the M5A integration SHA, the supplied design v1.0 was preserved verbatim and implemented as a static presentation layer (the current [design system](23-glasses-design-system.md) is updated to v1.1 for M5B) with [handoff reconciliations](24-milestone-5a-handoff.md). Backend/probes/locks/manifest are unchanged. M4 and Fable's exact review revision remain at the base SHA. No Fable, additional worker, push, deployment, main merge, credential access, paid API call, wallet action or system installation was performed in M5A.

## Worker provenance

- Actual provider/model, verified in T3 completed runtime metadata: `antigravity / gemini-4-neon`.
- Worktree: `/home/node/.t3/worktrees/Till/t3-8bb0e5bc`.
- Worker branch: `t3/milestone-5a-glasses-renderer`.
- Clean worker base: `306590e286281fb35db4d3d990dc6a78eca12381`, with exact M4 ancestor verified.
- Worker source commit: `d79da2bfdbeb2ab4896ff476fa8257d513fc7bc6`.
- Accepted cherry-pick: `743531577ce056df9b4efb4fefcd436df075d722`.
- Manager renderer/expiry corrections: `58600a3f284348ed0c73b0bb60232956d530d984`.
- Thread: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Ad7080e86-c082-419d-ae69-3ea5291c1128%3Adelegate-task%3A74b38f2b-b968-478b-9bd0-e47e0c7ba7a4>

## Implemented presentation

`lens-view-model.ts` formats pure state into status/primary/footer content, consumed by the native SDK renderer and illustrative browser mirror. SDK 0.0.16 validates three stable native containers inside 576x288:

| Region | ID | x/y | width/height | Event capture |
|---|---:|---|---|---:|
| Status | 1 | 24/24 | 528/40 | 0 |
| Primary | 2 | 24/94 | 528/64 | 1 |
| Footer | 3 | 24/194 | 528/60 | 0 |

Normal content uses one short line per region; explicit multiline variants retain full exact amounts, identities and collision-safe references. These are proposed geometry/line budgets, not proof of native glyph fit. ASCII is the default; no custom font/alignment/image/brightness API is assumed. Browser font sizes/colors are explicitly illustrative, not firmware or optical parity. Optional animations, pulses, progress bars and icon effects remain disabled pending native validation.

Screens cover IDLE, LISTENING/processing, CONFIRM, WAITING, shortage/other PROBLEM, PAID and OFFLINE. Mode markers distinguish mock/testnet/unknown and simulated/live speech. A simulated recording never shows a live-mic-active indicator. Shortages show exact remaining and paid/requested amounts without claiming a remainder message was delivered. Confirmation is blocked for ambiguous/unrenderable identity, and native confirmation taps wait until every proposal region has been delivered successfully. Long valid handles remain complete in stacked layouts; native clipping/legibility still needs the Mac check.

The renderer uses one serialized update drain, region diffs and last-success bookkeeping. Partial transcripts coalesce to <=2/s and countdown changes to <=1/s; important transitions bypass cadence. Failed writes have bounded scheduled retries. Exit/disposal cancels queued/timed writes, and no later writes are issued after root double-tap. The SDK exposes no cancellation for an already issued bridge request, so completion timing for that request remains a native verification point. Four-second PAID display and reconnect-no-replay remain. Long/unknown payloads do not authorize payment; the authenticated backend remains settlement authority.

Existing WAITING tap still prepares another draft with a separate confirmation; no persisted order is created by that first tap. Problem dismissal/navigation and selected full order identity remain available. Underpaid views prioritize the selected order and restore shortages on reconnect. Countdown display no longer reports expiry during the last fractional second, and an elapsed deadline replaces shortage instructions even while waiting for the next backend snapshot. This is presentation only; backend expiry/allocation rules are unchanged.

## Prior shortage discrepancy and manager corrections

The earlier Mac observation (browser shortage while native stayed WAITING) has no native logs/captures in this workspace. **No specific historical native root cause is confirmed.** Inspection found prior renderer hazards: optimistic success bookkeeping, ignored false/rejected SDK updates and concurrent writes that could leave stale native content. The new renderer addresses these through mock-tested serialization and last-success tracking. Redundant problem-screen countdown emissions and underpaid selection/reconnect drift are also corrected.

Manager review reproduced four additional renderer failures in focused tests before correcting them:

1. A failed write followed by a return to already committed content left a resolved drain promise occupying the single-flight slot, preventing later updates.
2. A newer partial arriving during an in-flight write bypassed the entry-point rate limiter; cadence is now checked inside the drain too.
3. A confirmation tap could reach the flow while the native lens still displayed the previous state; it is now gated on complete successful delivery of the current proposal.
4. Queued/later writes could continue after double-tap with an in-flight request; exit now permanently stops that controller's render queue.

A fifth focused test covers fractional-second expiry and shortage-to-expired presentation. These tests use actual SDK serialization over a mocked native transport, not native LVGL/BLE or optical evidence. Existing payment/voice/backend contracts and the unrelated Fable findings were not changed.

## Verification

Manager checks after integration:

| Check | Result / scope |
|---|---|
| Backend `pytest -q` | 528 passed plus 87 subtests; existing M4 suite, unchanged backend |
| Both localhost integration flags + frontend tests | 73 passed across 10 files: 56 previous plus 12 worker and 5 manager tests; actual localhost HTTP/WS, external services/SDK mocked |
| Default frontend suite | 71 unit/mock tests; 2 localhost integration tests opt-in |
| Frontend typecheck | Passed |
| Production build and local Even package | Passed; SDK 0.0.16, companion floor 2.2.10, zero packaging warnings |
| Dependency/manifest/probe changes | None |
| Native/browser visual captures of M5A | Not executed here; pending Mac |

One existing Starlette TestClient/httpx deprecation warning remains. The worker corrected a test-only expired wall-clock session by injecting a deterministic clock; presentation expectations changed while existing safety assertions were retained. Focused tests cover SDK geometry/capture count, exact nano extrema and large totals, long identities, overpayment, collision references, underpayment navigation/reconnect, false/rejected/delayed transport, cadence, confirmation visibility and teardown. This does not establish native clipping, readability, physical inputs or BLE performance.

## Mac sync without pushing

The manager handback supplies a local Git bundle containing this milestone relative to the existing M4 base. Download/copy it to the Mac. No M5A branch was pushed, so a normal pull cannot retrieve these commits.

On the Mac, in your existing Till checkout, first inspect `git status --short`. Preserve any local edits; do not reset/overwrite them. Ensure M4 history exists (the already-pushed M4 branch can be fetched). Then import the bundle:

```sh
git fetch origin milestone-4/live-testnet-readiness
git bundle verify /absolute/path/till-milestone-5a.bundle
git fetch /absolute/path/till-milestone-5a.bundle refs/heads/milestone-5a/glasses-design-system:refs/heads/milestone-5a/glasses-design-system
git switch milestone-5a/glasses-design-system
git rev-parse HEAD
```

Compare HEAD with the exact integration SHA in the manager handback. If a different local branch already has that name, stop and reconcile; no force/reset is needed. Use your existing backend environment and locked Node packages. Node 22.23.4 is user-reported from the earlier Mac run; M5A itself was checked here on Node 24.22.2/npm 11.19.1. If dependencies are absent, use the existing locked setup/runbook, not package upgrades.

Terminal 1 (from `backend/`):

```sh
export TILL_MODE=mock TON_NETWORK=testnet
export DATABASE_PATH="$PWD/till.db"
export PUBLIC_BASE_URL=http://127.0.0.1:8000
export ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
export TILL_RECEIVER_ADDRESS= TILL_RECEIVER_OWNED=false TILL_POLL_INTERVAL=0.5
.venv/bin/python -m app.cli provision
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Keep the displayed one-use pairing code private. Preserve the existing mock database/sidecars; use `app.cli pair` for a fresh code rather than deleting data. These commands intentionally select mock services and never require credentials or funds.

Terminals 2 and 3 (from repository root):

```sh
npm --prefix g2-app run dev
```

```sh
./g2-app/node_modules/.bin/evenhub-simulator http://localhost:5173 --automation-port 9898
```

Native simulator uses `/` without `?preview=1`. Separately open `http://localhost:5173/?preview=1` in the browser for explicitly simulated SDK controls and mock payment submission. Pair both sessions independently using freshly issued codes. Mirror/preview region styling is illustrative. Full codes and operator controls stay in companion; never capture codes/tokens.

## Required Mac visual smoke test

1. Capture native OFFLINE/unpaired, IDLE, LISTENING (simulated speech), CONFIRM, WAITING, underpaid PROBLEM and PAID. Verify region bounds, whitespace, 34px bottom clearance, clipping and legibility. Verify normal one-line and explicit stacked variants; do not infer native typography from CSS.
2. With default 0.5-GRAM @alex draft, native tap prepares; a separate tap confirms only after full rendering. Inspect mock request full code/exact amount. Submit exactly `500000000` nano in the browser demo panel. Native must show stable PAID for four seconds, then IDLE or the relevant active order, with one sale only.
3. Create another 0.5-GRAM order; submit `300000000` nano. While the countdown ticks, native must converge to `0.2 GRAM remaining` with `0.3 / 0.5 paid`. It must not stay WAITING or claim a remainder was sent. Dismiss/scroll and reconnect; shortage must remain recognizable and selected full identity stable. Submit `200000000` nano: verify PAID, receipt edit and total of 2 sales / 1 GRAM for these two sales, assuming no earlier sales today.
4. Verify overpayment footer with a separate order; extras must not inflate daily requested-sales totals. Confirm min/max decimal and long-username stacked cases on native using controlled mock-only fixtures. Unit tests cover these exact values; native fit is still a gate. Never truncate an amount/customer or enable confirmation if it cannot be read unambiguously.
5. Stop/restart the mock backend: native shows OFFLINE/reconnecting, no financial action while offline, then authoritative hydration with no replayed PAID celebration. An elapsed order must show expired/attention rather than a payment remainder instruction.
6. Verify root double-tap requests OS exit mode 1, stops capture/transient drafts and sends no subsequent queued renders. No long-press/menu bindings are added. Physical OS dialog/lifecycle parity remains unverified without hardware/Beta.
7. Record visible latency and bridge-call counts during partial transcripts/countdown/shortage/PAID. Companion preview exposes renderer counters; native automation/log evidence should record actual calls/timing without tokens/audio. No native timing numbers have been measured here.

Optional native test data can be created through the existing engine only in the deliberately mock database, with `require_mock_seller` checked first. A real registered test username or caller-chosen random-looking mock username may be used for layout fixtures; never add fabricated identities to a live database. Numeric, long-identity and collision fixtures must be labelled mock, and should not be counted as live acceptance.

The supplied design's prior Mac success is user-reported evidence for the earlier version. New M5A visuals, bridge load, glyph fit and shortage convergence remain pending this run. Physical G2 optics/input/audio and all previous live payment/provider prerequisites remain open. Optional motion stays deferred until native safety is demonstrated.

Subsequent operator report for M5B: Mac native IDLE/CONFIRM/WAITING/UNDERPAID/OFFLINE rendered successfully, and PAID settlement succeeded. This updates the earlier pending M5A status as user-reported evidence; new M5B coordinates, brightness, outlines, progress and optional motion require their own checks. M5A was subsequently pushed only on explicit user instruction; the original no-push delivery statement above describes that handback.
