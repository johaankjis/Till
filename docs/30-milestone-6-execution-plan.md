# 30. Milestone 6 execution plan and live gates

## Scope and current decision

Planning branch: `milestone-6/live-integration-validation`, from exact M5C base `4231c98111c9ccb8447d72602c9d245f7527112f`. Assessment date:2026-11-23. This is a documentation/reconciliation checkpoint, not completed live integration. No implementation workers launched. No credentials discovered/read, service checks, transfer, paid API call, public exposure, push or deployment occurred. Fable was not run again; its completed historical report was retrieved and archived in [review31](31-fable-review-archive.md).

The user explicitly confirms completed Mac native Even Hub simulator validation. Record it as **operator-reported native simulator evidence**; previously reported states are IDLE, CONFIRM, WAITING, UNDERPAID, OFFLINE and successful PAID settlement. Exact validation SHA/new captures were not supplied, so do not extend that evidence to pixel parity or all latest effects. Animation timing remains visually unverified. Keep Animations OFF for the reliable demonstration until measured. Physical G2 microphone remains disabled; simulator display success does not verify glasses audio or BLE.

Latest operator prerequisites:

| Prerequisite | Latest status | Blocks |
|---|---|---|
| Till-owned public testnet receiver | Not ready; address absent; deployed/active status unverified | Live chain provisioning and all payments |
| Customer phone with Telegram | Unconfirmed | Private-chat onboarding and real wallet handoff |
| Testnet payer wallet/version/funding | Not configured | Actual settlement |
| Consented real microphone sample | Unconfirmed | Deepgram recognition proof |
| HTTPS backend/companion names | Not configured | Telegram webhook and remote HTTPS/WSS |
| Cloudflare Tunnel | Previously available in ZimaOS; no Till tunnel configured | Candidate only; separate authorization required |
| Deepgram project/key/quota/policy | Not established | Authorized STT check |
| Direct Anthropic Messages model/access | Exact model unverified | Authorized Claude parser check; coding-model availability proves nothing here |
| Mac native simulator | Operator validation completed | No longer generally blocked; new motion timing remains pending |
| Physical G2 | Previously unavailable; capture requirements unverified | Native mic gates stay false |

No live integration currently qualifies as passed. Last verified M5C baseline:528 backend tests +87 subtests,86 frontend tests including both localhost integrations, typecheck/build/pack. These are prior mock/local results, not newly rerun or live evidence in M6 planning. The assessment verified the base and clean tree, read approved payment/voice/auth/live documentation, inspected current relevant code, and confirmed no backend changes since the Fable review SHA.

## Historical Fable review reconciled with current code

Exact reviewed SHA:`feadd3922d6e73cd8e797c46cecae9437180185e`. Actual runtime independently confirmed from completed metadata:`claudeAgent / claude-fable-5-2`. Read-only scope and coverage limits remain in [archive31](31-fable-review-archive.md); no new review worker is authorized. M5A–5C frontend work did not fix these backend issues. No Critical finding or demonstrated nano/ledger/deduplication/atomic-state defect was reported. The offline pipeline remains the fallback.

M6A updates: F3–F6 have offline-verified corrections; F1 has bounded retry/recovery improvements but its permanent-record limitation remains open. F2 and F7–F12 remain unresolved or explicitly retained. Historical line references below refer to the M6 base; see [M6A results](33-milestone-6a-results.md) for current evidence and limitations. Severity retains the review's wording where it straddled categories; planning priority is separate.

| ID / review severity | Current evidence and status | Disposition before demonstration |
|---|---|---|
| F1 High | **Infrastructure implemented; availability remains partial:** v2 immutable journal, atomic whole-history reconciliation, durable blocked evidence and restart recovery. Production non-credit allowlist is empty; unsupported/zero/null history still blocks | Contract approved; enabling any non-credit family still requires verified semantic evidence, genuine fixtures, reviewed release and explicit approval. No skip/reset/bypass exists. See docs36 |
| F2 High | `payments.py:101,253,265,275,299`: bounceable links/narrow success profile; live behavior of undeployed wallets/external-message null fields unverified | P0 require an already deployed active receiver; inspect authorized real history including outgoing records. Avoid receiver outgoing transfers during rehearsal as risk reduction, not as a fix |
| F3 High for demo | **Fixed within approved scope (offline):** single poller, capped exponential backoff/reset, completed-poll freshness, no command polls | First failed poll still blocks immediately; freshness is `3 × interval + 15s`. No grace permits charging with unresolved history. See docs33 |
| F4 Medium–High | **Fixed within approved scope (offline):** shared operation lock contains synchronous mutation only; external I/O outside it; serialized/coalesced Telegram and ordered per-socket delivery | Atomic ledger/checkpoint batch unchanged; late notification ack tested. Telegram total transport deadline remains outstanding, so no general service-latency guarantee |
| F5 Medium | **Fixed (offline):** auth4401, origin4403, transient1013 and runtime1011 separated | Server close-code tests and existing frontend session/reconnect regression pass; actual mobile reconnect remains unverified |
| F6 Medium | **Fixed within approved scope (offline):** supervised retries, fatal fault latch, stale/dead-task health, cancellation/join before storage close | Busy/locked SQLite retries; other storage/integrity/unknown errors latch until restart. Join timeout leaves DB open; poll/request deadline caveats in docs33 |
| F7 Medium | `telegram.py:227,241,279`, `orders.py:900`: every-cycle retries/no backoff; confirmed. Actual not-modified/429 behavior unverified | P1 bounded retry/backoff; safe recognition of verified idempotent not-modified result. Preserve pending state and crash/restart behavior; no claim of exactly-once external delivery |
| F8 Medium | `stt.py:529,691`, `voice_connection.py:169`, `charge_parser.py:329,366`: strict finalization acknowledgement,8s outer parse vs15s inner timeout; runtime failure remains unverified | P1 run authorized probes first. Keep strict tail/correction protection until evidence supports a safe alternative; do not accept any final after a quiet period blindly. Model/effort change needs exact API support and explicit model approval |
| F9 Low–Medium | `telegram.py:318,343`, `main.py:225` vs docs08 reply contract: onboarding upserts without guidance reply; confirmed | P1 one idempotent welcome/username guidance response with retry/dedup handling; requires separate send approval for live test |
| F10 Low | `auth.py:49`: global pairing failures consume code; confirmed availability issue | P2 retain disclosed limitation for now; any per-client limiter must trust proxy headers only from configured trusted proxies |
| F11 Low / by design | `orders.py:662,745`: first processing at/after expiry is late; confirmed documented policy | Retain rule and disclose it; do not change credit semantics to mask outages |
| F12 Low | `voice_connection.py:191`, `main.py:359`: drafts lack server-side TTL; confirmed | P2 optional bounded draft lifetime after reliability fixes; preserve explicit confirm/idempotency/revalidation |

**F1 contract approved and infrastructure implemented in M6B:** [contract](34-f1-recovery-contract-proposal.md), [results/migration](36-milestone-6b-results.md). Evidence and dispositions are append-only, and the journal is the only checkpoint advancement path. Production non-credit profiles remain disabled; no new transaction family has semantic approval. F1 availability therefore remains partial.

The later [genuine Stage6 record review](38-f1-genuine-ton-record-review.md) proposes one externally typed WalletV5R1 activation candidate, pending approval. Both positive-value aborted records remain blocking. No profile is enabled by that proposal.

### Why the review recommendations are not automatic implementation contracts

F1's quarantine suggestion changes the approved payment/recovery contract and likely schema/snapshot interfaces. First agree exactly which validated non-credit records may advance, how raw evidence is retained safely, how unknown incoming value is surfaced/reconciled and how restart/dedup remain atomic. Unsupported evidence is not proof of failure or harmlessness. Missing identity, broken continuity and uncertain credited value still block. Never create fictional allocated ledger payments or an unrestricted skip command.

F3's suggested15s grace is not accepted as a magic constant. Specify freshness, catch-up, retry budget and distinction between transient transport failure and invalid chain evidence. No new charges against unresolved history. F4 must avoid concurrent polls/checkpoint races and stale notification acknowledgements. F6 must not conceal SQLite/integrity errors. F8's suggested fast-model substitution and quiet-period relaxation are not approved. Preserve trailing-correction safety and keep exact model/provider selection explicit.

## Prioritized execution checklist

1. **P0: public prerequisites and correction decisions.** Obtain public testnet receiver/ownership/active status, phone/wallet/version, chosen public route, direct API model availability and consented sample availability. No secrets in chat. Agree F1 recovery and F3 freshness policies before assigning their edits. Document target native TON coin and provisional GRAM UI label: this adapter does not receive a separate GRAM jetton; verify wallet/track eligibility separately.
2. **P0: offline-confirmed reliability corrections.** Prepare focused worker briefs for F4/F5/F6 and agreed F3 policy, with no service/credential access. Wallet/key availability is not necessary for these deterministic tests; lack of them must not become an excuse for speculative adapter changes. No workers launched in this planning checkpoint.
3. **P0: gated chain evidence.** After receiver readiness and separate approval, inspect active-account status and bounded testnet history, including a normal incoming/native-coin record and outgoing/external metadata. A history-window check alone does not prove account deployment or transaction eligibility. Pre-provisioning rows, including unsupported ones, are retained in full, disclosed, acknowledged and permanently excluded by the M6D audited boundary ([docs39](39-m6d-initial-provisioning-boundary-proposal.md), approved decision (b)); they are never classified. Never delete/reset live storage to get around F1.
4. **P1: Telegram/HTTPS rehearsal without transfer.** Approve exposure plan separately, validate bot account/send/edit/webhook/private onboarding, and confirm one exact request. Open wallet unsigned and inspect receiver/network/amount/full comment. This gates transfer approval.
5. **P1: approved small actual payment.** Operator signs only after separate authorization. Verify ledger, PAID, same-message receipt, restart/reconnect and deduplication; then separately authorized partial/top-up tests. No AI settlement or wallet signing in Till.
6. **P1: voice provider checks independent of G2.** Consent/sample/policy/access/model readiness first; approve one bounded Deepgram call and one bounded Claude parser call separately, preferably against mock payments. Record real metrics and schema/correction behavior. Add a no-order replay harness if needed before claiming live STT→parser proof. Keep physical native gates false.
7. **P1: combined live demo.** Rehearse with corrected runtime, one persistent live DB, known target wallet, approved public route and approved provider budgets. Native simulator displays can accompany live backend; simulated SDK/input must remain labelled. Full actual voice capture is not proven by display or sample replay.
8. **Release gate:** run all backend/frontend integrations, typecheck/build/pack at final integration SHA; record evidence per integration. Preserve a separately runnable mock DB/sidecars and offline providers. No push/deploy until requested.

## Step-by-step operator setup

Commands below are **future procedures**, not authorization and not executed. Existing source commands are documented in [live setup21](21-live-demo-setup.md) and [adapter checks20](20-live-adapter-checks.md). Replace placeholder paths/hosts with public settings and private local files. Never put tokens in command arguments, URLs, source, Vite settings or recorded output. If manager access is later approved, use the secure secret tool; otherwise operator retains the files and runs the check privately.

### A. Till receiver and payer wallets

1. On your own supported wallet app, enable **TON testnet**, verify its version/testnet procedure and create a dedicated receiver. Keep wallet seed/signing keys solely in that wallet. Till never accepts them. Export its **public test-only friendly address**, confirm ownership and checksum. Do not use the synthetic mock receiver.
2. Check account state using the wallet/testnet explorer reached through official TON/wallet documentation. Require deployed/active status. Faucet credit alone does not prove deployment. If a deployment transaction is necessary, stop and obtain separate wallet-transaction authorization; operator performs it, never Till.
3. Configure a separate customer testnet wallet on the phone, with Telegram installed and a current username. Keep receiver and payer distinct. Record app/version/network and public availability only. Verify target-wallet eligibility and GRAM/native-TON terminology; do not switch to mainnet to satisfy an app limitation.
4. Obtain the current testnet faucet link from official TON documentation/wallet help; verify network before entering the **public payer address**. Faucet services/bot availability and limits have not been checked in this assessment. Obtain separate approval before requesting any faucet transfer. Never provide seed/private key to a faucet. Obtain enough test coins for the agreed small tests plus network fees, and verify the balance in testnet mode. Funding does not authorize the customer payment.
5. Prefer completing required receiver deployment/funding before capturing Till's initial boundary. After authorized provisioning, preserve the same receiver/DB/code registry/checkpoint permanently; avoid receiver spending during rehearsal until its outgoing record profile is validated.

### B. Public configuration and network plan

1. Choose where the backend actually runs, its persistent volume and backup location, and public backend/companion hostnames. Cloudflare Tunnel on ZimaOS is a candidate only; confirm the infrastructure is accessible and DNS ownership without reading any credentials. Document which machine hosts Till, loopback target, tunnel agent location and TLS path. A tunnel agent's127.0.0.1 must refer to the actual backend host.
2. Prepare a public config outside the repository from [template](references/testnet-public.example.json): `TILL_MODE=testnet-demo`, `TON_NETWORK=testnet`, separate absolute `DATABASE_PATH`, public HTTPS `PUBLIC_BASE_URL`, exact HTTPS companion `ALLOWED_ORIGINS`, test-only `TILL_RECEIVER_ADDRESS`, explicit ownership acknowledgement and conservative polling interval. Proposed live interval2.5s follows docs05; actual provider limits/backoff must be validated. No secret values in JSON.
3. From `backend/`, run local-only `.venv/bin/python -m app.live diagnose --config /absolute/path/testnet-public.json`. It reads that public config only. Missing-provider diagnostics are expected; configured does not mean verified.
4. Submit the concrete hostname/routing/security plan for separate approval **before enabling a tunnel/public listener**. After approval, proxy HTTPS→loopback HTTP8000 and allow WebSocket upgrade at `/ws`. Serve companion through approved HTTPS. Do not disable auth, webhook secret, CORS or origin checks. Use a single Uvicorn worker, no auto-reload. Review public-pair rate limiting (F10), logs and trusted proxy configuration before exposure.
5. Frontend `VITE_API_BASE_URL` is public backend origin only; configure exact origin/Even manifest whitelist through normal reviewed changes. No keys in Vite. Verify `/health`, HTTPS certificate, secret-free logs and authenticated WSS from the actual phone/companion after authorization. Browser/SDK simulation remains independent from payment provenance. No tunnel command has been run here.

### C. Authorized TON preflight and initial boundary

1. Separately approve a bounded anonymous testnet read for the provided receiver. Future command from `backend/`:

```sh
.venv/bin/python -m app.live_checks --check ton-account --authorize-network --receiver PUBLIC_TESTNET_ADDRESS
```

2. Check continuity/normalization findings and independently verify deployed account state. The command reads a bounded window, not full durable restart proof. If access is refused, stop; optional Toncenter API key use needs separate authorization/private-file handling. Do not supply credentials to the anonymous check or alter its endpoint.
3. After approved evidence and correction gates, capture/provision once, in two phases (M6D):

```sh
.venv/bin/python -m app.live provision-plan --config /absolute/path/testnet-public.json --authorize-live-services
.venv/bin/python -m app.live provision --config /absolute/path/testnet-public.json --authorize-live-services \
  --confirm-boundary '<head_lt>:<plan_digest>'
```

Add an approved `--toncenter-key-file /private/toncenter.key` only if needed. This command has a broad flag; the operator's actual authorization should explicitly cover this command's bounded testnet read and checkpoint initialization. It must refuse an existing DB; preserve successful initial boundary and all subsequent ledger state. Pre-boundary unsupported history is disclosed and excluded, not bypassed or classified (decision (b) of docs39). Unsupported history **after** the boundary still blocks under M6B.

### D. Telegram bot, private files and onboarding

1. Operator creates a dedicated bot through Telegram's verified BotFather account. Save bot username publicly if needed, token privately outside the repository; create a random32–256-character URL-safe webhook secret in a separate private regular file. Files must be owner-private mode600, not symlinks. Do not paste contents in chat/history/logs. The customer must have a Telegram username and explicitly start the bot.
2. Approve bot read-only identification. Future command:

```sh
.venv/bin/python -m app.live_checks --check telegram-account --authorize-network --telegram-token-file /private/telegram.token
```

3. Separately approve one diagnostic send/edit to the operator's chat, and confirm the bot has been started there:

```sh
.venv/bin/python -m app.live_checks --check telegram-send --authorize-network --authorize-send --telegram-token-file /private/telegram.token --chat-id OPERATOR_CHAT_ID
```

4. After live runtime/network approval and persistent provisioning, start payments **without live speech flags**:

```sh
.venv/bin/python -m app.live serve --config /absolute/path/testnet-public.json --authorize-live-services --telegram-token-file /private/telegram.token --webhook-secret-file /private/telegram-webhook.secret
```

This starts watcher reads and may deliver pending Telegram notifications; authorization must cover those ongoing actions, not only startup. Add the approved Toncenter key file if required. Process remains bound to127.0.0.1:8000. Do not expose it until the approved proxy/tunnel is ready.
5. Separately approve webhook registration at `https://BACKEND/telegram/webhook`, using `secret_token` and allowed message updates. Existing safe administration commands:

```sh
.venv/bin/python -m app.live set-webhook --config /absolute/path/testnet-public.json --authorize-live-services --authorize-webhook-write --telegram-token-file /private/telegram.token --webhook-secret-file /private/telegram-webhook.secret
.venv/bin/python -m app.live webhook-info --config /absolute/path/testnet-public.json --authorize-live-services --telegram-token-file /private/telegram.token
```

6. Customer opens `https://t.me/BOT_USERNAME?start=s_1` and presses Start in private chat. Verify secret-authenticated delivery and real customer membership; groups/wrong-secret/malformed messages must not onboard. No welcome reply currently (F9); do not treat absence of reply alone as failure. Never seed fabricated chat IDs into a live DB.
7. Issue a fresh local pairing code with `.venv/bin/python -m app.live pair --config /absolute/path/testnet-public.json`; enter privately in the HTTPS companion. Inspect authenticated readiness. With exactly one registered username, M2 prepares0.5 GRAM; otherwise explicit named proposals are required. Check exact customer/mode and confirm once. Verify one durable order and one Telegram payment request.

### E. Actual testnet settlement and recovery

1. Open the Telegram request and pay page, then open the target wallet **without signing**. Compare testnet, Till receiver, amount in nano/native coin and entire `TILL-...` order comment; lens suffix is never the payment code. Cancel if wallet is on mainnet or any field differs.
2. Obtain separate approval for the exact small testnet amount, receiver and test purpose. Operator signs only in their wallet. Till/AI never initiates or settles funds. Observe chain acceptance and exact ledger allocation→PAID→same-message Telegram receipt, and capture only sanitized evidence.
3. Approve each additional rehearsal transfer: new0.5 request with0.3 then0.2 top-up, optional overpayment, restart after partial before top-up, replay/no-double-count and reconnect/no-celebration replay. Finish inside600s; top-ups do not extend expiry. Controlled outage testing should use a reversible local network double first; do not create live odd transfers merely to test recovery without separate approval.
4. Check live restart at the same DB/checkpoint, genuine history continuity and target wallet's success fields. No unsupported transfer means no evidence of unsupported-record recovery. Record late/unmatched/after-paid outcomes without automatic refund/reopen/manual allocation. Processing after expiry remains late even if chain time preceded expiry.

### F. Deepgram API and consented audio

1. Operator confirms account/project, Nova-3 availability, quota/billing limit and retention/MIP terms. Keep `mip_opt_out=true`; this is a request, not proof of retention policy. Store key only in a private regular mode600 file outside repo. Do not share it here or grant manager credential access implicitly.
2. Obtain explicit recording/transcription consent and record a bounded non-sensitive real sample. Requirements of the current checker: raw PCM signed16-bit little-endian/16000Hz/mono, no container, even bytes,<=30s, no conversion and an exact provenance manifest. Browser capture format is not guaranteed; if it cannot natively deliver this format, stop for a separately reviewed conversion/capture plan rather than relabeling audio. Simulator display validation does not prove simulator audio.
3. See [adapter20 manifest specification](20-live-adapter-checks.md) for exact fields. Obtain separate approval for one bounded paid call, maximum duration and disclosure of audio to Deepgram. Only then run:

```sh
.venv/bin/python -m app.speech_check --authorize-paid-api --consented-audio --deepgram-key-file /private/deepgram.key --sample /private/consented.pcm --manifest /private/audio.manifest.json
```

4. Inspect real final transcript behavior privately, finalization acknowledgement, close/error lifecycle and numeric stage metrics; checker intentionally prints no transcript. Include a trailing spoken correction and verify the captured tail is retained. One sample is smoke evidence, not p50/p95. Stop if strict flush fails; do not weaken it without evidence. This runner creates no order and proves no G2 capture or Claude parsing.

### G. Anthropic Messages API and joined voice check

1. Operator confirms **direct Anthropic API** organization/project access, billing limit and exact model ID. Coding-worker `claude-opus-5-5` availability does not establish API availability. No alternate model is selected or authorized by this plan. Store API key in a separate private mode600 regular file; never expose it to the browser.
2. Before any paid call, implement/review a minimal gated parser/no-order check (currently missing), with explicit key file/model/transcript/customer allowlist inputs, authorization before file reads, bounded calls/timeout/response size and redacted output. Its default must block. Do not use a raw curl command containing a key. This step needs no real credentials for implementation/tests.
3. Separately approve the exact model, one bounded request/token budget, and consent to send the transcript/customer usernames. Verify API header/version, strict tool nullable schema, one validated tool result and safe refusal. Tool output is parsed as data and never executes payment creation. No telegram numeric IDs are sent. Test valid exact amount/name, correction, ambiguous/unknown customer and unsupported currency under a separately agreed call budget.
4. Measure request and end-to-end parse time; resolve8s orchestration vs15s parser timeout from actual evidence. Do not quietly change effort/model or force tool semantics. Failure must leave no draft/order and preserve fallback.
5. Add a separately gated consented PCM→Deepgram final→Claude validated proposal replay harness, with **no OrderEngine/payment capability**, if standalone checks pass. Current UI has explicit simulated speech or gated native capture; it does not implement actual browser microphone capture. Replay validates provider orchestration, not tap-to-microphone on G2. Integration into real input requires a separately reviewed path; do not unlock physical G2 gates with a browser sample.
6. Keep `verifiedFormatGate=false` and `liveBackendConfigured=false` for native capture. Do not pass `--verified-audio-format` or enable native live mode as a shortcut. Physical mic needs genuine rate/encoding/cadence/source/stop-disconnect-exit evidence before any activation. Preserve simulated speech and mock-payment fallback independently.

## Recommended implementation work, staged ownership

These are proposed next briefs, not launched assignments. Reverify provider/model availability before each actual launch; never substitute or use Fable.

1. **Claude Code / claude-opus-5-5:** first bounded reliability patch, own `backend/app/main.py` and new runtime-focused tests. F5 auth/transient close-code split; F6 supervised health/cancellation; F4 lock boundaries; F3 only after the freshness/polling policy is explicit. Acceptance: blocked chain/Telegram cannot block public reads/request_snapshot, one poller, auth revocation still works, transient disconnect keeps session, loop recovers from injected transient failure while integrity failures stay blocked. Preserve DB/order semantics. Use an isolated worktree, no credentials/network.
2. **OpenCode / openrouter/z-ai/glm-5.3:** after shared contracts, own adapter changes in `watcher.py`, `payments.py`, `telegram.py`, `stt.py`, new gated check module/tests and docs20 as specifically assigned. F2 fixture-driven compatibility, F7 retry/idempotency, F9 onboarding response, explicit no-order parser/joined replay runner. Do not pre-empt F1 schema changes or relax STT finalization. Actual live probes wait for individual approvals; implementation can use mocks. Do not edit manager/Claude runtime files concurrently.
3. **F1 recovery patch:** requires a separate committed shared design before assigning edits across engine/schema/watcher. If a new quarantine table/snapshot contract is accepted, Claude owns engine/schema atomic durability tests; OpenCode then consumes the agreed watcher API in a separate stage. No parallel ownership of `orders.py`/`schema.sql`/runtime and no arbitrary checkpoint bypass.
4. **Antigravity / gemini-4-argon:** no frontend implementation currently justified by confirmed M6 defects. Use only if native smoke or revised readiness contract exposes a concrete frontend issue, with `g2-app/` ownership and isolated worktree. Do not add real browser mic/native activation as an unapproved workaround.

Before any editing worker: provide a concrete brief with exact base, disjoint paths, policy decisions/acceptance tests and no-live-access constraint. Wallets/keys are not prerequisites for code-only F4–F6 fixes; they are prerequisites for live evidence and targeted live adapter changes. Given the currently missing prerequisites and requested assessment, stop at this planning checkpoint; no implementation has been authorized to a worker.

## Evidence to retain and fallback

Record exact integration SHA, provider/model/config sans secrets, wallet/app version, public testnet receiver, approved check/call count and budget, sanitized transaction identity/full-code association, ledger allocation/status, Telegram send/edit outcome, restart checkpoint identity and numeric timings. Keep configured/locally-tested/live-verified statuses separate. Consent controls any retained audio/transcript/fixture. No seed/key/token/pairing-code output in report.

Offline fallback stays on the original mock database and `.mock-chain.json`/`.mock-telegram.json` sidecars, default `app.main:app`, testnet-only configuration and deterministic STT/parser. Do not point mock at live DB or let offline fallback simulate receipts in testnet-demo. Live voice may fail while payments remain configured; mock speech confirmed against live payments still creates a real testnet request. Rehearse the fallback with all public/paid services stopped. Root [runbook](../README.md) and [M5C report](29-milestone-5c-results.md) remain the baseline instructions.
