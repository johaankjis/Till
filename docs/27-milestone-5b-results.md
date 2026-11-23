# 27. Milestone 5B visual polish and bounded motion

Integration branch: `milestone-5b/visual-polish-motion`. User base: `milestone-5a/glasses-design-system` at clean `487cadc5eb5224b0d1b80e5342d0c6c1281bca48`. Shared v1.1 handoff: `bd35152ec428a9a995e7391253f50d8be28a04df`. Final code reference: f5fa3a087850b065bc31df40d74b84c63c17fe37; final documentation/integration SHA is recorded in the manager handback. Evidence date: 2026-11-23.

The operator reports successful M5A native Mac IDLE/CONFIRM/WAITING/UNDERPAID/OFFLINE rendering and PAID settlement. Those results establish the prior version's readability, with feedback that spacing was excessive and emphasis too uniform. They do **not** verify the new M5B layout, brightness, card, progress or optional reveal. Physical G2 optics and microphone remain unverified.

## Provenance and scope

- Actual provider/model: `antigravity / gemini-4-argon`, verified through completed T3 runtime metadata.
- Worker worktree/branch: `/home/node/.t3/worktrees/Till/t3-2c13994f`, `t3/compact-native-glasses-ui`.
- Verified clean worker base: `bd35152ec428a9a995e7391253f50d8be28a04df`, with exact M5A user base as ancestor.
- Worker source commit: `93ea90d2c988158783c2f9f088f4165725d57bc1`.
- Accepted integration commit: 01c43a6c629890ce2e560a6edb1a72fb00fe47e3.
- Manager integration correction: f5fa3a087850b065bc31df40d74b84c63c17fe37, preserving last-success style evidence and synchronizing the mock SDK preview's card with accepted host payloads.
- Thread: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A6eb4e555-9163-449d-b00d-710f0ee2a892%3Adelegate-task%3Ac406a61d-530b-4fee-84f4-649823b14d2a>

One isolated editing worker owned `g2-app/` and frontend tests. Codex owned design/specification reconciliation, review and integration. Backend/contracts, dependencies/locks, manifest and preserved M1 probes are unchanged. M5A/M4/Fable review refs remain preserved. No Fable, extra worker, model substitution, push, main merge, deployment, credentials, paid API call, wallet transaction or system installation occurred in this milestone.

## Design v1.1 implementation

The authoritative presentation model includes regions, native styles, progress metadata and optional accent phase. The browser companion shows **requested** styling; the SDK preview represents accepted mock-host payloads. Both derive financial content from the same authenticated state/view model. CSS font sizes/colors remain illustrative, not firmware or optical parity.

| Component | ID | x/y | width/height | Padding | Native brightness | Input capture |
|---|---:|---|---|---:|---:|---:|
| Status | 1 | 32/20 | 512/36 | 0 | 2 | 0 |
| Primary | 2 | 24/68 | 528/88 | 8 | 4 | 1 |
| Footer | 3 | 32/168 | 512/76 | 0 | 2 | 0 |

Canvas remains 576x288. Inter-region gaps are 12 px; footer ends at 244, leaving 44 px bottom clearance. Effective text x32 is the intended alignment; exact firmware border/padding/font metrics still require native inspection. Primary/footer support explicit two-line variants. Exact amounts, customer identity and collision-safe references take priority over decoration.

- **IDLE:** compact `[TILL] | MOCK/TESTNET/MODE?` wordmark, prominent primary charge/speak action, secondary exact daily total.
- **CONFIRM:** primary native outline (`borderWidth=1`, `borderColor=5`, `borderRadius=8`, padding8), exact amount/customer and separate deliberate `Tap to send`. A native tap remains blocked until the complete current proposal and required style transition/fallback are delivered. Long identities are not silently shortened into a confirmable screen.
- **WAITING:** authoritative expiry/countdown and selected full order identity remain. A lightweight eight-cell text bar is included only when the exact countdown/ref fits the footer budget; otherwise omit the bar. No new progress timer or image upload.
- **UNDERPAID:** exact outstanding amount remains dominant; paid/requested values and identity are retained. The optional bar uses exact BigInt floor(received*8/requested), clamped0..8. An almost-paid amount stays below a full bar; PAID still comes only from the backend. Long data/collision references suppress decoration. The dismissed shortage WAITING variant omits the paid bar because both lines carry paid ratio and timing/ref.
- **PAID:** immediate `[OK] PAID` ASCII success stamp, exact amount/customer and completion/extra footer. Existing four-second acknowledgement and reconnect-no-replay remain.
- **LISTENING:** static live/sim label and lightweight activity mark from frontend capture state; simulated speech never claims live mic activity. Native capture/format/backend gates remain off. SDK-open/physical-capture behavior still needs native validation.

## SDK evidence, failure behavior and motion

Pinned SDK 0.0.16 declares brightness `textColor`0..4 on create/rebuild and `TextContainerUpgrade`; actual values2/4 stay within that range. It declares borders/radius/padding on text-container create/rebuild; chosen values pass SDK page validation and wire serialization tests. No custom native font size, alignment, line height, canvas drawing, image sequence or Unicode glyph is assumed. Wider generic-validator ranges do not supersede the documented brightness range.

Border entry/exit uses the existing `rebuildPageContainer` API in the serialized renderer. Stable IDs and exactly one capture survive page rebuilds. Content-only changes continue through per-region upgrades, latest-state convergence, last-success bookkeeping and existing <=2Hz partial / <=1Hz countdown bounds. Default native styling is attempted; controller `enableNativeStyles=false` selects a plain/default-brightness startup.

Styled startup failure retries once with borderWidth0 and omitted textColor. Rebuild unavailability/false/rejection latches **content-only fallback** and suppresses future style requests; critical text continues through normal upgrades without a rebuild loop. A failed rebuild is **not proof that a prior border/brightness was reset**. The renderer retains last-success style telemetry. A previously drawn card can remain until a successful rebuild or relaunch with plain styling. This limitation is explicitly visible in fallback counters/status and must be checked on the Mac.

Manager review reproduced a false plain-style report after a successful card followed by failed removal, and added a regression. The SDK preview previously sampled controller bookkeeping before asynchronous rebuild completion and could lag a card transition until another payment-state event. It now updates card appearance directly from accepted mock-host container properties. Neither correction changes settlement or voice behavior.

The optional PAID accent is implemented but **disabled in the application by default**:

| Setting/event | Exact behavior |
|---|---|
| `enablePaidAccentReveal=false` | Complete static success; no 150 ms timer |
| `reducedMotion=true` | Complete static success even if the option is enabled |
| Explicit enabled test configuration | At t=0 immediate `[OK] PAID`, amount/customer and completion/extra; one footer-only accent at t=150ms |
| Long extra footer | Exact extra remains; accent wraps to a second line if needed |
| Acknowledgement end | t=4000ms from observed settlement, never extended to4150ms |
| Replacement/disconnect/exit/disposal | Cancel pending accent; no stale update |
| Reconnect with already-paid order | Static settled view; no replay |

There is no continuous pulse, flashing, marquee, high-frequency animation or repeated image traffic. Optional motion cannot authorize or delay payment/confirmation. The SDK offers no cancellation for an already issued bridge call, so delayed native rebuild/transport behavior remains a smoke-test gate; queued state converges after the issued call completes.

## Verification

| Check | Manager outcome / scope |
|---|---|
| Backend `pytest -q` | 528 passed, plus 87 subtests; unchanged backend regressions |
| Both integration flags + frontend suite | 80 passed across 10 files: 73 retained M5A +6 worker M5B +1 manager integration regression |
| Default frontend suite | 78 unit/mock tests; two localhost integration tests opt-in |
| Typecheck | Passed |
| Production build / Even packaging | Passed; SDK 0.0.16, companion floor 2.2.10, zero packaging warnings |
| Backend/dependency/manifest/probe diff | Empty against user base |
| New native/browser visual captures | Not performed here; pending Mac |

The backend retains one existing Starlette TestClient/httpx deprecation warning. Localhost tests exercise actual frontend/backend HTTP/WebSocket communication with simulated speech, chain, Telegram and SDK transport. SDK tests inspect real serialization with mocked native host responses, including delayed/failed/superseded rebuilds, fallback, confirmation visibility, progress extrema/omission and reduced-motion/reconnect/teardown. These do not prove native clipping, optics, brightness or timing. No native-performance or vendor-latency figures are claimed.

## Mac sync and smoke procedure

M5B is not pushed. Use the manager-supplied Git bundle after copying/downloading it to the Mac. Preserve local edits and inspect `git status --short`; do not force/reset a conflicting local branch. Ensure the already-pushed M5A prerequisite exists, then:

```sh
git fetch origin milestone-5a/glasses-design-system
git bundle verify /absolute/path/till-milestone-5b.bundle
git fetch /absolute/path/till-milestone-5b.bundle refs/heads/milestone-5b/visual-polish-motion:refs/heads/milestone-5b/visual-polish-motion
git switch milestone-5b/visual-polish-motion
git rev-parse HEAD
```

Compare HEAD with the final manager-reported integration SHA. Keep the existing locked packages/venv; no dependency upgrade is needed. Follow [M5A's terminal procedure](25-milestone-5a-results.md#mac-sync-without-pushing) for backend mock environment/database, Vite 5173 and native simulator `/` (without `?preview=1`). Use browser `?preview=1` only for explicitly simulated SDK controls and mock payment submission. Pair separately with private fresh codes. Never delete the existing database/code registry to reset the demo, and never send funds to the synthetic receiver.

1. **Compact hierarchy:** capture native IDLE/CONFIRM/WAITING/UNDERPAID/PAID/OFFLINE. Confirm text remains readable inside the tighter bounds, expected x32 alignment,12px gaps and44px bottom clearance. Check real 2 vs 4 brightness, native card 1 px / radius 8 and card removal. Browser styling alone is insufficient.
2. **Exact content:** verify minimum nano, maximum 20 GRAM / 19.999999999 GRAM, a 32-character handle, overpayment and collision-extended refs using controlled mock fixtures. No clipped amount/name/action. Decoration must disappear when exact data needs its space. A wrongly clipped proposal must not be treated as acceptable because mock tests passed.
3. **0.5 exact +0.3/0.2 top-up:** record initial daily totals, create/pay one 0.5 order, then create another 0.5 order and submit 300000000 nano. Native must show0.2 remaining,0.3 / 0.5 paid and bucket4 `[####----]` when the bar fits. Top up 200000000 nano: authoritative `[OK] PAID`, mock receipt edit, then correct daily increments of2 sales / 1 GRAM for these two sales. Overpayment is separate and does not inflate sales.
4. **Progress/expiry:** countdown updates at most once per whole second, bar buckets only change from backend timing; invalid/no-space ranges omit the bar. No apparent extension, early expiry or payable shortage after deadline. Dismiss/scroll/reconnect preserve full identity and correct underpaid/paid state.
5. **Rebuild/input races:** enter/leave CONFIRM while updating another order. Tap only after the current exact proposal is delivered; root double-tap must retain OS exit mode1 with capture/queue cleanup. Check zero stale card/WAITING content after OFFLINE/PAID. If fallback occurs, verify text continues, counters show content-only fallback, and last-success style is not falsely reported reset. Native timing/issued-call cancellation behavior remains unverified.
6. **Listening:** browser simulation must say Sim voice, with no live mic mark. For a native LISTENING visual check, use a clearly labelled controlled test configuration with existing `initialInputMode='voice_simulation'`; the standard native build defaults to M2 hardcoded mode. Do not unlock physical microphone gates just to show this screen. Browser-only evidence is not a native listening capture.
7. **Optional reveal:** first validate the static build. A separate controlled frontend test configuration can explicitly set `enablePaidAccentReveal=true` and pass the appropriate `reducedMotion` preference. Confirm immediate success/amount, one 150 ms footer change, unchanged four-second interval and cancellation on disconnect/exit/replacement. Reduced motion and reconnect must remain static. Do not enable it for the demo until this native test is accepted.
8. **Performance:** record native visible update timing and bridge call deltas. One card entry/exit should each add one successful rebuild in the ordinary case; countdown/partial/shortage/PAID should use bounded changed-content updates. Inspect actual logs/counters rather than assuming the entire session has a fixed call count. Redact codes/tokens/private information in captures.

Live payment/provider/manual wallet prerequisites and physical G2 optics/audio remain unchanged. This milestone implements a locally tested presentation candidate; new native visual acceptance is pending.
