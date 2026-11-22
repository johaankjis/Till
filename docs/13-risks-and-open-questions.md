# 13. Verification tasks and known limitations

No external capability is confirmed merely because it appears in planning notes or a link. Record source URL, date, observed result and fallback when resolving each task. No automatic provider/model substitutions.

Milestone 1 evidence is tracked in the [integration report](14-integration-validation.md). TON anonymous testnet access, a generic-comment incoming fixture and a two-page continuity window have live evidence; a real Till-coded payment, target-wallet acceptance and durable restart recovery remain unverified. Read each task below at its stated scope rather than treating one probe success as completion of the full integration.

STT protocol/SDK checks have source and offline/mock evidence, with 27 manager-checked probe tests. Real Deepgram transcription/latency remains blocked. Milestone 2 bypassed missing system ensurepip using an isolated uv-seeded environment and validated backend dependencies/tests; no system packages were installed. M3 adds offline voice and mock/loopback-tested vendor adapters. Actual G2 audio/cadence, Deepgram recognition and Claude API account/model/schema access remain unverified; no fallback model/provider was substituted.

Even SDK/template inspection and eight mock-transport tests now have evidence; typecheck/build/pack pass locally. Native simulator execution is blocked by missing GTK/WebKit/ALSA libraries. Real rendering/touch/audio, glyphs, phone-lock behavior and portal acceptance remain unverified. The user approved root double-tap exit plus a contextual action menu, and the full QA text is now directly verified. The former secondary-action row is replaced by the design in Glasses UI; physical/native-menu input validation is still required before implementation. Review reported development-toolchain advisories before production use.

Milestone 2 implements the thin flow with a real local backend/client WebSocket and mock chain/Telegram/SDK transport. Current dev tools are upgraded and revalidated; earlier advisory counts refer to the old lock. See [implementation results](16-milestone-2-results.md) for actual coverage and manual gates. Simulation success does not resolve target-wallet compute/action/settlement support or eligibility questions.

M4 adds explicit live testnet configuration/composition, private credential-file/authorization gates, safe readiness reports and recovery/adapter checks. [M4 results](22-milestone-4-results.md) distinguish combined mock/localhost evidence from pending service/device checks. Browser automation is also blocked here by missing Chromium libraries; no screenshots or visual pass are claimed.

## Organizer verification (before committing to demo rails)

- [ ] Obtain actual DoraHacks and Luma URLs. Confirm 2026 dates, deadline, track app list, judging weights, prizes, team/submission rules and pre-event preparation rules.
- [ ] Confirm Crypto & DeFi projects may use Telegram Bot API.
- [ ] Confirm Tonkeeper testnet satisfies the intended Gram Wallet integration if Gram Wallet has no suitable testnet mode. If rejected, stop and revise the demo contract; do not switch to mainnet.

## Day 1 integration evidence

| Task | Evidence needed / fallback |
|---|---|
| Current TON/Gram terminology and wallet availability | Primary-source naming/units and testnet procedure; avoid rollout/user-count claims |
| Wallet handoff from Telegram | Real phone opens correct testnet receiver, remainder and full comment; QR fallback requires a usable second scanning device |
| Faucet | Verify bot, allocation/rate limits and fees; fund small test amounts ahead |
| Chain reader | Real transfer fixtures for value/comment, success/bounce checks, head/checkpoint continuity and >20 pagination; verified v2 adapter if v3 insufficient |
| SDK/templates | Official URLs, package names, runtime compatibility, audio format, tap/ring events and glyphs |
| STT/parser | Actual service access, model IDs, output validation and latency; explicit approval/configuration for any alternate model/provider |
| WebView/session | HTTPS/WSS auth frames, allowed origins, reconnect, phone lock and foreground/background behavior |
| Hosting | Persistent SQLite disk, single-process execution and WebSocket support; no reliance on ephemeral/free-tier storage |
| Dependencies | Exact runtime/package locks and clean install; pip/venv available; no global-tool dependency |
| Telegram | Verified IDs/membership, request/edit permissions, webhook secret, delivery failures/retries |

## Contracted limitations (not unanswered design questions)

- **Conservative late handling:** processing after expiry is late even when chain time was before expiry. Outages/indexer delay can leave timely funds unallocated. Terminal orders never reopen; no manual allocation/refunds in MVP.
- One locally provisioned immutable testnet receiver; no public seller administration or signing keys.
- Known current usernames required. Amount-only/open-tab assignment and username-less customers are stretch.
- Daily totals count requested amounts first marked paid on the Dubai day. Partial/unmatched funds and extras are excluded; not wallet balance/accounting.
- Lens references are shortened display suffixes; full codes remain permanent identifiers. Extend suffixes on visible collision.
- Snapshots expose current-day terminal/payment-problem history; older immutable evidence stays in SQLite. Unresolved Telegram delivery errors remain visible across days.
- Telegram send/edit can fail or duplicate delivery after a crash; order/draft and ledger deduplication still prevent duplicate sales.
- App alerts/background operation and latency targets are unproven. Show offline/stale/watcher-error states; do not imply an inactive app can alert the seller.
- Missing history or unverifiable transaction acceptance blocks checkpoint advancement and new charges; never silently drop a gap.

## Review gates

Before implementation: approved Milestone 0 contracts govern schema, state transitions, authentication and exact nano conversion. Before demo: resolve integration/eligibility tasks with evidence and exercise failure cases. Stretch features require their own contracts and must not consume the correctness budget.

Manager public-source follow-up verified conditional Android suspension (not automatic audio loss on every lock), direct SDK audio documentation and Deepgram opt-out semantics; see [follow-up evidence](14-integration-validation.md). Read-only npm audit confirms the known G2 dev-toolchain advisories; production-only/STT audit results have no reported advisories, which is not proof of security. No credentials/device/receiver prerequisites have been satisfied by those checks.
