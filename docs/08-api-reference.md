# 8. API reference

## 8.1 HTTP

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/sellers` | Create a seller `{display_name, wallet_address}` → `{id, pairing_code}` |
| `POST` | `/pair` | G2 app exchanges `{pairing_code}` for a session token |
| `GET` | `/sellers/{id}/sticker.png` | QR code for `https://t.me/<bot>?start=s_<id>` to print |
| `GET` | `/pay/{code}` | Customer payment page (amount, QR, wallet buttons) |
| `GET` | `/orders/{code}` | Order status (used by the pay page to show "Paid ✓") |
| `GET` | `/sellers/{id}/today` | `{count, total_nano}` |
| `POST` | `/telegram/webhook` | Telegram bot updates |
| `GET` | `/health` | Liveness check for the demo |

Sign in: Google sign in doesn't work inside the G2 WebView, so the G2 app pairs with a **6 digit pairing code** shown on a small seller setup page.

## 8.2 WebSocket `/ws?token=…`

Binary frames from the client are mic audio. Text frames are JSON.

**Client → server**
```json
{"type": "listen_start"}
{"type": "listen_stop"}
{"type": "confirm"}
{"type": "cancel"}
{"type": "next_match"}
{"type": "request_total"}
```

**Server → client**
```json
{"type": "transcript_partial", "text": "twelve gram to at al"}
{"type": "confirm", "amount": 12, "asset": "GRAM", "customer": "alex", "alternatives": ["alexk", "alina"]}
{"type": "waiting", "code": "TILL-7F3K", "amount": 12, "customer": "alex", "expires_at": "2026-12-03T14:21:00Z", "open_count": 1}
{"type": "paid", "code": "TILL-7F3K", "amount": 12, "customer": "alex", "extra": 0}
{"type": "problem", "kind": "underpaid", "code": "TILL-7F3K", "short_by": 2}
{"type": "problem", "kind": "unmatched", "amount": 12}
{"type": "total", "count": 14, "amount": 168}
{"type": "error", "message": "Didn't catch an amount"}
```

## 8.3 Telegram bot

| Trigger | Behavior |
|---------|----------|
| `/start s_<seller_id>` | Save the customer, link them to the seller, reply "You're set. Sam's Coffee can now send you payment requests." In open tab mode, also deliver the pending open order |
| `/start` | Generic welcome and how it works |
| `/help` | Three line explanation |
| order created | Send the request message with a **Pay** button to `/pay/{code}` |
| order paid | Edit the message to "Paid ✓ · TILL-7F3K" and send a receipt line |
| order expired | Edit the message to "Expired" |
| underpaid | "You sent 10 of 12 GRAM. [Pay remaining 2 GRAM]" |
