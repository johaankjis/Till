# Even Hub store privacy text — Till (M13)

Store-facing privacy policy draft. It covers **every permission the release manifest
requests** (the store rubric requires this): the release `app.json` requests exactly one
permission — `network` — to reach the operator's demo backend. **No microphone, camera,
location or album permission is requested.** Replace `<OPERATOR>` with the operator's legal
identity and contact before submission.

---

## Till — Privacy Policy (demo build)

Till is a demonstration payment terminal for Even G2 glasses. It is operated by `<OPERATOR>`
("we", "the operator"). This build is a TON **testnet** demo: no mainnet funds and no real
money are involved.

### What Till stores

On the operator's demo backend server:

- **Merchant account data:** the merchant's display name, time zone, and the **public**
  TON receiving address where the merchant chooses to receive testnet payments. Also the
  hashed pairing codes and active session tokens for the merchant's paired glasses devices,
  and a one-time merchant key shown only at provisioning.
- **Customer data:** the Telegram usernames and Telegram chat ids of customers the merchant
  has onboarded, so payment requests can be sent to them by the merchant's demo Telegram bot.
- **Order and payment records:** each charge's amount and asset, the order code, status,
  timestamps, amounts received (including partial payments and top-ups), and the public
  testnet transaction references recorded by the read-only watcher.

On the merchant's own paired devices (the phone's app storage, scoped per backend origin):

- The pairing session token for the merchant's glasses session, and local interface
  preferences (for example whether lens animations are enabled, which is OFF by default).
  No merchant key is ever stored there.

### What Till never collects or stores

- **No wallet private keys and no seed phrases.** Till only ever receives a public receiving
  address. Customers pay from their own wallets; Till cannot move funds for anyone.
- **No microphone audio.** This release does not request microphone permission on the
  glasses or the phone, and its code keeps the voice gate closed; it records no audio at
  all.
- **No camera, album or location data.**
- **No advertising identifiers and no third-party analytics.** The app itself talks to
  exactly one backend origin (the operator's demo service) named in its manifest — that is
  not the same as "no third parties at all": the operator's backend uses two services, which
  are disclosed in "Third parties involved" below.

### Where data is stored

All account, customer, order and payment data above is stored on the operator's demo backend
server that hosts this demonstration. Pairing tokens and interface preferences are stored
only on the merchant's own device. Till stores nothing on the glasses themselves.

### Third parties involved

The app talks to one origin — the operator's demo backend. The backend itself uses two
services to run the demo:

- **Telegram (the Telegram Bot API).** Payment requests and receipts are delivered to the
  customer's Telegram chat by the merchant's demo bot. Telegram therefore receives the
  message text, which includes the merchant's display name, the amount, the order code and
  the customer's Telegram username.
- **Toncenter (a public TON testnet API).** The backend reads public TON testnet transaction
  history for the merchant's public receiving address to detect payments. It sends that
  address (with paging parameters) and nothing else about the merchant.

There is no advertising, tracking or analytics service in the app or the backend.

### Retention

The demo backend is an append-only, tamper-evident ledger: sellers, customers,
merchant-customer memberships, orders, payments, watcher checkpoints and the provisioning
audit can be added but never edited or deleted while the demo runs — the verifiable financial
history is the point of the demonstration. Records are therefore kept for as long as the
demo runs.

What the operator can do on request (contact `<OPERATOR>`):

- **suspend** a merchant — the merchant is refused everywhere and no new charges can be
  created;
- **revoke** that merchant's paired device sessions;
- stop the demo service entirely;
- delete the **whole** demo database when the demonstration ends.

The operator cannot erase an individual merchant's, customer's or order's rows without
destroying the audit trail: per-record deletion is **not supported** by this demo. Public
testnet transfers also remain visible on the TON testnet blockchain by nature of the chain;
they contain no Till account data beyond what a testnet transfer inherently shows.

### Contact

Questions about this policy, and suspension or session-revocation requests: `<OPERATOR>`.

---

## Notes for the operator (not store-facing)

- The store privacy review also asks that backend service domains be "documented and
  traceable to the developer" — the `network` permission desc names the single backend
  origin, and the origin itself is the operator's stable HTTPS host (docs/91 B-5).
- If the app is later given the microphone permission (voice charges), this policy MUST be
  updated first to say what audio is captured, where it is processed and how long it is
  kept — and the voice feature must stay disabled until then.
- The retention text above reflects the backend as built: append-only and tamper-evident
  (BEFORE DELETE/UPDATE triggers on sellers, customers, seller_customers, orders, payments,
  watcher_checkpoints and provisioning_audit; no deletion tooling exists). Suspend, revoke,
  service stop and whole-database deletion are the only operator actions. If an organizer's
  rules or applicable law require per-record deletion, this backend cannot promise it —
  confirm the requirement with counsel/organizers first and do not submit this text
  unchanged if they require erasure.
