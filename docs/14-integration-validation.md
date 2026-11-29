# 14. Milestone 1 integration evidence

Historical M1 evidence follows. [Milestone 2 results](16-milestone-2-results.md) supersede Python environment and frontend toolchain status and add simulated application integration; external manual gates remain open.

Base: `c8268b2460356904c1e17ceeb36ca3b7a29e5c59`, clean manager checkout verified before launch. Preserve original pre-hackathon baseline `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d` and disclose probe work separately. All three workers returned and their probe commits were reviewed and integrated. External validation is partial: real simulator/device, authenticated transcription and operator wallet gates remain blocked; those integrations have not passed end to end.

## Orchestration and ownership

T3 capability discovery advertised child/cross-provider tasks with no constraints for the requested instances. Each launch used T3 `isolation: worktree`; no shell-created child checkout or model substitution. Launch/thread metadata confirmed:

| Probe | Actual instance / model | Isolated worktree | Worker commit |
|---|---|---|---|
| Even Hub | `antigravity` / `gemini-4-neon` | `/home/node/.t3/worktrees/Till/t3-8a5328aa` | `12feadb2c9e93fdeba51d2c1524e96a22d17960c` |
| STT | `claudeAgent` / `claude-sonnet-5-5` | `/home/node/.t3/worktrees/Till/t3-bfc36334` | `5696b7364bde12e2dbc987af0354a4f79f8493e1` |
| TON | `codex` / `gpt-6.2-sol` | `/home/node/.t3/worktrees/Till/t3-b7bbc0d3` | `d967689172d86793ccebfdd9e15d7dfec88a1743` |

Threads:

- Even Hub: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A34fbd2ab-e2ae-4745-a896-06be4ae3d107%3Adelegate-task%3A459c8834-4c4d-4e5e-a3fe-55c3445276ad>
- STT: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A34fbd2ab-e2ae-4745-a896-06be4ae3d107%3Adelegate-task%3A78a6e625-5845-42da-8b26-811439d9346d>
- TON: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A34fbd2ab-e2ae-4745-a896-06be4ae3d107%3Adelegate-task%3Afb221ff1-20d7-4b50-87d8-c166039d1b08>

Workers own only `g2-app/`, `probes/stt/`, and `probes/ton/`, respectively. Manager reviews and integrates commits and owns shared documentation. No production backend, signing keys, transfers, mainnet, push or deployment are authorized by these probes. Stop before unavailable credentials or manual wallet/device interaction.

## Shared probe interfaces

- Every claim records source URL, retrieval date, exact version/commit where available, evidence method and status: source-inspected, offline/mock-tested, locally-executed, live-tested, or blocked. Locally executed tool commands are not live external-service/device evidence. Unknown versions remain unknown.
- Audio handoff records encoding, sample rate, channels, sample width, frame duration/bytes and provenance. Source inspection supports candidate format choices; only actual capture can verify the format for that source. No implicit resampling or browser-mic evidence presented as G2 capture.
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
- Deepgram service latency is blocked on operator credentials/real speech. Real G2/simulator observations are blocked on a supported desktop/device; the Even worker returned source/mock evidence only for those APIs. Do not infer success from the catalogue or a build.

## STT result: accepted offline harness, live transcription blocked

Worker evidence date: 2026-11-22. [Findings and primary sources](../probes/stt/FINDINGS.md), [run instructions](../probes/stt/README.md). Branch `t3/deepgram-streaming-probe`; worker commit recorded above was integrated as `bcf00855789a7fb6a665266d40c4285e0d5a03a3` before manager fixes.

- **Source-inspected:** Deepgram binary-audio/text-control streaming contract, raw-vs-container query requirements, endpointing/finalization, interim lag method and SDK reconnect behavior. JS SDK 5.20.0 is pinned; Python SDK 7.19.0 metadata was inspected only. No production Python client was run.
- **Offline/mock-tested:** worker's 22 tests passed on manager rerun; `npm ci --ignore-scripts --no-audit --no-fund` and real-time-paced synthetic-tone run passed. No recognizer was involved: the server returns scripted mock transcripts. Vendor timing targets and mock timing values are not Till performance results.
- **Manager corrections:** forbid format overrides through extra query parameters; remove the unverified float-to-linear32 mapping; restrict streaming to raw s16le with known cadence, valid pacing and aligned samples; require audio/final output/no reported errors before performance eligibility. All 25 updated tests passed. Container query construction is separate from supported raw streaming.
- **Audio handoff:** candidate 16 kHz/s16le/mono comes from Even documentation, not observed G2 capture. Supplied manifests distinguish simulated, doc-claim and unknown formats; size/cadence remains unknown for actual G2. A verified manifest needs independent device/simulator evidence and must identify its source.
- **Credential boundary:** default live-run invocation was checked to return BLOCKED without reading a key. The authorized live branch, actual recognition quality, account model availability, close codes, quotas and p50/p95 latency remain untested. No Deepgram recognition request or Even device API invocation was made by this worker.
- **Environment:** worker and manager independently confirmed Python 3.11.2 venv creation fails with unavailable `ensurepip`; no system installation attempted. Node harness success does not validate Python backend setup.

Before live transcription, the manager/operator must supply an authorized key through a secure mechanism, a real speech sample with exact manifest and source, and decide applicable service data-retention/`mip_opt_out` settings after reading their documentation. Stop before this gate until those inputs/authorization exist. Fallback Whisper/Flux and Python SDK versus raw client selection remain verification work, not silently enabled alternatives.

## Even result: accepted scaffold/API probe, simulator/device blocked

Evidence date: 2026-11-22. [Pinned sources and findings](../g2-app/FINDINGS.md), [desktop/device runbook](../g2-app/README.md), [audio evidence audit](../g2-app/audio-handoff-manifest.json). Branch `t3/probe-g2-sdk`; worker commit recorded above was integrated as `6c93de9df7c6ef32de53629b1ad6a66487cbda87`.

- **Source-inspected:** official minimal/ASR templates at `8cb01354f5ee914c5fab97d06e6d13b28eeb5815`, SDK 0.0.16, CLI 0.2.0 and simulator 0.9.5. ASR documents headerless PCM s16le/16 kHz/mono, startup-page prerequisite, `audioControl` and `audioEvent.audioPcm`. The official ASR STT client is a stub; its client-side key pattern is explicitly excluded from Till.
- **Offline/mock-tested:** manager reran all eight tests using the actual SDK over mocked native transport. Text-container serialization, zero-valued click routing, scroll/exit and number-array/base64 PCM decoding pass. Audio events must not be defaulted to clicks when no input envelope exists. No actual lens rendering or physical touch event was observed.
- **Locally executed:** manager reran locked install, typecheck, build and `.ehpk` packaging successfully on Node 24.22.2/npm 11.19.1. CLI artifact/QR operations do not establish portal acceptance or simulator compatibility. SDK declares companion app floor 2.2.10; real app compatibility remains to test.
- **Blocked:** manager reproduced `libgdk-3.so.0` loader failure and the 11 missing GTK/WebKit/ALSA libraries. No simulator rendering, input/audio capture, glyph check, hardware BLE/lock behavior or portal login was attempted. No system libraries were installed.
- **Source confidence:** the Even worker initially received HTTP 403. The manager follow-up below directly fetched full QA/background/device pages with HTTP 200, superseding index-only evidence. Source verification is not a physical device test or an actual portal submission outcome.
- **Dependencies:** read-only manager npm audit confirms five development-toolchain affected packages in the template-aligned Vite 5/Vitest tree. No advisories were reported with dev dependencies omitted, or for the STT lock. This is registry audit evidence, not proof of exploitability or absence of vulnerabilities. Reassess patched versions before production/LAN exposure; no dependency version was changed.

## Cross-probe audio handoff decision

The Even file is an evidence audit, not the scalar stream manifest accepted by `probes/stt/src/manifest.mjs`. Before connecting probes, translate deliberately:

| STT field | Even audit mapping / required evidence |
|---|---|
| `manifest_version` | `1` for STT schema; do not pass Even `schema_version` through |
| `encoding`, `sample_rate_hz`, `channels`, `sample_width_bits` | Corresponding `audio_contract.*.value` fields; retain candidate status |
| `container`, `byte_order` | `none`, `little` from pinned ASR headerless s16le contract; source evidence only |
| `frame_duration_ms`, `frame_bytes`, `frame_size_observed` | Physical G2 facts unknown: use null, not the string `unknown`. Simulator docs claim 100 ms / 3200 bytes; do not substitute them for physical G2 measurements |
| `status`, `provenance` | `candidate` / `doc-claim` for template/package facts. Only captured device/simulator evidence can justify verified status for that exact source |
| `conversion` | `{applied:false,steps:[]}`; no resampling/downmix performed |

Current documented formats agree at the candidate level, but no cross-probe live audio path exists. An unknown frame cadence correctly prevents the STT streaming harness from running. Frame size may vary on hardware; record observed range/count and distinguish capture cadence from any explicitly declared rebuffering cadence. The Even scaffold passively counts injected audio; it does not enable the mic or collect arrival timestamps. A manual mic-enabled follow-up is needed before providing a verified capture manifest.

## Milestone 2 decision and manual gates

The user approved reserving root double-tap for OS exit and designing an explicit action menu. The directly fetched QA page confirms the system-dialog requirement. [Glasses UI](07-glasses-ui.md) now specifies the contextual menu, safe default focus, targeted order-cancel confirmation and reuse of existing commands. Long press is the proposed entry gesture; its release is ignored. Hardware input/native-menu validation remains required before implementation, and no production menu has been implemented.

The user directed continued checks that do not require a receiver, phone, wallet or simulator/device. Those checks are recorded below. Public testnet receiver/tool availability, supported desktop/G2 access and separately authorized Deepgram credentials/speech input remain unavailable. No signing, deployment or credential access proceeds from this report.


## Prerequisite-free follow-up (manager, 2026-11-22)

Starting checkout `d558992517de0cae1a3c936c9993a2563ba8c69c` was clean. No new worker, credential, wallet interaction, device or dependency installation was needed.

- **Direct primary-source inspection:** [App Submission & QA Guidelines](https://hub.evenrealities.com/docs/ship/app-submission), updated 2026-10-09, explicitly requires root double-tap system exit mode 1; direct OS dialog or an exit-menu item calling it are documented patterns. This resolves the index-only evidence gap. The user's selected direct exit + separate action menu is documented; no portal submission was attempted.
- **Lifecycle correction:** [Background & Lifecycle](https://hub.evenrealities.com/docs/build/background-lifecycle), updated 2026-06-22, says Android WebView **may** be suspended under memory pressure; capture stops **if suspended**. iOS state survives per the docs, and sockets typically hold. The QA page distinguishes Beta locked-phone operation from QR Local Testing, which cannot validate it. Earlier blanket claims that every Android lock stops capture were too strong and have been corrected. Actual device behavior remains untested.
- **Audio source confirmation:** [Device APIs](https://hub.evenrealities.com/docs/build/device-apis), updated 2026-08-29, directly documents PCM 16 kHz/s16le/mono and long-press/release events. It supplies no physical frame cadence. HTTP 200 alone is insufficient evidence: portal `llms.txt` and `sitemap.xml` returned a short HTML shell, not useful indexes, and were not treated as documentation indexes.
- **Offline cross-probe check:** two new tests translate the integrated Even audit into an STT candidate manifest, preserve null unknown hardware cadence, reject streaming before connection, and pass simulated 100-ms/3200-byte chunks through the local mock. All **27** STT tests pass. The 100-ms chunk claim remains simulator documentation, not observed simulator or G2 audio. No transcription performance number was measured.
- **Read-only lockfile audits:** `npm audit --package-lock-only --ignore-scripts --json` reports five affected G2 development packages; exit 1 denotes findings, not a failed scan. Omitting dev dependencies reports none (exit 0); the STT lock also reports none (exit 0). No audit fix, dependency upgrade or server launch was performed. Counts describe affected packages, not five distinct vulnerabilities or verified exploits.
- **Deepgram opt-out semantics:** the [Model Improvement Partnership Program](https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program.md) explicitly documents `mip_opt_out=true` for excluding a request from model improvement and says opted-out data is retained only for processing. Streaming reference defaults it to false. This is a vendor statement, not independently observed retention. The current live runner does not set the flag; before any authorized live run, explicitly configure the chosen policy (recommended: opt out), review actual account terms, and use consented test speech. No customer audio or key was accessed.

[Source hashes, audit scope and offline evidence summary](references/m1-public-source-checks.json) preserve retrieval provenance. These checks resolve public-documentation uncertainty, not manual/live-service gates. Python environment, actual G2/native simulator operation, genuine Till-coded receipt, wallet handoff, real STT latency and target-wallet settlement semantics still require their existing prerequisites.
