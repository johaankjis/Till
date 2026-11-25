# 21. Consolidated live testnet demo setup

M4 adds an explicit operator entrypoint and isolated testnet payment composition. **Offline is the default.** A passing build, configured provider or mock test is not live acceptance. No live API call, wallet transaction, public tunnel or system installation is authorized by this document. Obtain operator approval before those actions; never enter a wallet seed/private key into Till.


**M6 planning update:** read the [current execution checklist and Fable reconciliation](30-milestone-6-execution-plan.md) before live rehearsal. The operator reports completed Mac native simulator validation; animation timing and physical microphone remain unverified. Receiver/phone/wallet/audio/direct-model/public-route prerequisites are not ready, and unresolved runtime/recovery findings require the staged plan. Existing commands below are future gated procedures, not completed live validation.

## Readiness status and stop points

| Integration | Current evidence | Remaining gate |
|---|---|---|
| Order ledger/restart | SQLite and application regression tests with fabricated transactions | Repeat restart with the actual receiver history |
| TON testnet | Historical anonymous source/probe fixture; current watcher tested offline | Till-owned receiver, authorized live read/checkpoint, target-wallet success semantics and genuine coded receipt |
| Telegram | Mock HTTP/onboarding/request/edit tests; authenticated webhook composition | Operator bot credentials, HTTPS webhook setup and actual private-chat delivery/edit |
| Deepgram | Source, mock and loopback evidence | Paid-call approval, secure key, consented speech, finalization acknowledgement, policy and latency |
| Claude parser | Structured-output transport mocks and exact local validation | Paid-call approval, explicit Messages API model access/schema and recognition-quality check |
| G2 native audio | Source-inspected SDK + mock transport | Physical format/cadence and lifecycle measurement; default gates stay false |
| Browser preview | See final M4 results for actual visual evidence/support | Does not establish native simulator or device acceptance |
| Whisper | Explicitly unavailable | Separately approved/configured/validated fallback; no silent substitution |

## 1. Prepare public prerequisites (operator)

1. Provide a Till-owned **public testnet-only checksum-valid friendly receiving address**. Confirm it in your own wallet, in testnet mode, and verify the account is already deployed/active. Faucet credit alone does not prove deployment; any necessary deployment transaction requires separate approval. Validate outgoing-account history before spending from the receiver during rehearsal. Till never verifies ownership cryptographically; `TILL_RECEIVER_OWNED=true` records your acknowledgement only. The mock `0:` + 64 `1` receiver is synthetic/unowned and is forbidden in testnet-demo.
2. Have a phone with Telegram and a testnet wallet, plus a separately funded testnet payer. Do not transact yet. Account funding, fees, faucet limits and wallet eligibility remain manual checks.
3. Select a supported desktop simulator or physical G2/Even App >=2.2.10. Follow [frontend instructions](../g2-app/README.md). System-library installation requires approval. Browser SDK simulation remains a useful fallback.
4. Arrange a reachable HTTPS/WSS backend and HTTPS companion origin. A new tunnel/deployment needs approval. Till listens only on host loopback; proxy/tunnel setup is external. Verify CORS/origins, HTTPS/WSS and manifest whitelist. A phone's localhost is not the development host. Use an origin-only public base (no proxy prefix) for these instructions.
5. Keep the existing mock SQLite database and sidecars intact. Choose a **new persistent testnet database path**, separate from `till.db`, backups and mock history. One Uvicorn worker/process only.

## 2. Configure without credentials

Copy [public JSON template](references/testnet-public.example.json) to a local operator file outside the repository. Replace every placeholder. All JSON values are strings; the keys match `AppConfig.from_env`. This file holds public settings only. Live configuration requires HTTPS public host/origins, acknowledged non-synthetic test-only receiver, separate persistent database and polling >=1 second (2 seconds recommended).

From `backend/`:

```sh
.venv/bin/python -m app.live diagnose --config /absolute/path/testnet-public.json
```

This reads only the public config. It performs no network/secret/database lookup. It reports missing Telegram setup and an uninitialized watcher until the application starts; `ready` means configured charge prerequisites, never live verification. Invalid configuration stops with a redacted message. Default `app.main:app` does not enable live payments from environment alone: it requires the explicit live startup procedure.

### Existing schema-v1 database: explicit offline upgrade

New M6B databases start at schema v2. Existing v1 databases refuse ordinary startup until migrated. Stop every Till process, take a consistent whole-database backup using SQLite's backup facility (or a verified clean offline backup including any required WAL state), and test restoring that backup to an isolated copy. Do not delete or recreate the live database.

From `backend/`, the operator may then run:

```sh
.venv/bin/python -m app.cli migrate --database /absolute/path/existing-till.db --backup-verified
```

The flag acknowledges that shutdown/backup/restore verification was performed; it does not perform or verify the backup itself. The command makes no service calls. It preserves existing payments/orders/receiver/checkpoint and records an immutable legacy boundary; no historical evidence is invented. Interruption leaves the old or complete new schema. Older binaries refuse v2, so rollback requires a consistent whole backup rather than dropping journal tables. This implementation task has not migrated any operator database. See [M6B results](36-milestone-6b-results.md).

## 3. Capture the initial account boundary (approval required)

Before creating orders or test payments, approve a read-only Toncenter **testnet** query. Then:

```sh
.venv/bin/python -m app.live provision-plan --config /absolute/path/testnet-public.json --authorize-live-services
.venv/bin/python -m app.live provision --config /absolute/path/testnet-public.json --authorize-live-services \
  --confirm-boundary '<head_lt>:<plan_digest>'
```

Since M6D ([docs39](39-m6d-initial-provisioning-boundary-proposal.md)), `provision-plan` is read-only and creates no file. It fetches the complete history to the zero predecessor, then prints the head, a per-row disclosure (including observed positive pre-Till credit, which never becomes a payment or sale) and a plan digest. `provision` recaptures, refuses any difference from the acknowledged value, and atomically publishes a new schema-v3 database that retains every pre-Till row as immutable excluded evidence.

Anonymous reads are attempted only after that flag. If authorized access needs a key, supply its separately approved private file with `--toncenter-key-file /absolute/private/path/toncenter.key`. The fixed testnet host refuses redirects/mainnet/custom endpoints. The commands verify continuity/account/finality and persist receiver, evidence, boundary and checkpoint together. An empty response initializes an explicit empty boundary; it does not prove eventual indexer completeness. A nonempty head becomes the initial boundary, without allocating historical payments. Confirm receiver/indexer freshness before approving this boundary.

Provisioning refuses an existing database path. **Never rerun by deleting the database, resetting its checkpoint or using a new database for the same active receiver.** Preserve the code registry/ledger/checkpoint permanently; use the same config and database on restart. Unsupported records, history gaps or API failures block charges rather than skip evidence. Target-wallet transaction acceptance is conservative and may block valid records pending review.

## 4. Prepare Telegram securely (operator)

Create/use your own test bot and test accounts. Do not paste credentials into chat, source, Vite variables or shell command values. If the manager needs credentials for an approved check, use T3's secure secret request; otherwise run the following steps yourself in a private shell.

Store the bot token and a random URL-safe webhook secret (32-256 characters) in separate private regular files outside the repository, mode `600`. No symlinks/FIFOs/shared-readable files are accepted. Keep plaintext out of shell history and screenshots. Configure the webhook through an approved secure Telegram administration path:

- URL: `https://YOUR_BACKEND/telegram/webhook`
- `secret_token`: contents of that webhook secret file (never in a URL)
- Allowed updates: `message`

Till does **not** register the webhook automatically. After the backend is running in step 5, separately approve webhook registration and run:

```sh
.venv/bin/python -m app.live set-webhook --config /absolute/path/testnet-public.json \
  --authorize-live-services --authorize-webhook-write \
  --telegram-token-file /absolute/private/path/telegram.token \
  --webhook-secret-file /absolute/private/path/telegram-webhook.secret
.venv/bin/python -m app.live webhook-info --config /absolute/path/testnet-public.json \
  --authorize-live-services --telegram-token-file /absolute/private/path/telegram.token
```

Registration uses the fixed Telegram HTTPS host and safe token/secret file handling, refuses redirects/proxies, and returns only a safe status. `webhook-info` returns URL-match/pending/error indicators without provider details or secret values; it does not prove delivery. Verify a secret-authenticated private-chat update after setup. Group/foreign/malformed onboarding is ignored. Only `/start s_1` in a private chat registers current numeric customer/chat identity; a current Telegram username is needed to charge. Ask the test customer to visit `https://t.me/YOUR_BOT?start=s_1` and press Start after the backend is running. Do not seed fabricated chat IDs in a live database.

## 5. Start live payments with offline speech fallback

After approving live testnet reads and Telegram request/status messages:

```sh
.venv/bin/python -m app.live serve --config /absolute/path/testnet-public.json \
  --authorize-live-services \
  --telegram-token-file /absolute/private/path/telegram.token \
  --webhook-secret-file /absolute/private/path/telegram-webhook.secret
```

Add the approved Toncenter key file only if needed. No credential is read before authorization/config/database checks. Startup validates immutable receiver/checkpoint alignment before service calls. Errors are redacted; check `diagnose`, supplied file arguments/permissions and this checklist. Use the same database after restart; no live mock sidecars are created. Missing history never resets a checkpoint. Telegram notification retries can duplicate a delivery after a crash; order/ledger deduplication still prevents duplicate sales.

Issue pairing separately in a private terminal, then enter the displayed one-use code in the companion/preview:

```sh
.venv/bin/python -m app.live pair --config /absolute/path/testnet-public.json
```

It expires in five minutes. Tokens last 24 hours and survive restarts. Revoke with `python -m app.live revoke --config ...`. Do not screenshot codes/tokens or reuse mock pairing. Authenticated `GET /seller/readiness` reports safe component diagnostics; `/health` identifies payment mode without exposing credentials/customer data.

Set frontend public `VITE_API_BASE_URL` to the reachable allowed backend before starting/building. Browser `?preview=1` still means **SDK simulation**, independently of backend payment mode. In testnet-demo, hardcoded 0.5-GRAM preparation requires exactly one registered customer with a username; the preview shows that actual username before confirmation. With multiple registered customers, use an explicit charge proposal naming the intended one. Offline voice text simulation remains available and creates no order until confirmation; **confirmation in live payment mode creates a real testnet request**, even when the speech/SDK inputs are simulated. Simulated transaction/message endpoints are disabled in live mode.

## 6. Verify wallet handoff, then request transfer approval

1. Wait for a healthy watcher/readiness; do not bypass blocked charges.
2. Prepare one 0.5-GRAM charge, verify the displayed customer and confirm once. Verify exactly one durable order and Telegram payment request.
3. Open its page from Telegram. Check TESTNET label, your receiver, exact remaining nano/GRAM and **full order comment**. A shortened lens reference is not a payment identifier.
4. Open the wallet without signing. Confirm testnet, receiver, amount and full comment prefill on the actual phone. Stop if any differs.
5. Obtain separate approval for the small testnet wallet transfer. The operator signs in their wallet; Till never requests keys or initiates transfers.
6. Observe accepted transaction/ledger/PAID, Telegram in-place receipt and reconnect state. Record a sanitized real Till-coded fixture only with permission. Repeat partial+top-up and restart checks under controlled expiry timing. Tests using fabricated records do not satisfy this gate.
7. Disclose the conservative expiry rule: a payment first processed at/after expiry is retained as late even if sent earlier. Operator reconciliation is required; no automatic credit/reopen/refund.

## 7. Enable live speech only after separate verification

Use the separately gated `python -m app.speech_check --authorize-paid-api --consented-audio --deepgram-key-file ... --sample ... --manifest ...` procedure in [adapter checks](20-live-adapter-checks.md) for an authorized Deepgram test and inspect M3 parser prerequisites. Obtain approval for paid calls before reading provider secrets or sending audio/transcripts. Verify explicit Anthropic Messages API model access/strict nullable schema/header compatibility; T3 coding-model availability does not establish API access. Consent and retention/MIP terms must be reviewed. Keep `mip_opt_out=true` and verify actual finalization acknowledgement/latency.

Only after measuring physical audio and approving both providers, extend `serve` with:

```text
--enable-live-voice --authorize-paid-api --verified-audio-format
--deepgram-key-file /absolute/private/path/deepgram.key
--claude-key-file /absolute/private/path/anthropic.key
--claude-model EXACT_AUTHORIZED_MESSAGES_API_MODEL
```

These are explicit operator acknowledgements, not verification performed by Till. Frontend native-format/backend gates must also be explicitly configured after measurements; they stay false by default. Root double-tap always stops capture and requests OS exit mode 1. Do not enable unverified long-press/menu gestures. Offline selection always uses independent deterministic adapters, even when live speech is configured.

## Offline fallback and recovery

Stop the live process. Use the original mock database and its sidecars with `TILL_MODE=mock`, `TON_NETWORK=testnet` and no live receiver ownership/settings or credentials. Follow the [root runbook](../README.md); no API/tunnel/wallet is required. Never point mock composition at the live database. If the live watcher is unhealthy, preserve evidence/checkpoint, stop new charges and investigate; do not relabel fabricated payment results as live proof.
