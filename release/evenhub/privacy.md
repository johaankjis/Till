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
- **No advertising identifiers and no third-party analytics.** The app talks to exactly one
  backend origin (the operator's demo service) named in its manifest.

### Where data is stored

All account, customer, order and payment data above is stored on the operator's demo backend
server that hosts this demonstration. Pairing tokens and interface preferences are stored
only on the merchant's own device. Till stores nothing on the glasses themselves.

### Retention and deletion

Data lives for as long as the operator keeps the demo running. Merchants and customers can
request deletion of a merchant account, its customers and its order/payment history by
contacting the operator at `<OPERATOR>`; the operator can delete a merchant's data from the
demo backend. Public testnet transactions themselves remain visible on the TON testnet
blockchain — they contain no Till account data beyond what a testnet transfer inherently
shows.

### Contact

Questions about this policy or data deletion requests: `<OPERATOR>`.

---

## Notes for the operator (not store-facing)

- The store privacy review also asks that backend service domains be "documented and
  traceable to the developer" — the `network` permission desc names the single backend
  origin, and the origin itself is the operator's stable HTTPS host (docs/91 B-5).
- If the app is later given the microphone permission (voice charges), this policy MUST be
  updated first to say what audio is captured, where it is processed and how long it is
  kept — and the voice feature must stay disabled until then.
- The retention/deletion path above requires the operator to actually be able to delete a
  merchant's rows from the demo backend database; confirm the tooling before submission.
