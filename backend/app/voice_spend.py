"""M8B spend guard (docs/61 §4): reserve the worst case before every paid request, settle after.

Uses the existing persistent :class:`app.voice_bench.SpendLedger` (``~/.till/voice-bench-ledger.json``,
fixed US$5.00 cumulative cap, ``flock``, fsync + atomic replace, mode 0600). The ledger is opened per
operation and never held across an await, so the kit and the benchmark share it safely.

* ``reserve`` refuses with a seller-safe :class:`VoiceError` when the worst case exceeds the ledger's
  remaining cap or the optional run budget, and when the ledger cannot be read, locked or written
  ("ledger IO errors refuse all paid calls"). The reservation is persisted *before* anything is sent.
* ``settle`` records the provider-reported cost. Without a reported cost the entry stays charged at
  its worst case. If the ledger cannot be written at settle time, the persisted worst case stands.
"""
from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .voice_contracts import VoiceError

NANO_USD = 10**9
MSG_SPEND_REACHED = "Voice spend limit reached"
MSG_SPEND_UNAVAILABLE = "Voice spend limit unavailable"
#: A reported per-request cost above this is not plausible for one voice request: kept at worst case.
MAX_REPORTED_COST_USD = Decimal("1.0")


def usd_to_nano(value) -> int | None:
    """``usage.cost`` (USD number) -> integer nano-USD, rounded up. ``None`` when absent or invalid."""
    if type(value) not in (int, float) or isinstance(value, bool):
        return None
    try:
        amount = Decimal(repr(value))
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount < 0 or amount > MAX_REPORTED_COST_USD:
        return None
    return int((amount * NANO_USD).to_integral_value(rounding="ROUND_CEILING"))


def nano_to_micro(nano: int) -> int:
    return math.ceil(nano / 1000) if nano > 0 else 0


class SpendGuard:
    """Reserve-then-settle against the persistent ledger (and an optional per-run budget)."""

    def __init__(self, ledger_path=None, *, cap_usd: float | None = None, run_budget_nano: int | None = None):
        from . import voice_bench
        cap = voice_bench.TOTAL_CAP_USD if cap_usd is None else cap_usd
        if type(cap) not in (int, float) or not 0 < cap <= voice_bench.TOTAL_CAP_USD:
            raise ValueError("The spend cap is at most the US$5.00 total cap")
        if run_budget_nano is not None and (type(run_budget_nano) is not int or run_budget_nano <= 0):
            raise ValueError("Invalid run budget")
        self.ledger_path = Path(ledger_path) if ledger_path is not None else voice_bench.DEFAULT_LEDGER
        self.cap_usd = cap
        self.run_budget_nano = run_budget_nano
        self.run_charged_nano = 0  # reserved-or-settled total of this guard's requests
        self.requests = 0

    def __repr__(self) -> str:
        return "SpendGuard()"

    def _open(self):
        from .voice_bench import BenchRefused, SpendLedger
        try:
            return SpendLedger(self.ledger_path, self.cap_usd)
        except (BenchRefused, OSError, ValueError):
            raise VoiceError(MSG_SPEND_UNAVAILABLE) from None

    def remaining_nano(self) -> int:
        ledger = self._open()
        try:
            remaining = ledger.remaining
        finally:
            ledger.close()
        if self.run_budget_nano is not None:
            remaining = min(remaining, self.run_budget_nano - self.run_charged_nano)
        return max(0, remaining)

    def reserve(self, model: str, worst_nano: int, **meta) -> tuple[int, int]:
        """Persist the worst case; returns a token for :meth:`settle`. Raises VoiceError to refuse."""
        if type(worst_nano) is not int or worst_nano <= 0:
            raise VoiceError(MSG_SPEND_UNAVAILABLE)
        if self.run_budget_nano is not None and worst_nano > self.run_budget_nano - self.run_charged_nano:
            raise VoiceError(MSG_SPEND_REACHED)
        ledger = self._open()
        try:
            if worst_nano > ledger.remaining:
                raise VoiceError(MSG_SPEND_REACHED)
            index = ledger.reserve(model, worst_nano, **meta)
        except OSError:
            raise VoiceError(MSG_SPEND_UNAVAILABLE) from None
        finally:
            ledger.close()
        self.run_charged_nano += worst_nano
        self.requests += 1
        return index, worst_nano

    def settle(self, token: tuple[int, int], actual_nano: int | None, usage: dict | None = None, **meta) -> int:
        """Settle from the reported cost; returns what the ledger now charges for this request."""
        index, worst = token
        charged = worst
        try:
            ledger = self._open()
        except VoiceError:
            return worst  # the persisted reservation stands
        try:
            ledger.settle(index, actual_nano, usage, **meta)
            if actual_nano is not None:
                charged = actual_nano
        except (OSError, IndexError, KeyError):
            charged = worst
        finally:
            ledger.close()
        self.run_charged_nano += charged - worst
        return charged
