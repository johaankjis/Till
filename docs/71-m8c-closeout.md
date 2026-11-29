# 71. M8C closeout (provisionally accepted for simulator use)

**Status:** M8C is **provisionally accepted for simulator use** (user decision, 2026-11-27).

| Item | Value |
|---|---|
| Reviewed application commit | `2434c20` (Argon exact-commit review, then re-check APPROVED; docs/70) |
| Kit commit | `39e3cb6cc5aa3a0dcd2f81d53fb2b8fdf73d31fe` (documentation only on top of `2434c20`) |
| Stack used on the Mac | Parakeet (OpenRouter) + `google/gemini-3.6-flash` intent |

## 1. Mac validation reported by the user

- 11 real-microphone sessions, **all ended by the silence endpointer** (`stop: silence`).
- **Zero** 30-second timeouts and **zero** late audio frames (`late_frames = 0`).
- 9 of 11 transcripts were non-empty.
- Observed working end to end:
  - database-backed answers;
  - charge proposals;
  - conversational corrections;
  - unknown-customer clarification.
- Cumulative API spend: **US$0.2305 of the US$5 cap**.

This answers the main M8B symptom: the backend endpointer stopped every session, and none ran to the 30 s limit. It is consistent with E-1 (the fixed peak threshold) having been the cause, but the per-condition `capture-report` tables were not part of the report, so E-1..E-7 are **not individually confirmed** on real audio.

## 2. Deferred

- **Remaining acoustic inconsistencies**, including the 2 empty transcripts out of 11. These are deferred to a later milestone. M9 does not redesign the microphone subsystem.
- **Physical G2 microphone and long press:** still disabled and unverified.
- **Residual I-1** (docs/70 §7): an amount-only proposal could still inherit the shown customer when the model leaves an explicitly spoken unknown name null. **Moved into M9 as S-1** (docs/72 §8) and fixed there deterministically.

## 3. What is not claimed

- **No complete physical G2 validation.** All testing was in the simulator, with the Mac microphone through `sim-voice`.
- **No complete real-microphone validation.** The 11 sessions were not a controlled run of all three conditions and M-1..M-10 with recorded `capture-report` output.
- **No quantified accuracy or latency on real audio.** Measured accuracy and latency figures are only the offline mocked bench (docs/70 §5); they are not real-audio results.
