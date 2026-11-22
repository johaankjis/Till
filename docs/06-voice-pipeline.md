# 6. Voice contract

G2 raw audio → authenticated backend WebSocket → Deepgram → final transcript → Claude → validated draft → seller tap → order. Audio format, actual events and STT compatibility require Day 1 verification. Push-to-talk starts on tap and stops on another tap or 1.5 seconds of backend-detected silence. Do not silently resample an unknown format.

Deepgram streaming is primary; buffered Whisper is an optional fallback only after explicit configuration and dependency validation. Target final transcript <700 ms, parse <1,200 ms, confirm <2.5 seconds after speech; these are unverified targets. Record timings without logging credentials or customer audio by default.

Milestone 1 [STT findings](../probes/stt/FINDINGS.md) source-inspected Deepgram's streaming controls and exercised the pinned JS SDK against a local mock. All resulting timings are mock instrumentation evidence, not transcription latency. The pinned official [Even ASR template](../g2-app/FINDINGS.md) documents PCM 16 kHz/s16le/mono; physical capture/chunk cadence remains unobserved. Simulator docs claim 100 ms/3200 bytes, not verified on a running simulator and not a physical G2 measurement. Use the [cross-probe manifest mapping](14-integration-validation.md), keeping unknown facts null and never silently overriding rate/encoding. Deepgram endpointing/finalization and Till's 1.5-second push-to-talk stop are separate decisions. The production Python client and Whisper fallback remain untested; do not transplant the Node probe into the backend.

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
