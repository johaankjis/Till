# 3. Tech stack

| Layer | Choice | Why |
|-------|--------|-----|
| Glasses app | TypeScript + Vite, Even Hub SDK, started from the official minimal template | The required platform: a web app in a WebView talking to G2 over Bluetooth |
| Glasses testing | `@evenrealities/evenhub-simulator` | No glasses needed |
| Packaging | `@evenrealities/evenhub-cli` → `.ehpk` | Optional submission artifact |
| Backend | Python 3.11+, FastAPI, Uvicorn | Familiar, fast to build, native WebSocket support |
| Realtime to glasses | FastAPI WebSocket | Push lens updates instantly instead of polling from the WebView |
| Speech to text | Deepgram streaming (primary) or OpenAI Whisper API (fallback) | The SDK gives raw mic audio and you bring your own STT. Streaming keeps latency low |
| Charge parsing | Claude via Anthropic API, tool use with a strict JSON schema | Turns messy speech ("uh twelve, no, fifteen gram for alex") into a clean charge |
| Telegram bot | `python-telegram-bot` v21 (async) | Same process as the backend, simple webhook or polling |
| Chain reads | toncenter testnet API (`https://testnet.toncenter.com`) | Free, documented, returns transaction comments |
| Payment links | TON transfer links (Tonkeeper universal link + `ton://`) | Work with any TON wallet, need no SDK |
| Stretch payments | TON Pay SDK (`@ton-pay/api`, `@ton-pay/ui`) | Official TON Foundation SDK, supports `chain: "testnet"` |
| Database | SQLite via `sqlite3` or SQLModel | Zero setup, fine for a demo |
| Hosting | Fly.io, Railway or Render (free tier) + HTTPS | The G2 app and the Telegram bot both need a public HTTPS URL |
| Local tunnel | `cloudflared` or `ngrok` | For Telegram webhooks and testing from a phone during development |
| Test wallets | Tonkeeper in testnet mode (payer), a second testnet wallet (seller) | See [setup](04-setup.md) |

## Repo layout (suggested)

```
till/
├── docs/                    ← you are here
├── g2-app/                  ← Even Hub web app (TypeScript)
│   ├── app.json             ← Even Hub manifest, whitelist backend URL
│   ├── src/
│   │   ├── main.ts          ← SDK init, input handlers
│   │   ├── screens.ts       ← render functions per lens state
│   │   ├── audio.ts         ← mic capture → WebSocket
│   │   └── ws.ts            ← backend connection + reconnect
│   └── package.json
├── backend/
│   ├── app/
│   │   ├── main.py          ← FastAPI app, routes, WS hub
│   │   ├── stt.py           ← Deepgram/Whisper wrapper
│   │   ├── parser.py        ← Claude charge parser
│   │   ├── orders.py        ← order lifecycle
│   │   ├── watcher.py       ← toncenter polling + matching
│   │   ├── bot.py           ← Telegram bot handlers
│   │   ├── paylink.py       ← builds wallet deep links
│   │   └── db.py
│   ├── templates/pay.html   ← /pay/{code} page with QR + buttons
│   ├── tests/
│   └── pyproject.toml
├── scripts/
│   ├── fake_customer.py     ← sends a testnet payment with a given code
│   └── seed_seller.py
├── .env.example
└── README.md                ← setup for judges (required by submission)
```
