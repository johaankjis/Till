# 6. Voice contract

Full-MVP target: G2 raw audio → authenticated backend WebSocket → Deepgram → final transcript → Claude → validated draft → seller tap → order. Audio format, actual events and STT compatibility require Day 1 verification. Push-to-talk starts on tap and stops on another tap or 1.5 seconds of backend-detected silence. Do not silently resample an unknown format.

Deepgram streaming is primary; buffered Whisper is an optional fallback only after explicit configuration and dependency validation. Target final transcript <700 ms, parse <1,200 ms, confirm <2.5 seconds after speech; these are unverified targets. Record timings without logging credentials or customer audio by default.

Milestone 1 [STT findings](../probes/stt/FINDINGS.md) source-inspected Deepgram's streaming controls and exercised the pinned JS SDK against a local mock. All resulting timings are mock instrumentation evidence, not transcription latency. The pinned official [Even ASR template](../g2-app/FINDINGS.md) documents PCM 16 kHz/s16le/mono; physical capture/chunk cadence remains unobserved. Simulator docs claim 100 ms/3200 bytes, not verified on a running simulator and not a physical G2 measurement. Use the [cross-probe manifest mapping](14-integration-validation.md), keeping unknown facts null and never silently overriding rate/encoding. Deepgram endpointing/finalization and Till's 1.5-second push-to-talk stop are separate decisions. The original probe remains unchanged. M3 uses a separate Python adapter; its external behavior and optional Whisper fallback remain unverified live.

## Milestone 3 implementation scope

The application supports an explicit offline voice mode while preserving M2's hardcoded fallback. Scripted STT emits partial/final transcripts; a deterministic simulated parser resolves a current seller customer and creates an ephemeral proposal. No order or Telegram request is created until a separate confirmation. Disconnect, correction/relisten, discard and OS exit clear unfinished voice state. Stage metrics carry simulation provenance. See [shared interfaces](17-milestone-3-contracts.md) and [M3 results](18-milestone-3-results.md) for combined UI evidence.

Python Deepgram streaming and Claude tool-output adapters are implemented and mock/loopback tested; no authorized vendor recognition or Claude call has been made. Default composition reads no service credentials. Optional live composition requires explicit `create_app(voice_parser=..., voice_stt_factory=..., verified_live_voice=True)` injection plus measured capture format and frontend native gate. There is no environment switch that discovers keys. Offline selection remains isolated from injected live providers. M3 payment services remain mock testnet; M4 can independently configure testnet-demo payments through the [operator entrypoint](21-live-demo-setup.md), keeping speech offline unless separately approved/configured.

Audio is candidate s16le/16 kHz/mono, bounded to 64000 aligned bytes per frame, 960000 bytes / 30 seconds per recording. Next tap, 1.5 seconds of PCM silence after speech, or the hard deadline stops capture. Backend silence uses an uncalibrated peak threshold (300 signed sample units), not verified device VAD. The default application refuses native audio until explicitly configured/verified. Deepgram finalization now requires an explicit final `from_finalize` acknowledgement after callback delivery; absent acknowledgement or a provider failure rejects the attempt rather than accepting a potentially truncated correction. Real acknowledgement behavior remains a live gate. `mip_opt_out=true` is the adapter default, subject to operator review of account terms. Whisper is an explicit unavailable adapter until separate configuration/dependency validation; no fallback is silently substituted.

The offline grammar accepts digit amounts, number words zero through twenty and point/digit-word decimals, current `@name`/`at name`/`to name`, and explicit last corrections. It is not a general speech recognizer or Claude-quality assessment. “Twelve, no, fifteen gram” extracts 15 but lacks a customer and cannot become a confirmable charge. “Twelve, no, fifteen gram to at Alex” proposes 15 GRAM to the registered customer. Unknown symbols, other currencies and ambiguous commands fail closed. Voice cancel/total intents remain future full-MVP contracts below; M3 enables charges only, with existing typed commands for the payment flow.

## Parser contract

The parser returns tool fields:

```json
{
  "amount_decimal":"0.5",
  "asset":"GRAM",
  "customer_username":"alex",
  "intent":"charge"
}
```

Strict schema: object, no extra properties, all four fields required. `amount_decimal` and `customer_username` are strings or null; asset is only `GRAM`; intent is `charge`, `cancel`, `total_today`, or `unknown`. Do not include menu computation or manual payment matching in MVP.

Tool `create_charge` input schema:

```json
{
  "type":"object",
  "additionalProperties":false,
  "properties":{
    "amount_decimal":{"type":["string","null"]},
    "asset":{"type":"string","enum":["GRAM"]},
    "customer_username":{"type":["string","null"]},
    "intent":{"type":"string","enum":["charge","cancel","total_today","unknown"]}
  },
  "required":["amount_decimal","asset","customer_username","intent"]
}
```

Prompt requirements: use the last explicit correction; never invent an amount or customer; return ordinary decimal text with no exponent or separators; reject unsupported currencies; resolve names only against this seller's known customers. A null/ambiguous customer cannot create a draft. Fuzzy alternatives are optional, always seller-scoped and subject to explicit confirmation.

## Exact amount validation

Accept only decimal text fully matching `[0-9]+(?:\.[0-9]{1,9})?`, with positive value. Reject signs, whitespace, exponents, commas, NaN, infinity, zero, negative values, excess precision and excessively long input (maximum 32 characters). Split at the decimal point, pad fraction to nine digits, and construct `whole * 1_000_000_000 + fraction` with integers. Never round, truncate or pass through binary float. Example: `"0.125"` → `"125000000"` nano.

Check signed SQLite integer bounds and `MAX_ORDER_NANO` (initially `20000000000`, 20 GRAM) before confirmation and again at order creation. Return validation errors for seller correction. JSON API amounts use decimal-string nano; display formatting is separate and exact.

## Customer and intent rules

Every MVP charge requires an unambiguous current username for a customer who joined this seller through the bot. Telegram ID is authoritative; username is not a stable identity. Revalidate membership and selected username at confirmation. Amount-only speech prompts for a customer; username-less users and scan-to-claim open tabs are stretch scope.

`cancel` applies only to the full-code selected pending/underpaid order; without selection ask the seller to select one. `total_today` returns Dubai completed-sales totals. Disconnect discards unconfirmed drafts; repeated confirmation of a committed draft is idempotent. No `match_last_payment` command, menu prices or other assets in MVP.
