# Even Hub store screenshots — required assets and the states to capture (M13)

Screenshot spec for the store listing, from the M13 requirements verification
(`release/evenhub/requirements.md` §2.5). The screenshots themselves are the manager's
deliverable (`docs/m13-screenshots/`, per FILE_OWNERSHIP); this file is the shot list.

## Required assets and sizes (from the current public requirements)

| Asset | Requirement (verified) |
|---|---|
| App icon | Exactly **24×24 PNG**, ≤ 1 MB, monochrome: every pixel fully transparent or opaque `#F4F4F4`, lit pixels in raster-aligned 2×2 blocks (CLI icon rules). Drawn on the portal canvas or hand-built; a placeholder is created if omitted, but the listing is incomplete without an icon. |
| Icon foreground **and** background | Both must be supplied (neither null nor empty); **greyscale only — colour assets are rejected** (submission rubric). |
| Product screenshots | Must match what the app actually renders on device; the rubric says to capture them **via the simulator's screenshot function**. The simulator exports the glasses framebuffer as a **576×288 RGBA PNG** (screenshot button, or `GET /api/screenshot/glasses` on the automation port). |
| Count / aspect | **Not published** in the public docs. The listing form is portal-only; the operator confirms the required number at listing time (docs/91 B-7). Plan for 5–8 glasses captures and, if the portal accepts phone-side captures, 2–3 companion views. |

Capture settings for honesty: animations OFF (the default), developer mode `?preview=1` only
to drive the simulator (the captures themselves show the normal merchant lens, no developer
panels), and the simulator's screenshot (raw framebuffer, no glow) rather than a retouched
image. Keep the RGBA output unmodified.

## States to capture (glasses lens, 576×288)

Priority order — cover the core flow first:

1. **First-run guard (unpaired)** — proves the no-black-screen rule for a fresh install.
2. **Home dashboard** — the merchant's live lens: brand, mode, today's figures.
3. **New charge hub** — the Prepare Draft entry with presets.
4. **Customer select** — the onboarded-customer list.
5. **Amount custom / preset** — a typed amount or the preset grid.
6. **Confirmation card** — the amount/customer card with **[Discard] focused** (the safety
   property the listing claims).
7. **Waiting (active order)** — the order queue with the countdown/progress bar.
8. **Paid** — the `[OK] PAID` completion state.
9. **Underpaid / needs-attention** — the shortage state with the remaining amount.
10. **History list** — recent orders.
11. **Daily summary** — today's totals screen.
12. **Settings / system status** — connection and mode status.

## Companion (phone-side) views, if the portal accepts them

1. **Welcome / pair** — the three entries (pairing code, merchant key) with the testnet
   provisioning notice.
2. **Dashboard (Today)** — revenue hero, paid/awaiting stats.
3. **Transaction detail** — a paid order with its payments list and Telegram link.
4. **Customers** — the roster and the Telegram invite row.

## Capture recipe (repeatable, offline)

```sh
# terminal 1: the companion dev server in preview mode
npm --prefix g2-app run dev          # http://127.0.0.1:5173/?preview=1
# terminal 2: the backend (mock mode drives the lens states deterministically)
cd backend && .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# terminal 3: the simulator with the automation port
evenhub-simulator http://localhost:5173 --automation-port 9898
# per state: drive the flow with POST /api/input {up|down|click}, then
curl http://127.0.0.1:9898/api/screenshot/glasses -o state-XX.png
```

The glasses captures land at exactly 576×288 RGBA. Do not crop, scale or recolour them: the
reviewer compares screenshots against what the app renders.

## What NOT to show

- No developer dock, no mock payment buttons, no simulated-PCM panel (developer-only
  surfaces; the store build has none).
- No mainnet wallets or real balances — the demo backend is TON testnet only.
- No voice/listening states — the microphone is disabled in this release.
