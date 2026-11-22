# 4. Setup

Do this before the build starts on Nov 23, 12:00 Dubai time (03:00 Atlanta time). None of it counts as project code, so it's allowed beforehand. Just note in the README what existed before Nov 23.

## 4.1 Even Hub (glasses)

```bash
# Node.js 20 LTS or newer
npm install -g @evenrealities/evenhub-cli
npm install -g @evenrealities/evenhub-simulator
```

1. Register as a developer at the Even Hub portal (see [links](references/links.md)).
2. Clone the **minimal** starter template. The ASR template is also worth reading for how mic audio is exposed.
3. Run the template's dev server and point the simulator at it.
4. Change one line of text and confirm one input event (tap) logs. **Don't move on until this works.**
5. Add your backend's HTTPS origin to the whitelist in `app.json`.

## 4.2 TON testnet wallets

You need **two** testnet wallets: one for the seller (receives) and one for the customer (pays).

**Tonkeeper testnet account (customer, on your phone)**
1. Install Tonkeeper.
2. Settings → scroll to the bottom → tap the Tonkeeper logo 5 times to open dev mode → add a testnet account.
3. The account shows a `TESTNET` badge. Copy its address.

**Seller wallet**
* A second Tonkeeper testnet account, or create one at wallet.ton.org with the network set to Testnet.
* Only the **address** goes into Till. Never put a seed phrase or private key in the backend. Till only reads the chain.

**Get test GRAM**
* Telegram bot **@testgiver_ton_bot**: send `/start`, tap "Get 2 GRAM in testnet", paste a **testnet** address. Limit 2 GRAM per hour, so ask a few hours ahead and fund both wallets.
* Mainnet and testnet addresses are different. Double check the badge.

**Check Gram Wallet early (important)**
* Find out whether Telegram's built in Gram Wallet supports testnet. If it doesn't, the demo uses Tonkeeper testnet for the payer and says so honestly ("same flow works with Gram Wallet on mainnet"). See [open questions](13-risks-and-open-questions.md).

## 4.3 toncenter API key

* Get a free testnet key from the toncenter bot on Telegram (see [links](references/links.md)). Without a key, you're limited to about 1 request per second, which is too tight for polling.
* Base URL: `https://testnet.toncenter.com`

## 4.4 Telegram bot

1. Message **@BotFather** → `/newbot` → name it (e.g. "Till Pay") → save the token.
2. `/setcommands`:
   ```
   start - Link your Telegram to Till
   help - How paying with Till works
   ```
3. Optional: `/setdescription` with a one liner, and set a bot avatar.
4. Remember: **a bot can only message users who have started it.** Customers start it by scanning the seller's sticker QR (`https://t.me/<bot>?start=s_<seller_id>`).

## 4.5 Speech to text and LLM keys

* Deepgram API key (free credits are plenty for the week), or an OpenAI key for Whisper.
* Anthropic API key for the charge parser.

## 4.6 Local backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install fastapi "uvicorn[standard]" python-telegram-bot httpx anthropic deepgram-sdk python-dotenv qrcode
cp ../docs/references/env.example .env   # then fill it in
uvicorn app.main:app --reload --port 8000
cloudflared tunnel --url http://localhost:8000   # public HTTPS URL for the bot + G2 app
```

## 4.7 Secrets hygiene (a hackathon rule)

* `.env` is in `.gitignore` from the first commit.
* No keys in `g2-app/`. Everything goes through the backend.
* Before submitting, run a secret scan (for example `gitleaks detect`) on the repo.
