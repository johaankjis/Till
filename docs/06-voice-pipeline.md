# 6. Voice pipeline

This is the riskiest part of the build. Test it first.

## 6.1 Flow

```
G2 mic ─(raw audio frames)→ G2 app ─(WebSocket, binary)→ backend
backend → Deepgram streaming → final transcript
transcript → Claude (tool use, strict schema) → Charge JSON
Charge JSON → lens CONFIRM screen → tap to confirm → order created
```

## 6.2 Capture

* Start capture when the seller taps (push to talk). It's more reliable than an always on wake word and avoids recording customers.
* Stop on a second tap or after 1.5 s of silence (voice activity detection on the backend).
* Check the Even Hub ASR template for the exact audio format (sample rate, encoding) and pass it to Deepgram as is, so you don't resample.

## 6.3 Speech to text

* Deepgram streaming, with keyword boosting for `gram`, the seller's menu items and recent customer usernames.
* Fallback: send the buffered clip to Whisper when streaming fails.
* Usernames are the hard part ("at alex underscore k"). Mitigations:
  1. Match against customers who have started the bot for this seller (a small list).
  2. Fuzzy match the spoken name against that list, and show the best match on the confirm screen.
  3. A tap confirms and a swipe cycles through the next best matches.

## 6.4 Parser prompt (Claude)

System prompt:

```
You turn a street seller's spoken charge into JSON for a payment terminal.
Currency is GRAM unless the seller names another. Numbers may be spoken as words.
If the seller corrects themselves ("twelve, no, fifteen"), use the last value.
If a customer is named, return the closest match from KNOWN_CUSTOMERS or null.
If the menu is provided and items are named, compute the total from the menu.
Never invent an amount. If no amount can be determined, set amount to null.
```

Tool schema:

```json
{
  "name": "create_charge",
  "input_schema": {
    "type": "object",
    "properties": {
      "amount": { "type": ["number", "null"] },
      "asset": { "type": "string", "enum": ["GRAM"] },
      "customer_username": { "type": ["string", "null"] },
      "note": { "type": ["string", "null"] },
      "intent": { "type": "string", "enum": ["charge", "cancel", "total_today", "match_last_payment", "unknown"] }
    },
    "required": ["amount", "asset", "customer_username", "intent"]
  }
}
```

Context passed with every call: `KNOWN_CUSTOMERS` (usernames that started the bot for this seller) and `MENU` (optional, stretch).

## 6.5 Voice commands

| Say | Intent |
|-----|--------|
| "twelve gram to at alex" | charge |
| "two lattes for alex" (with a menu) | charge |
| "twelve gram" | charge (open tab, stretch) |
| "cancel" | cancel the current pending order |
| "today's total" | total_today |
| "match last payment to alex" | match_last_payment |

## 6.6 Latency budget

| Step | Target |
|------|--------|
| End of speech → final transcript | under 700 ms |
| Claude parse | under 1,200 ms |
| Confirm screen on the lens | under 2.5 s after the seller stops talking |
| Customer pays → lens shows paid | under 8 s (dominated by block time and polling) |

Log every stage with timestamps from day 1 so you know where time goes.
