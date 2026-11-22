# 5. Payment flow

## 5.1 Units

* 1 GRAM = 1,000,000,000 nanograms (9 decimals). **Store and compare amounts in nano as integers**, never floats.
* Gram was renamed from Toncoin in June 2026. Many SDKs and docs (TON Pay included) still say `TON`. They mean the same asset.

## 5.2 Order codes

* Format: `TILL-` + 4 characters from an unambiguous alphabet (`23456789ABCDEFGHJKMNPQRSTUVWXYZ`, no 0/O/1/I/L). Example: `TILL-7F3K`.
* The code goes into the transaction **comment** (text payload). It's how a payment is matched to an order.
* Unique per seller among orders that are still open. Regenerate on collision.

## 5.3 Getting the customer to pay

Telegram inline buttons only accept `http(s)` and `tg://` links, so the bot links to our own page, which then hands off to the wallet.

**Bot message**
```
☕ Sam's Coffee is requesting 12 GRAM
Order TILL-7F3K · expires in 10 min
[ Pay 12 GRAM ]   →  https://<backend>/pay/TILL-7F3K
```

**`/pay/{code}` page** shows the amount, the seller's name and a QR code, plus buttons built from the order:

```
# Universal link (opens Tonkeeper; testnet accounts accept it in testnet mode)
https://app.tonkeeper.com/transfer/<SELLER_ADDRESS>?amount=<NANO>&text=<CODE>

# Generic TON deep link (any wallet that registers ton://)
ton://transfer/<SELLER_ADDRESS>?amount=<NANO>&text=<CODE>
```

Verify on day 1 which of these opens correctly from inside Telegram's in app browser on your phone, and which wallets accept testnet this way.

**Stretch: TON Pay SDK.** Replace the raw links with a TON Pay checkout on the same page. On the backend, `createTonPayTransfer({ amount, asset: "TON", recipientAddr, commentToSender }, { chain: "testnet" })` returns a TON Connect message and a `reference`. The page's `TonPayButton` sends it, and `getTonPayTransferByReference` reports status. That gives you a nicer checkout and an official integration to mention in the pitch, but it adds a React page and TON Connect manifest. Only do it after the MVP works end to end.

## 5.4 Watching for payments

The watcher polls each active seller's wallet every 2 to 3 seconds while that seller has open orders.

```
GET https://testnet.toncenter.com/api/v3/transactions
    ?account=<SELLER_ADDRESS>&limit=20&sort=desc
Header: X-API-Key: <TONCENTER_API_KEY>
```

For each transaction not in `seen_txs`:
1. Take the **incoming** message (`in_msg`) and skip anything that isn't a simple transfer to the seller.
2. Read the value (nano) and the decoded text comment.
3. Normalize the comment: trim it, uppercase it, and pull out `TILL-XXXX` even if the wallet added text around it.
4. Run the matching rules below, then insert the hash into `seen_txs`.

Check the exact response field names (`in_msg.value`, `in_msg.message_content.decoded.comment`) against the live API on day 1, and write a small fixture test from a real testnet transaction.

## 5.5 Matching rules

| Situation | Result | Lens |
|-----------|--------|------|
| Code matches a pending order, amount = expected | `paid` | `✓ 12 GRAM · @alex` |
| Code matches, amount > expected | `paid` (note the overpayment) | `✓ 12 GRAM · @alex (+0.5 extra)` |
| Code matches, amount < expected | `underpaid`, bot asks the customer for the difference using the same code | `⚠ Short 2 GRAM · @alex` |
| Second tx with the same code tops it up | add to `paid_nano`, becomes `paid` once the total ≥ expected | `✓ 12 GRAM · @alex` |
| Code matches an expired or cancelled order | record as unmatched | `⚠ Late payment · TILL-7F3K` |
| No code or unknown code | record as unmatched | `⚠ 12 GRAM, no order` |
| Same tx seen twice | ignored via `seen_txs` | none |

## 5.6 Expiry

* Orders expire 10 minutes after creation. The bot edits its message to "Expired".
* Settle a payment that arrives after expiry by voice: "match last payment to Alex".

## 5.7 Open tab mode (stretch)

For customers the seller doesn't know by username:
1. The seller says only an amount: "twelve gram".
2. The order is created with no customer.
3. The next customer who scans the seller's sticker (`/start s_<seller_id>`) gets that open order.
4. The lens shows `Waiting · 12 GRAM · scan to pay`.

## 5.8 Money safety (hackathon rules)

* Testnet only. The backend refuses mainnet addresses (check the address flag or keep an allowlist of the seller's testnet address).
* The backend never holds keys and never moves funds.
* No financial advice anywhere in the UI or the bot.
