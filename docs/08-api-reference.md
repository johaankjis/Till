# 8. API contract

All nano JSON values are decimal strings. UTC timestamps use RFC 3339; stored engine timestamps have whole-second precision. Milestone 2 implements `/pair`, `/ws`, `/health`, `/seller/today`, `/orders/{code}`, `/pay/{code}` and authenticated mock-only `/demo/messages` / `/demo/transactions`. `/seller/sticker.png` remains planned. M4 adds authenticated `GET /seller/readiness`, mode-labelled health/snapshots and `POST /telegram/webhook` only in the explicitly configured testnet-demo composition. The webhook checks the secret header before parsing and accepts private-chat onboarding only; it is disabled in mock mode. Demo endpoints return 404 in testnet-demo. See [live setup](21-live-demo-setup.md). M3 adds authenticated voice/listen handlers over the existing WebSocket; since M8 they produce form proposals only. See [shared thin-flow contract](15-milestone-2-contracts.md) and [results](16-milestone-2-results.md).

For Milestone 2 send `{type:"prepare_charge"}` rather than audio/listen messages. The server issues the documented `confirm` frame with hardcoded `amount_nano:"500000000"` and customer `alex`; only explicit confirmation creates the order. The server reuses this contract's authentication/snapshot/cancel/discard/total messages. All snapshots and mock endpoint results carry `simulation:true`. Live payment application mode is disabled. M3 voice providers can be explicitly constructor-injected behind a verification gate; the default remains offline, with no key discovery.

## Authentication

One demo seller is provisioned by a local administrative command; no public seller-creation or setup page. The command issues a one-use six-digit pairing code valid for five minutes, displays it locally and stores only its hash. Only one outstanding code is enabled for this MVP. Five failed attempts invalidate it; global rate limit: five attempts per minute, including unknown codes. Successful consumption is atomic.

`POST /pair` at `2026-11-23T08:00:00Z` with `{"pairing_code":"123456"}` exchanges a valid code for `{"session_token":"<opaque token>","expires_at":"2026-11-24T08:00:00Z"}`. Tokens contain 256 random bits, are stored hashed, expire 24 hours after issue and can be revoked by local administration. Failed pairing returns a generic error without identifying sellers. Tokens and codes must be redacted from logs.

Private HTTP endpoints use `Authorization: Bearer <token>` and derive seller identity from the token. Never accept caller-supplied seller identity as authorization. Check expiry/revocation on commands and close expired/revoked WebSockets. Public endpoints expose no usernames, chat IDs, membership or session data. HTTPS/WSS is required outside localhost; enforce configured CORS and WebSocket origin allowlists. Validate Telegram's webhook secret header; do not log credentials.

## HTTP

| Method | Path | Access and result |
|---|---|---|
| POST | `/pair` | Public, rate-limited token exchange |
| GET | `/seller/sticker.png` | Authenticated seller's onboarding QR |
| GET | `/seller/today` | Authenticated `{business_date, timezone, count, total_nano}` |
| GET | `/pay/{code}` | Public page for full code; current remainder and terminal state |
| GET | `/orders/{code}` | Public minimal status: `{code, seller_name, status, amount_nano, received_nano, remaining_nano, extra_nano, expires_at}` |
| POST | `/telegram/webhook` | Telegram secret-header authentication |
| GET | `/health` | Public liveness, no credentials or customer data |

Public order lookup uses full codes only. `remaining_nano = max(amount_nano - received_nano, 0)`; terminal orders never offer a Pay button even if remainder is positive. `extra_nano = max(received_nano - amount_nano, 0)` covers allocated overpayment only. Unallocated later transfers appear as separate seller problems.

## WebSocket `/ws`

First frame within five seconds must be `{"type":"authenticate","token":"<session token>"}`. No query-string tokens. Reject commands/binary audio until authenticated; authentication failure closes the connection. Register the connection and read/broadcast snapshots in the same serialized application flow so initial hydration cannot race committed updates.

Client messages:

```jsonl
{"type":"listen_start","simulation":true,"simulation_text":"Twelve gram to at Alex"}
{"type":"listen_stop"}
{"type":"confirm","draft_id":"draft-example"}
{"type":"cancel","code":"TILL-7F3K9Q2M6R8X"}
{"type":"discard_draft"}
{"type":"next_match","draft_id":"draft-example"}
{"type":"request_snapshot"}
{"type":"request_total"}
```

M3 requires explicit `simulation:true` for offline voice or `simulation:false` for a separately configured native session. Audio format is `{encoding:"s16le",sample_rate:16000,channels:1,sample_width_bits:16}`; wait for the server `listening` acknowledgement before sending binary PCM. Frames are nonempty/even and at most 64000 bytes, with a 960000-byte/30-second total cap. Server frames include `listening`, `transcript` (`is_final`, `text`), `processing`, `voice_proposal` (since M8; M3 sent `confirm`) and `voice_metrics`. Voice events carry a `voice_id`, and transcript/proposal/metrics carry simulation provenance. `listen_stop` finishes once. Errors discard unsafe transient state. Voice supports charge proposals only; parsed voice cancel/total and `next_match` remain deferred. See the M8 section below.

Full-MVP selection design: `listen_start` accepts optional `selected_order_code` (full code), capturing the client's current selection as voice-command context; omit it from idle. A parsed cancel intent uses only that captured, authorized selection. Binary audio is accepted only between listen start/stop. Unknown, stale or foreign draft/order IDs are rejected, except an already committed confirmation for this seller returns current state without creating or sending a second order. Confirmation consumes the current validated draft once. Drafts are transient and discarded on disconnect; durable order `draft_id` protects already committed confirmations. Navigation is local and never changes payment allocation. `request_total` returns a snapshot whose `today` field drives the total screen.

The approved [action menu](07-glasses-ui.md) reuses these commands; no new endpoint is required. A menu request while recording sends `listen_stop` and waits for the parse result before opening the appropriate menu. `discard_draft` invalidates transient capture/parsing/draft state and returns to idle; late parser output from invalidated work must be ignored. It never changes a persisted order. Snapshot/total requests leave unconfirmed drafts intact. Menu cancellation retains the full code captured on entry and requires explicit confirmation; the backend revalidates its current state. OS exit stops local capture/discards transient work and closes the socket when the host exits; it never implicitly cancels payment orders. Hardware input validation is required before implementing the gesture/menu mapping.

### M7C merchant additions ([docs52](52-m7c-implementation-notes.md), spec [docs49](49-m7b-m7d-implementation-plan.md) §2)

All four additions are additive and backward compatible. The server advertises them in every snapshot as `"capabilities":["prepare_params","customers","list_orders","get_order"]`. A client must read that marker from the current snapshot and send none of the commands below to a server without it.

```jsonl
{"type":"prepare_charge","customer_id":1002,"amount_nano":"1500000000"}
{"type":"list_orders","before":"<opaque next_before>","limit":20}
{"type":"get_order","code":"TILL-7F3K9Q2M6R8X"}
```

- **`prepare_charge {customer_id?, amount_nano?}`.**
  - Without parameters it behaves exactly as before.
  - `customer_id` must be an integer registered to this seller with a username; `amount_nano` must be a canonical decimal string `0 < amount <= 20000000000`.
  - A missing field uses today's default for that field only. An invalid field returns `error "Invalid customer"` / `"Invalid amount"` (fixed text, never echoed) and leaves no usable draft.
  - The reply is the existing `confirm` frame with the server-resolved terms, and `confirm {draft_id}` creates exactly those terms.
- **`snapshot.customers`.** `[{customer_id, username}]`: seller-scoped, non-null usernames, ordered by username, at most 50 entries, no chat ids.
- **`list_orders` → `orders_page`.** Reply: `{"type":"orders_page","before":<request cursor|null>,"orders":[...],"next_before":<cursor|null>}`.
  - Read-only and seller-scoped, newest first across business days, by `(created_at, code)`.
  - `limit` defaults to 10 and is clamped to 1..20.
  - Orders have the snapshot order shape without `telegram_chat_id` / `telegram_message_id`.
  - Errors: `error "Invalid cursor"` / `"Invalid page request"`.
- **`get_order` → `order_detail`.** Reply: `{"type":"order_detail","order":{...},"reconciliation":R}`.
  - `R` is `{"kind":"standard"}`, `{"kind":"delayed_confirmation","chain_time","processed_at"}` or `{"kind":"allocation_correction","chain_time","observed_at","corrected_at"}`.
  - An unknown code, or another seller's order, returns `error "Unknown order"`.
  - Display only: no command creates, approves or applies a correction.

`list_orders` and `get_order` work while the watcher is unhealthy. `prepare_charge` and `confirm` keep the watcher-must-be-healthy refusal.

### M8 voice proposal ([docs57](57-m8-backend-voice-notes.md), plan [docs56](56-m7d-closeout-and-m8-plan.md) §3.1)

The snapshot capability list gains `"voice_proposal"`: `["prepare_params","customers","list_orders","get_order","voice_proposal"]`. `snapshot.voice.live_configured` is unchanged.

When a voice interaction finishes, the server sends a form proposal **instead of** a `confirm` frame:

```json
{"type":"voice_proposal","voice_id":"<id>","transcript":"Charge Johaan zero point three grams",
 "customer":{"customer_id":1005,"username":"johaan_jis"},"amount_nano":"300000000",
 "candidates":[],"message":null,"simulation":false}
```

- `customer` is `{customer_id, username}` or null. `amount_nano` is a decimal string or null. `candidates` holds at most 5 `{customer_id, username}` entries from this seller's roster, offered when a spoken name matches several customers. In that case `customer` is null.
- **Partial proposals are valid.** For example, only the amount, with `message:"Say which customer to charge"`; or candidates, with `"Several customers match; pick one"`.
- **A refusal** has every field null and empty, plus a seller-safe `message`. The client must leave the form unchanged. Refusals cover another currency, a cancel/total/unknown intent, an invalid, zero or over-20-GRAM amount, an unknown customer, and nothing usable.
- **Provider, transport and malformed-output failures** keep the existing `{"type":"error","stage":"voice","voice_id":...,"message":...}` frame. Its message is the seller-safe `VoiceError` text, for example "Charge parser timed out".
- **A proposal is never a draft.** `confirm {draft_id}` accepts only the draft that `prepare_charge` stored on the same connection. Any other id, including a `voice_id`, a draft from another connection or a draft replaced by `listen_start` / `discard_draft`, returns `{"type":"error","message":"Unknown or discarded draft"}`. To charge, the client puts the proposal into the New Charge form and sends `prepare_charge {customer_id, amount_nano}`. The server re-validates both and replies with the usual `confirm` card. Only an explicit `confirm {draft_id}` then creates the order.
- **Mixed versions.** An M7 client ignores the unknown `voice_proposal` frame. It can no longer create an order by voice; this is an intended safety tightening. The M3 voice-`confirm` path is removed.

Server transient messages:

```jsonl
{"type":"transcript_partial","text":"half a gram to at alex"}
{"type":"confirm","draft_id":"draft-example","amount_nano":"500000000","asset":"GRAM","customer":"alex","alternatives":[]}
{"type":"error","message":"Name a customer linked to this seller"}
```

After authentication, after each committed seller-visible change and on explicit request, send a full snapshot:

```json
{
  "type":"snapshot",
  "server_time":"2026-11-23T08:01:00Z",
  "business_date":"2026-11-23",
  "timezone":"Asia/Dubai",
  "watcher":{"status":"healthy","last_checked_at":"2026-11-23T08:00:59Z"},
  "today":{"count":0,"total_nano":"0"},
  "open_orders":[{
    "code":"TILL-7F3K9Q2M6R8X","display_ref":"…2M6R8X",
    "customer":"alex","status":"underpaid",
    "amount_nano":"500000000","received_nano":"300000000",
    "remaining_nano":"200000000","extra_nano":"0",
    "created_at":"2026-11-23T08:00:00Z",
    "expires_at":"2026-11-23T08:10:00Z","paid_at":null
  }],
  "recent_terminal_orders":[],
  "problems":[]
}
```

`open_orders`: all pending/underpaid orders, newest first with full-code ascending tie-break. `recent_terminal_orders`: all terminal orders transitioned on the current Dubai business day; same order fields plus `cancelled_at` and derived `terminal_at`. `problems`: unallocated payments observed that business day, with `payment_id`, `kind` (ledger classification), full `referenced_code` if available, collision-safe `display_ref` (null without a valid code), `amount_nano`, `observed_at`; also expired/cancelled orders with accepted partial funds (`kind: partial_closed`), keyed by full code. Include unresolved `telegram_error` order problems (`kind: delivery_error`, code and redacted message) regardless of creation date. Older payment problems remain in the ledger; the MVP lens is not a full reconciliation interface. No event replay or separate open-order endpoint.

Watcher states are `healthy`, `catching_up`, `error`; reject new listens/confirmations unless healthy. Report offline/catching-up explicitly. Already-created orders retain normal expiry semantics during outages. A fresh snapshot restores current state, not historical celebration animations. Client selection uses full code, is preserved when present, otherwise falls back to the newest open order. Display reference suffixes extend on collision across the entire snapshot navigation list. Daily total uses `paid_at`, never received wallet balance.

## Telegram

`/start s_<seller_id>` idempotently upserts customer and membership using Telegram's numeric user ID; refresh username/chat ID from verified bot updates. `/start` without a seller gives instructions. `/help` explains testnet-only payment. Confirm API messaging permissions during integration.

Send a request after confirmed order creation; persist chat/message IDs. On partial payment edit the request with current remainder; on paid/expired/cancelled state remove the Pay button and update status. Retry persisted `telegram_sync_pending` work, including after restart; clear it and `telegram_error` only after successful synchronization if status and accepted amount still equal the sent state. Otherwise leave pending and synchronize again. Initial send errors are visible seller problems; an order exists independently of delivery success. Before a retry, read current order state, never deliberately send an outdated Pay request for a terminal order. State may change while Telegram is in flight; the page always rechecks current eligibility. Exactly-once Telegram delivery across a crash is not promised: a retry can duplicate a message, but both links identify the same order and cannot create another sale. Avoid a separate receipt message in MVP.
