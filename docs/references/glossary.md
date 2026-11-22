# Glossary

**TON (The Open Network):** the blockchain closely tied to Telegram.

**Gram (GRAM):** TON's native coin. It was called Toncoin until June 2026. Older docs and SDKs still say "TON" for the same asset.

**Gram Wallet:** Telegram's built in, self custodial wallet for Gram. Self custodial means the user holds their own keys, so nobody can freeze or reverse a payment.

**Wallet address:** where funds are sent. Testnet and mainnet addresses look different and aren't interchangeable.

**Testnet:** a copy of the blockchain with valueless coins, for development. Everything in Till runs here.

**Faucet:** a service that gives out free testnet coins (for TON: @testgiver_ton_bot, 2 GRAM per hour).

**Nanogram (nano):** the smallest unit. 1 GRAM = 1,000,000,000 nano. Do all math in nano.

**Comment / memo:** a short text attached to a TON transfer. Till puts the order code here to match payments to orders.

**Transaction hash:** a unique ID for a transaction. It's used to avoid processing the same payment twice and to link to the explorer.

**Explorer:** a website for looking up transactions and addresses (testnet: testnet.tonviewer.com).

**toncenter:** a hosted API for reading TON data without running a node.

**TON Connect:** the standard protocol for apps to ask a wallet to sign a transaction.

**TON Pay:** the TON Foundation's payment SDK, built on TON Connect. It creates payment messages and tracks their status.

**Tonkeeper:** a popular TON wallet app with a hidden testnet mode (tap the logo 5 times in settings).

**Custody:** holding someone else's funds or keys. Till never does this, and the hackathon rules forbid it.
