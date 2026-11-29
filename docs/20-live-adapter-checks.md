# 20. Live adapter checks and readiness review (Milestone 4)

Evidence date: 2026-11-22. OpenCode M4 assignment (adapters/live_checks ownership per [contract 19](19-milestone-4-contracts.md)). User base `5a7f2fd92f0d798ab415a5d6476dbe01ca9474d6`; shared-contract base `ad4a893e8f5422274a2cbcf0590433ecfe9d438f` (both verified ancestors). No push, default-branch merge, deployment, mainnet access, signing, wallet interaction, credential discovery or paid API call was performed. This worker ran no external live check: every command below that needs authorization was executed only in its blocked form or against injected doubles; see [evidence scope](#evidence-scope-and-reproduction).

## Command and authorization model

`backend/app/live_checks.py` provides composable check functions (explicitly injected transports, per contract 19 "manager composes live transports") and a bounded CLI:

```bash
cd backend && python -m app.live_checks [options]
```

| Option | Meaning |
|---|---|
| `--check NAME` | one of `telegram-account`, `telegram-send`, `ton-account`, `deepgram`; repeatable; default: all four |
| `--authorize-network` | explicitly authorizes secret-file reads and bounded network access |
| `--authorize-send` | additionally authorizes the Telegram send/edit check (one test message) |
| `--telegram-token-file PATH` | file containing exactly the bot token; read only after `--authorize-network` |
| `--chat-id N` | target chat for the send/edit check |
| `--receiver ADDRESS` | testnet receiving address (raw or checksum-validated friendly) for the TON check |
| `--ton-limit N` | TON head page size, 1..20 (default 20) |
| `--stt-model/--stt-language/--stt-endpoint/--stt-keepalive-s` | Deepgram static configuration validation inputs |
| `--timeout S` | bounded per-request timeout (default 10 s) |

Safety properties, all enforced before any file/credential/network access:

- **Default command blocks every secret/network check.** Without `--authorize-network` the Telegram and TON checks report `blocked` before the token file is read and before any transport is constructed; this is asserted by tests that fail on any `Path.read_text` call or `ToncenterClient`/`TelegramHTTPTransport` construction in a blocked run.
- **No environment reads at all.** The module never touches `os.environ`; every input is an explicit argument, so nothing can be discovered accidentally (mirrors the M2/M3 adapter rule).
- **Secrets only via files, only after authorization, never reported.** The token is read from the operator's file only after network authorization, must be exactly one token, and never appears in any report, reason or exception. A missing file argument is `blocked`; a present-but-unreadable/empty/multi-line file is `failed` without echoing its contents.
- **Read-only account diagnostics are distinct from send/edit authorization.** `telegram-account` uses only the read-only `getMe` method (new on both transports). `telegram-send` additionally requires `--authorize-send`, enforced twice: at the CLI and again as an explicit `authorize_send=True` parameter on the check function, so the manager cannot compose it away by accident. A passing account check never establishes delivery acceptance.
- **Fixed testnet endpoints.** The TON check reads only through `watcher.ToncenterClient`: the pinned `https://testnet.toncenter.com/api/v3/transactions` endpoint (class constant; no way to point it elsewhere), redirects refused before following, bounded page size (1..20), response size and per-request timeout. Telegram uses the fixed `https://api.telegram.org` base. The TON check is **anonymous only**: an HTTP 401/403 raises the new `WatcherAccessRefused` and is reported as `failed` with the reason "credential use requires separate authorization"; authenticated chain access is never attempted (M1 rule: stop before authenticated use).
- **The TON check structurally cannot write anything.** It takes no engine, database or checkpoint argument: it cannot reset, advance or provision a checkpoint, cannot allocate payments, and cannot accept a transaction. Unsupported records and continuity problems are reported as findings and make the check `failed` — never silently accepted. The Watcher itself likewise never provisions or resets a checkpoint (verified with the real durable engine; see below).
- **No STT call is ever made by this command.** The Deepgram check validates static adapter configuration only (model identifier, language, wss endpoint, KeepAlive cadence, capture bounds) through the real adapter constructor using a placeholder string that is never a credential and never used on the network. Its live part stays `blocked`: live speech verification requires separately approved paid API calls, which no flag in this command grants.
- **No config-engine APIs are used.** The module imports only owned adapters and standard-library modules; it does not import `app.config`/`app.readiness` (Claude's M4 scope, not yet integrated here). The manager maps its public configuration into these explicit inputs later; the check functions accept injected transports (`get_me`-capable object, `send_message`/`edit_message` pair, `fetch_page` client) so live composition stays with the manager.

## Statuses and exit codes

| Status | Meaning |
|---|---|
| `blocked` | Not executed: an authorization or prerequisite is missing. Nothing was read or contacted for this check. Includes the Deepgram live part, which no flag in this command can authorize. |
| `passed` | Executed within its declared `scope` and succeeded. The scope text states exactly what is proven — never more. |
| `failed` | Executed (or statically validated) with a definitive negative result: access refused, configuration rejected, or findings that would block live operation. |
| `error` | Could not complete (transport failure, malformed response). No readiness claim either way. |

Exit codes: `0` all requested checks passed; `1` at least one `failed`/`error`; `2` at least one requested check was `blocked` (takes precedence over failures so unauthorization can never be mistaken for a pass).

The JSON report carries `authorization` (which flags were granted), and one entry per check with `check`, `status`, `scope`, optional `reason` and `details`. Reports contain no tokens, keys or customer data.

## Operator procedures

### 1. Telegram read-only account check

First store the operator-supplied token in a private regular file outside the repository, mode `600`, as described in the [consolidated setup](21-live-demo-setup.md). Neither entrypoint accepts symlinks or shared-readable secret files. Never print the token or pass its value as a command argument.

```bash
python -m app.live_checks --check telegram-account \
  --authorize-network --telegram-token-file /secure/path/till-telegram-token
```

`passed` proves: the token was accepted for one read-only `getMe` call and the bot account identity (`bot_id`, `bot_username`). It proves nothing about messaging any chat, webhook configuration, or delivery acceptance. `failed` with "anonymous testnet access unavailable"-style Telegram errors means the token/service rejected the request (reason is redacted: no token-bearing URL is ever surfaced).

### 2. Telegram send/edit check (separately authorized)

```bash
python -m app.live_checks --check telegram-send \
  --authorize-network --authorize-send \
  --telegram-token-file /secure/path/till-telegram-token --chat-id <operator chat id>
```

Sends one clearly labelled test message ("Till live check: send/edit diagnostic. No order was created.") to the operator's own chat and edits that one message once. `passed` proves send and edit are accepted for that chat only. The order-request message flow itself (same-message edits, fingerprints, pending-retry state) remains the BotAdapter contract; this check creates no order. Run it only with an operator chat id you own; it is the only check that performs an external write.

### 3. TON testnet account check

```bash
python -m app.live_checks --check ton-account \
  --authorize-network --receiver <testnet receiver address>
```

Fetches one anonymous head page (default 20 rows) from the fixed testnet endpoint and reports, read-only:

- `details.head` — the newest transaction's `tx_hash` (hex) and `tx_lt`. Use this exact pair, or an explicitly empty account, when provisioning the initial checkpoint; the watcher never provisions it for you.
- `details.normalization` — how the watcher's normalizer classifies each fetched row: `accepted` / `skip` counts, `unsupported` count plus up to three `examples` with `tx_hash`, `tx_lt` and the exact unsupported reason.
- `details.findings` — watcher-view problems: continuity mismatches, duplicate identities, malformed rows, unsupported records ("would block watcher checkpoint advancement"), or the empty-window note ("expected for a fresh receiver; provisioning must record an explicit empty-history checkpoint or the captured head").

`passed` means: endpoint reachable, window continuous, every row classified accepted/skip — the receiver is shaped for a watcher start. `failed` means the operator must resolve every finding first: the watcher would block on the same records, and this command will not paper over them. On HTTP 401/403 the check is `failed` with the separate-authorization guidance; do not add a key without a new explicit authorization decision.

**Checkpoint rules (unchanged, re-verified):** never reset or replace a checkpoint; `initialize_checkpoint` is idempotent only for the identical boundary and otherwise refuses. A missing checkpoint is an error, never a silent reset to the latest head. Unsupported records keep blocking until reviewed.

### 4. Deepgram static check

```bash
python -m app.live_checks --check deepgram [--stt-model nova-3 ...]
```

Never contacts Deepgram and never reads a key. `failed` means the planned configuration is invalid (unsupported model, bad language/endpoint/KeepAlive cadence). With valid configuration the result is still `blocked`: live STT verification requires explicit paid-API approval, consented speech, an injected authorized key and account/quota review — none of which this command performs or grants.

### 5. Separately approved Python speech check (manager addition)

The `live_checks --check deepgram` command above remains static/blocked. After obtaining separate paid-API approval, consented real speech and reviewing account/MIP terms, the manager-added runner exercises the actual Python streaming/finalization path:

```sh
python -m app.speech_check --authorize-paid-api --consented-audio \
  --deepgram-key-file /absolute/private/path/deepgram.key \
  --sample /absolute/path/consented.pcm --manifest /absolute/path/audio.manifest.json
```

No files/keys/services are accessed before both flags. The key file follows the same private-file rules as startup. PCM must be raw s16le/16000-Hz/mono/16-bit, <=30 seconds, even byte length, with no conversion. The manifest uses the STT probe scalar fields: `encoding: "pcm_s16le"`, `container: "none"`, `sample_rate_hz: 16000`, `channels: 1`, `sample_width_bits: 16`, `byte_order: "little"`, `conversion: {"applied":false,"steps":[]}` and `provenance` with `kind` and nonempty `evidence` identifying that exact capture. Supported real source labels are `browser-mic`, `even-simulator`, `g2-device-glasses-mic` and `g2-device-phone-mic`. A browser/phone sample can check the provider but never verifies the glasses format. Simulated/doc-claim/unknown source input is rejected. No resampling is performed.

Playback is explicitly rebuffered into 20-ms frames at real-time pace; it makes no claim about original G2 cadence. Success requires a nonempty final transcript and the adapter's strict finalization acknowledgement, then closes the stream. Reports contain event counts, source, stage milliseconds and scope; no speech text, keys or audio are printed. A failed/missing acknowledgement is a blocker, not grounds to weaken the policy without review. This runner has only offline-double tests so far; **it has not been run against Deepgram**. It creates no draft/order, does not check Claude, and performs no fallback. Repeat only within the approved call budget before computing live p50/p95.

### 6. Watcher restart (manager-composed live operation)

The live application composes `Watcher` over the durable engine; this worker verified the restart semantics offline with the real SQLite engine (findings below). Operator procedure when restarting the testnet-demo service: keep the same database file, never re-provision the checkpoint, and start the service; the watcher continues from the stored boundary. If history cannot be established, the watcher reports `error` and blocks new charges until recovery — restarts never skip or reset.

## Readiness review findings (source-verified vs mock)

Labels follow the M1 evidence convention: source-inspected, offline/mock-tested, locally-executed, live-tested (by the M1 probe), or blocked.

### Telegram

- **Documented interface / mock-tested (no live Telegram evidence):** Bot API base URL and token-in-URL shape; token never appears in exceptions (transport raises only static messages and never chains the original exception).
- **Offline/mock-tested (existing + new):** 30 existing adapter tests (send/edit/redaction/no-env-discovery/retry state) all pass; new `get_me` coverage verifies the documented `getMe` request shape (URL, empty JSON body, bounded timeout), token-free failure messages, malformed-response rejection, and that the mock transport performs no send during the read-only check.
- **Not established (gates):** authorized token/account; real send/edit acceptance for any chat; actual webhook delivery (manager composition now has secret-header/private-chat checks tested locally); retry/crash duplication semantics (docs/16 gate: exactly-once delivery is not claimed).

### TON testnet

- **Live-tested (M1 probe only, unchanged):** anonymous testnet v3 reads verified 40 contiguous records across two pages. That remains a bounded account-window proof, not watcher-recovery proof.
- **Offline/mock-tested:** fixed-endpoint/redirect-refusal/size/timeout/credential-hygiene tests (existing) plus new `WatcherAccessRefused` (401/403 distinct from other network failures; subclass, fully compatible). The new `ton-account` check function passes against fabricated windows, the captured `live-generic-comment` probe fixture (read-only replay; classified `accepted`), unsupported/duplicate/broken-link windows, and access-refusal/transport-error doubles.
- **Not established (gates):** Till-owned public testnet receiver (operator input); anonymous access availability at check time; a genuine Till-coded incoming receipt; live pagination/restart on the configured receiver; service limits. The synthetic receiver `0:1…1` remains unowned — never send funds to it.

### Testnet normalization

- **Offline/mock-tested (re-verified):** the narrow accepted profile (finalized, ordinary, non-bounced, positive-value internal message, exact credit match, successful compute/action phases, plain text comment) is unchanged; everything else classifies `unsupported` and blocks checkpoint advancement; known-safe skips remain only provably valueless external/zero-value messages. The live check reuses this normalizer read-only and reports dispositions without applying anything.
- **Correction this milestone (redaction):** a fetched row with missing/ill-typed identity fields previously escaped the watcher as an unredacted `unexpected watcher failure: KeyError`; it now classifies as `malformed transaction identity in fetched history`. Watcher behaviour is otherwise unchanged and all existing watcher tests pass unmodified.

### Watcher restart

- **Locally executed with the real durable engine (new):** closing and reopening the SQLite database preserves the checkpoint; a fresh `Watcher` continues from the stored boundary and applies only the new rows (3 pre-restart + 2 post-restart payments → exactly 5 unique ledger identities, no re-recording); a missing checkpoint is an error and never auto-provisions (explicit `initialize_checkpoint` of the empty boundary then unblocks the same history); an unsupported record blocks checkpoint advancement before and after restart, on repeated polls, with nothing recorded and the checkpoint untouched.
- **Mock-tested (existing, still passing):** multi-page recovery (>20 rows, one atomic batch), captured-head fixity while the chain grows mid-pagination, gap/conflict/duplicate/bound-exhaustion fail-closed behaviour.
- **Not established (gate):** the same recovery on the live configured receiver account.

### Deepgram finalization

- **Offline/mock-tested (existing + new tightening):** `finish()` sends `Finalize` and returns only after a final `Results` frame with `is_final=true` **and** `from_finalize=true`, delivered after the awaited transcript callback (empty transcripts ack too); missing acknowledgement fails closed after a bounded wait; provider close/error during the flush fails closed; no transcript event escapes after `finish()` returns. New M4 tests tighten the contract: an ordinary final message during the flush is delivered but **does not** acknowledge; `from_finalize` on a non-final message does not acknowledge; a second `finish()` after a successful one is refused; a `Finalize`-send transport failure fails closed with the static safe message and `close()` still releases resources. No key or network is involved in any of these.
- **Not established (gates):** whether the live service actually sends `from_finalize` acknowledgements for this account/model, real close codes, quota and latency. The conservative policy (fail closed without the acknowledgement) stays until a live run proves otherwise.

## Evidence scope and reproduction

No Toncenter, Telegram, Deepgram or wallet request was made by this worker; no credential was read, discovered or created; no paid API call, tunnel, installation, push, merge or deployment occurred. All new evidence is offline/mock/fixture evidence plus locally executed CLI runs in blocked/static form. The captured probe fixture is replayed read-only; it is not new live evidence.

Environment: existing locked venv reused read-only (`/home/node/projects/Till/backend/.venv`, Python 3.11.2); no dependency was added or mutated. Run from `backend/`:

| Check | Result / scope |
|---|---|
| `.venv/bin/python -m pytest -q` | 471 tests pass (410 pre-existing + 61 new), 1 pre-existing Starlette/httpx deprecation warning; no vendor service calls |
| `.venv/bin/python -m pytest tests/test_m4_adapters_live_checks.py -q` | 61 tests: CLI authorization gating (guards fail on any secret read/transport construction), injected-transport check functions, `getMe` transport shape/redaction, window inspection, real-engine restart, Deepgram finalization tightening |
| `python -m app.live_checks` | default: all four checks `blocked`, exit 2 (locally executed; no file/network access) |
| `python -m app.live_checks --check deepgram` | `blocked` with valid static config, exit 2 |
| `python -m app.live_checks --check deepgram --stt-model bogus` | `failed`, exit 1 (static validation only) |

## Unresolved finalization gates

1. **Telegram:** authorized bot token/account; real send/edit acceptance for the operator chat; actual webhook delivery (secret-header/private-chat routing is now locally tested); retry/late-edit behaviour on the live service.
2. **TON:** operator-provided Till-owned public testnet receiver; anonymous testnet availability at check time (401/403 policy decision); genuine Till-coded receipt fixture; live pagination/restart and checkpoint recovery on the configured receiver; service limits. Never fund the synthetic receiver.
3. **Deepgram:** explicit paid-API approval; authorized key; consented speech with exact manifest; account/model/quota verification; **actual `from_finalize` acknowledgement behavior** (the finalization gate); close/error codes; live p50/p95; MIP/retention policy decision (`mip_opt_out=true` is a request, not proof).
4. **Watcher live restart** on the real receiver account (offline restart is verified; live restart remains gated behind 1–2).
5. **Config-engine integration:** the manager composes `AppConfig`/readiness reporting (Claude M4 scope) into these check inputs; this module deliberately depends on no unstated config-engine API.

Manager note: `docs/README.md` may index this document during integration (shared-doc ownership stays with the manager).

Manager integration also rejects nonfinite/>30-second HTTP timeouts, refuses Telegram redirects/inherited proxies, shares private credential-file validation between entrypoints, and converts malformed read-only identity findings into safe failures. Existing transport tests retain their assertions with the new private opener intercepted. These changes have local/mock tests only.
