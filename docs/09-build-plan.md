# 9. Build plan

Build week: **Nov 23, 12:00 → Nov 29, 23:59 Dubai time (GMT+4).** That's Nov 23, 03:00 → Nov 29, 14:59 in Atlanta. The real deadline in Atlanta is **Saturday afternoon**, not Saturday night.

Principle: get one thin path working end to end on day 1, then make it good.

## Before Nov 23 (allowed: setup, not project code)

- [ ] Even Hub developer account, CLI and simulator installed, minimal template runs
- [ ] Two Tonkeeper testnet accounts, both funded from @testgiver_ton_bot
- [ ] Bot token from @BotFather, plus toncenter testnet, Deepgram and Anthropic keys
- [ ] Hosting account (Fly.io / Railway / Render) and a tunnel tool installed
- [ ] Read the Even Hub ASR template and the TON Pay quick start
- [ ] Join the kickoff and ask the [open questions](13-risks-and-open-questions.md)

## Day 1 · Sun Nov 23: prove the three risky integrations

- [ ] **Glasses:** a "Hello" screen in the simulator, a tap event reaching the backend over the WebSocket
- [ ] **Chain:** send a testnet payment with a comment from Tonkeeper by hand and read it back from toncenter in a Python script
- [ ] **Voice:** stream mic audio from the simulator to Deepgram and print the transcript, measuring latency
- [ ] Decide: is the latency acceptable? If not, switch to clip based Whisper today, not on Thursday

## Day 2 · Mon Nov 24: the thin path

- [ ] SQLite schema, seller seed script
- [ ] Bot `/start s_<id>` saves the customer
- [ ] Hardcoded charge (no voice yet): create order → bot sends Pay button → `/pay/{code}` page with the Tonkeeper link
- [ ] Watcher matches by comment → WebSocket `paid` → lens shows `✓ PAID`
- [ ] **Milestone: a real testnet payment turns the lens to PAID.** Record a rough video as a safety net

## Day 3 · Tue Nov 25: voice in the loop

- [ ] Claude parser with the tool schema and the known customers list
- [ ] LISTENING → CONFIRM → WAITING screens
- [ ] Fuzzy username match + swipe for alternatives
- [ ] Cancel and today's total commands

## Day 4 · Wed Nov 26: edge cases and reliability

- [ ] Underpaid, overpaid, top up, expired, unmatched, duplicate tx
- [ ] Multiple open orders, `+N more`, ring scroll
- [ ] WebSocket reconnect, `Offline · retrying`
- [ ] Unit tests for matching rules with real toncenter fixtures
- [ ] Deploy the backend to the host, switch the bot to webhooks

## Day 5 · Thu Nov 27: polish and stretch

- [ ] Lens copy pass at real size, under 28 characters per line
- [ ] Pay page polish: seller name, amount, live "Paid ✓"
- [ ] Printable sticker QR
- [ ] Stretch, in order: open tab mode → menu aware charges → TON Pay checkout

## Day 6 · Fri Nov 28: demo and docs

- [ ] Final README (setup for judges, what existed before Nov 23, architecture image)
- [ ] Record the 3 minute demo video ([script](10-demo-script.md)), with at least 3 takes
- [ ] Write the description and the feature requests ([list](references/feature-requests.md))
- [ ] Optional `.ehpk` build with `evenhub-cli`

## Day 7 · Sat Nov 29: submit early

- [ ] Fresh clone of the repo, follow the README from scratch, fix whatever breaks
- [ ] Secret scan, confirm `.env` was never committed
- [ ] **Submit on DoraHacks by noon Atlanta time** (deadline is 14:59 Atlanta time)

## If you fall behind, cut in this order

1. TON Pay checkout
2. Menu aware charges
3. Open tab mode
4. Fuzzy username alternatives (keep the exact match)
5. Never cut: voice → confirm → Telegram request → testnet payment → PAID on the lens
