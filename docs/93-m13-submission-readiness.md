# 93. M13 submission readiness: Even Hub package, store metadata, privacy, limits

**Status:** prepared, **not submitted**. Submission needs Johaan's explicit approval.

## 1. Release artifacts

| Artifact | Location | Status |
|---|---|---|
| Release candidate | `m13/integration` `11d7ef4` (application identical to `3ef246c`; docs/94) | Built, tested, reviewed |
| ZimaOS deployment package | `/home/node/artifacts/till-m13-deploy/` (`TARGET_SHA` = RC; `SHA256SUMS`) | Rehearsed on a v5 file written by M7D code; not run |
| Even Hub manifest | `g2-app/app.json`: `Till`, `1.0.0`, `com.till.g2probe`, edition `202601`, SDK `0.0.16`, min app `2.2.10`, permission `network` only (no microphone) | Ready except the origin (B-5) |
| `.ehpk` | built by `npm run pack` | **Not built for release**: needs the stable origin (B-5) |
| Store listing, privacy text, onboarding | `release/evenhub/listing.md`, `privacy.md`, `onboarding.md` | Drafts; `<OPERATOR>` placeholders to fill |
| Requirements record | `release/evenhub/requirements.md` (sources: CLI 0.2.0 schema, SDK/simulator READMEs, hub.evenrealities.com docs) | Verified offline/read-only |
| Screenshots | shot list `release/evenhub/screenshots.md`; capture on the Mac (§3) | **Operator**: the simulator cannot run in this container (no GTK/display) |
| Icon (24×24 greyscale PNG) | none yet | **Operator** (portal canvas or hand-built) |

## 2. Building the Even Hub package (after B-5)

1. Choose the stable HTTPS origin `https://<ORIGIN>` (named tunnel or domain). The Quick Tunnel URL changes on restart and must not be packaged.
2. The frontend owner replaces the placeholder whitelist entry `https://till-backend.example.com` in `g2-app/app.json` with `https://<ORIGIN>` and updates the pinned test deliberately (it exists so the placeholder cannot ship silently).
3. `cd g2-app && VITE_API_BASE_URL=https://<ORIGIN> npm run pack` → `out.ehpk`; record its SHA-256.
4. Backend config: `PUBLIC_BASE_URL` and `ALLOWED_ORIGINS` = `https://<ORIGIN>`; Telegram webhook re-pointed to `https://<ORIGIN>/telegram/webhook` (a bot write: separate approval).
5. **B-10 check on a beta install:** the backend accepts only listed `https://` origins and refuses `null`; the Even Hub docs do not state the WebView `Origin` of a packaged app, nor whether `https://` in the whitelist covers `wss://`. Install the beta build on the Even App, pair, and read the backend log: if WebSocket or CORS is refused, record the WebView `Origin`. A non-https or opaque origin needs a reviewed backend change (not made in M13: feature freeze, no evidence yet).

## 3. Screenshots (Mac, kit)

Store screenshots must be raw simulator captures (576×288 RGBA). Best taken against the **deployed** testnet backend, so the lens shows TESTNET:

```sh
npx evenhub-simulator 'https://<public origin>/' --automation-port 9898   # no ?preview=1
s g up|down|click        # drive the lens (kit)
s shot 01-home           # saves ~/…/shots/01-home.png
```

States: release/evenhub/screenshots.md (home, new charge, customer, amount, confirm card with Discard focused, waiting, paid, history, daily summary, settings). No developer dock, no voice states. Offline alternative before deployment: `s voice` + `s web` + `s sim`, which shows SIMULATION and is therefore labelled as simulation.

## 4. Honest functionality statement (for the listing and the hackathon description)

**Supported and validated (simulator, offline suites, M7D live testnet acceptance):**
- glasses charge flow Prepare → confirm card (Discard focused) → Down → Send;
- Telegram payment requests; read-only testnet watcher; automatic settlement and receipt;
- partial, top-up, excess, late and after-paid payments explained, never reopening an order;
- operator-provisioned merchants with isolated customers, orders and totals (up to five per process);
- companion: pairing, sessions, customers, transactions, settings.

**Not validated / not available:**
- physical Even G2 glasses (simulator only);
- microphone and voice (disabled; Ask Till is voice-only and therefore unavailable in a deployed build);
- mainnet or real money (TON testnet only);
- self-service registration (operator-provisioned only);
- two-merchant live testnet (planned in docs/92, not yet run);
- the packaged `.ehpk` on the Even App (B-5, B-10).

## 5. Privacy and data handling (summary of `release/evenhub/privacy.md`)

- Stored on the operator's server: merchant name, time zone, public receiving address; customers' Telegram usernames and chat ids; orders, payments, provisioning audit; key and session **hashes**.
- Never collected: private keys, seed phrases, audio, camera, location, analytics.
- Third parties: Telegram Bot API (message text: merchant name, amount, order code), Toncenter (public testnet history of the receiving address).
- Retention: append-only, tamper-evident ledger; per-record deletion is **not** supported. Operator can suspend, revoke sessions, stop the service, or delete the whole demo database at the end. Confirm with the organizers whether this satisfies their rules.

## 6. Operator actions before submission (docs/82 §1, docs/12)

1. Confirm the official deadline, track, eligibility (Telegram + testnet wallet), video length, `.ehpk` required or optional.
2. Choose a LICENSE (none in the repo) and repository visibility; run a secret scan over the history before publishing.
3. Decide `package_id` (permanent after the first `create`).
4. Fill `<OPERATOR>` contacts; supply the icon; capture screenshots; record the demo video (docs/81).
5. Approve submission.
