# 14. Milestone 1 integration evidence

Base: `c8268b2460356904c1e17ceeb36ca3b7a29e5c59`, clean manager checkout verified before launch. Preserve original pre-hackathon baseline `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d` and disclose probe work separately. This is an incremental report: unresolved assignments are not passed integrations.

## Orchestration and ownership

T3 capability discovery advertised child/cross-provider tasks with no constraints for the requested instances. Each launch used T3 `isolation: worktree`; no shell-created child checkout or model substitution. Launch/thread metadata confirmed:

| Probe | Actual instance / model | Isolated worktree | Worker commit |
|---|---|---|---|
| Even Hub | `antigravity` / `gemini-4-neon` | `/home/node/.t3/worktrees/Till/t3-8a5328aa` | Pending result |
| STT | `claudeAgent` / `claude-sonnet-5-5` | `/home/node/.t3/worktrees/Till/t3-bfc36334` | `5696b7364bde12e2dbc987af0354a4f79f8493e1` |
| TON | `codex` / `gpt-6.2-sol` | `/home/node/.t3/worktrees/Till/t3-b7bbc0d3` | `d967689172d86793ccebfdd9e15d7dfec88a1743` |

Threads:

- Even Hub: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A34fbd2ab-e2ae-4745-a896-06be4ae3d107%3Adelegate-task%3A459c8834-4c4d-4e5e-a3fe-55c3445276ad>
- STT: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A34fbd2ab-e2ae-4745-a896-06be4ae3d107%3Adelegate-task%3A78a6e625-5845-42da-8b26-811439d9346d>
- TON: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A34fbd2ab-e2ae-4745-a896-06be4ae3d107%3Adelegate-task%3Afb221ff1-20d7-4b50-87d8-c166039d1b08>

Workers own only `g2-app/`, `probes/stt/`, and `probes/ton/`, respectively. Manager reviews and integrates commits and owns shared documentation. No production backend, signing keys, transfers, mainnet, push or deployment are authorized by these probes. Stop before unavailable credentials or manual wallet/device interaction.

## Shared probe interfaces

- Every claim records source URL, retrieval date, exact version/commit where available, evidence method and status: source-inspected, offline/mock-tested, live-tested, or blocked. Unknown versions remain unknown.
- Audio handoff records encoding, sample rate, channels, sample width, frame duration/bytes and provenance. Simulated PCM is only a candidate until official SDK/template evidence confirms compatibility; no implicit resampling or browser-mic evidence presented as G2 capture.
- STT timing separates audio start/end, interim/final arrival and wall/audio duration. Mock timings validate instrumentation, never real transcription latency.
- TON observations use testnet, canonical account/receiver, transaction hash/logical-time string, UTC chain/observation times, decimal-string nano, decoded comment and explicit acceptance evidence. No order allocation. Full codes remain in payment links/fixtures; lens suffixes remain display-only.

## TON result: accepted inspection probe

Evidence date: 2026-11-22. See [probe sources, raw field mappings and commands](../probes/ton/README.md). Worker source commit is recorded above; manager reran offline checks before integration.

- **Live-tested by worker:** anonymous testnet v3 reads verified 40 contiguous account records across two pages, matching predecessor hashes and logical times. Observed API header `1.3.0`; Swagger `1.2.6`. This proves a bounded account window, not full durable watcher recovery.
- **Live captured fixture:** incoming native value `1050000000` nano with generic comment `Yes`; [sanitized raw excerpt](../probes/ton/fixtures/live-generic-comment.json) preserves query/time provenance. This is not a Till-coded payment and not a transfer to our own configured seller.
- **Source-inspected:** pinned TON deep-link/address/transaction documentation and Tonkeeper link parser. Both candidate link formats retain exact nano and the full code. Actual Telegram-to-wallet handoff remains unverified.
- **Offline/mock-tested:** manager reran all six standard-library unit tests successfully, both fixture replays, and exact 0.5-GRAM link generation. Synthetic fixture `TILL-7F3K9Q2M6R8X` is explicitly fabricated. No manager live query was needed to repeat these checks.
- **Safety:** fixed testnet HTTPS endpoint, rejected redirects, bounded page/response sizes, no credentials or signing. Mainnet/custom endpoint refusal is tested using mocked HTTP, not mainnet requests.

Important interpretation: successful incoming evidence does not prove balance retention; the real fixture has onward contract actions. The narrow inspection profile rejects skipped compute, absent/failed action, incomplete metadata and unknown payloads. Do not copy it into production as a complete wallet-settlement policy. Full checkpoint recovery, changing-head/empty-account scenarios, target seller wallet behavior and trace/BOC policy remain open.

## Manual and credential boundaries

- Obtain a Till-owned public testnet receiver and phone/app versions from the operator before wallet handoff. Verify receiver, remainder and full comment in testnet mode without signing; signing any transfer requires a separately authorized operator action.
- A genuine Till-coded receipt fixture requires that operator test; do not relabel the generic receipt or synthetic fixture as end-to-end Till evidence.
- If anonymous chain access returns 401/403, stop before authenticated use. No existing credential was searched or read by the TON probe.
- Deepgram service latency is blocked on operator credentials/real speech; G2/simulator observations await the Even report and any required manual steps. Do not infer success from the catalogue or a build.

## STT result: accepted offline harness, live transcription blocked

Worker evidence date: 2026-11-22. [Findings and primary sources](../probes/stt/FINDINGS.md), [run instructions](../probes/stt/README.md). Branch `t3/deepgram-streaming-probe`; worker commit recorded above was integrated as `bcf00855789a7fb6a665266d40c4285e0d5a03a3` before manager fixes.

- **Source-inspected:** Deepgram binary-audio/text-control streaming contract, raw-vs-container query requirements, endpointing/finalization, interim lag method and SDK reconnect behavior. JS SDK 5.20.0 is pinned; Python SDK 7.19.0 metadata was inspected only. No production Python client was run.
- **Offline/mock-tested:** worker's 22 tests passed on manager rerun; `npm ci --ignore-scripts --no-audit --no-fund` and real-time-paced synthetic-tone run passed. No recognizer was involved: the server returns scripted mock transcripts. Vendor timing targets and mock timing values are not Till performance results.
- **Manager corrections:** forbid format overrides through extra query parameters; remove the unverified float-to-linear32 mapping; restrict streaming to raw s16le with known cadence, valid pacing and aligned samples; require audio/final output/no reported errors before performance eligibility. All 25 updated tests passed. Container query construction is separate from supported raw streaming.
- **Audio handoff:** candidate 16 kHz/s16le/mono comes from Even documentation, not observed G2 capture. Supplied manifests distinguish simulated, doc-claim and unknown formats; size/cadence remains unknown for actual G2. A verified manifest needs independent device/simulator evidence and must identify its source.
- **Credential boundary:** default live-run invocation was checked to return BLOCKED without reading a key. The authorized live branch, actual recognition quality, account model availability, close codes, quotas and p50/p95 latency remain untested. No Deepgram or Even call was made by this worker.
- **Environment:** worker and manager independently confirmed Python 3.11.2 venv creation fails with unavailable `ensurepip`; no system installation attempted. Node harness success does not validate Python backend setup.

Before live transcription, the manager/operator must supply an authorized key through a secure mechanism, a real speech sample with exact manifest and source, and decide applicable service data-retention/`mip_opt_out` settings after reading their documentation. Stop before this gate until those inputs/authorization exist. Fallback Whisper/Flux and Python SDK versus raw client selection remain verification work, not silently enabled alternatives.
