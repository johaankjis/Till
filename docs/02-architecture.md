# 2. Architecture

## Components

```mermaid
flowchart LR
    subgraph Glasses["Even G2 + R1 ring"]
        UI["Till G2 app<br/>(TS web app in Even Realities App WebView)"]
    end

    subgraph Backend["Till backend (FastAPI)"]
        WS["WebSocket hub"]
        STT["Speech to text"]
        Parser["Charge parser (Claude)"]
        Orders["Orders service + SQLite"]
        Watcher["Payment watcher"]
        PayPage["/pay/{code} page"]
    end

    Bot["Till Telegram bot"]
    Customer["Customer's Telegram<br/>+ TON wallet"]
    TON["TON testnet<br/>(toncenter API)"]

    UI -- "mic audio, taps" --> WS
    WS --> STT --> Parser --> Orders
    Orders -- "send request" --> Bot --> Customer
    Customer -- "opens" --> PayPage
    PayPage -- "wallet deep link" --> Customer
    Customer -- "signs + sends GRAM" --> TON
    Watcher -- "polls seller wallet" --> TON
    Watcher -- "match by order code" --> Orders
    Orders -- "state change" --> WS -- "lens update" --> UI
```

## Main sequence: charging a known customer

```mermaid
sequenceDiagram
    participant S as Seller (G2)
    participant B as Backend
    participant C as Claude
    participant T as Telegram bot
    participant U as Customer
    participant N as TON testnet

    S->>B: mic audio ("twelve gram to at alex")
    B->>B: speech to text
    B->>C: transcript → JSON charge
    C-->>B: {amount: 12, asset: GRAM, username: "alex"}
    B->>S: CONFIRM "12 GRAM → @alex?"
    S->>B: tap (confirm)
    B->>B: create order, code TILL-7F3K, status=pending
    B->>T: send request to @alex
    T->>U: "Pay 12 GRAM to Sam's Coffee" [Pay] button
    S-->>S: lens: "Waiting · 12 GRAM · @alex"
    U->>B: opens /pay/TILL-7F3K
    B-->>U: wallet deep link (amount + comment)
    U->>N: sends 12 GRAM with comment TILL-7F3K
    loop every 2 to 3 s
        B->>N: get latest incoming txs for seller wallet
    end
    B->>B: comment TILL-7F3K matches, amount ok → paid
    B->>S: PAID "✓ 12 GRAM · @alex"
    B->>T: receipt to @alex
```

## Data model (SQLite)

```sql
CREATE TABLE sellers (
  id              INTEGER PRIMARY KEY,
  display_name    TEXT NOT NULL,          -- "Sam's Coffee"
  wallet_address  TEXT NOT NULL,          -- testnet, user friendly format
  telegram_id     INTEGER,                -- seller's own Telegram, optional
  pairing_code    TEXT UNIQUE,            -- used to pair the G2 app
  created_at      TEXT NOT NULL
);

CREATE TABLE customers (
  telegram_id     INTEGER PRIMARY KEY,
  username        TEXT,                   -- lowercase, without @
  chat_id         INTEGER NOT NULL,       -- known only after /start
  first_seen_at   TEXT NOT NULL
);

CREATE TABLE orders (
  code            TEXT PRIMARY KEY,       -- "TILL-7F3K", also the tx comment
  seller_id       INTEGER NOT NULL REFERENCES sellers(id),
  customer_id     INTEGER REFERENCES customers(telegram_id),  -- null in open tab mode
  amount_nano     INTEGER NOT NULL,       -- 1 GRAM = 1_000_000_000 nano
  note            TEXT,                   -- "2 lattes"
  status          TEXT NOT NULL,          -- pending | paid | underpaid | expired | cancelled
  tx_hash         TEXT,
  paid_nano       INTEGER,
  created_at      TEXT NOT NULL,
  expires_at      TEXT NOT NULL
);

CREATE TABLE seen_txs (
  tx_hash         TEXT PRIMARY KEY,       -- so a tx is never processed twice
  seller_id       INTEGER NOT NULL,
  processed_at    TEXT NOT NULL
);
```

## Order states

```mermaid
stateDiagram-v2
    [*] --> pending: seller confirms
    pending --> paid: tx with code, amount ≥ expected
    pending --> underpaid: tx with code, amount < expected
    underpaid --> paid: top up tx with same code
    pending --> expired: 10 min with no tx
    pending --> cancelled: seller cancels
    paid --> [*]
    expired --> [*]
    cancelled --> [*]
```

A transaction that arrives with **no code or an unknown code** is stored as an "unmatched payment" and shown on the lens as a problem, so the seller can resolve it by voice.

## Why this shape

* **All secrets live on the backend.** The hackathon rules say never to ship API keys in the app, and external calls must be whitelisted in `app.json` and pass CORS. The G2 app only talks to our backend.
* **We never hold funds.** Money goes straight from the customer's wallet to the seller's wallet. The backend only reads the chain.
* **Polling over webhooks for the MVP.** Polling toncenter every 2 to 3 seconds is simple and reliable on testnet. TON Pay webhooks are a stretch goal.
