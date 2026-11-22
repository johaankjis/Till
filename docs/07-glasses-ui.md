# 7. Glasses UI

Display: monochrome green, 576 × 288 per eye. Rule from the brief: **one thing on screen and a few words.**

## 7.1 Screens

```
IDLE                              LISTENING
┌──────────────────────────────┐  ┌──────────────────────────────┐
│ Till · Sam's Coffee          │  │ ● Listening…                 │
│                              │  │                              │
│ Tap to charge                │  │ "twelve gram to at al…"      │
│ Today: 14 sales · 168 GRAM   │  │                              │
└──────────────────────────────┘  └──────────────────────────────┘

CONFIRM                           WAITING
┌──────────────────────────────┐  ┌──────────────────────────────┐
│ 12 GRAM → @alex              │  │ Waiting · 12 GRAM            │
│                              │  │ @alex · TILL-7F3K            │
│ Tap: send  Swipe: fix        │  │ ◷ 9:41 left                  │
└──────────────────────────────┘  └──────────────────────────────┘

PAID                              PROBLEM
┌──────────────────────────────┐  ┌──────────────────────────────┐
│ ✓ PAID                       │  │ ⚠ Short 2 GRAM               │
│ 12 GRAM · @alex              │  │ @alex paid 10 of 12          │
│                              │  │ Bot asked for the rest       │
└──────────────────────────────┘  └──────────────────────────────┘
```

* Keep text to 3 lines and about 28 characters per line. Test in the simulator at real size.
* `PAID` stays on screen for 4 seconds, then returns to `IDLE` with the updated total.
* Several open orders: `WAITING` shows the newest one plus a count ("+2 more"). Scrolling with the ring cycles through them.

## 7.2 Input mapping

| Input | IDLE | LISTENING | CONFIRM | WAITING | PROBLEM |
|-------|------|-----------|---------|---------|---------|
| Tap (temple or ring) | start listening | stop and parse | send request | none | dismiss |
| Double tap | today's total | cancel | cancel | cancel order | none |
| Swipe / scroll | none | none | next name match | next open order | next problem |

Confirm the exact event names the SDK emits for the temple touchpad and R1 ring in the minimal template, then map them in `main.ts`.

## 7.3 Design notes

* Never show a full wallet address. Show the order code and the username.
* Use symbols the display renders reliably (✓ ⚠ ● ◷). Check each one in the simulator, and fall back to ASCII (`OK`, `!`) if any of them don't render.
* No audio feedback (the G2 has no speaker). State changes must be readable at a glance.
* If the backend connection drops, show `Offline · retrying` and keep the last known state.
