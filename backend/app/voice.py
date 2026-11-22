"""Per-connection voice draft lifecycle (docs/17). Ephemeral; never creates orders.

``VoiceSession`` holds one listen at a time: ``start`` -> ``accept``* -> ``finish`` -> draft, or
``discard`` at any point. Only final transcript text is parsed. A new ``start`` or ``discard``
invalidates in-flight parsing and any existing draft. The manager confirms ``.draft`` through the
existing engine, which re-validates membership, current username and amount limits.
"""
from __future__ import annotations

import inspect
import re
import secrets
import time
from typing import Any, Awaitable, Callable

from .contracts import DomainError
from .voice_contracts import MAX_ORDER_NANO, MAX_TRANSCRIPT_CHARS, TranscriptEvent, VoiceError

VOICE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
INT64_MAX = 2**63 - 1

IDLE, LISTENING, PROCESSING, CONFIRM = "idle", "listening", "processing", "confirm"


class VoiceSession:
    def __init__(self, parser: Any, customers_callable: Callable[[], list[dict] | Awaitable[list[dict]]]):
        if not callable(getattr(parser, "parse", None)) or not callable(customers_callable):
            raise VoiceError("Voice is not configured")
        self._parser = parser
        self._customers = customers_callable
        self._generation = 0
        self.metrics: dict[str, float] = {}
        self._reset()

    # ------------------------------------------------------------------ state

    def _reset(self) -> None:
        self.state = IDLE
        self.voice_id: str | None = None
        self._finals: list[str] = []
        self._partial = ""
        self._simulation: bool | None = None
        self._draft: dict[str, Any] | None = None

    @property
    def draft(self) -> dict[str, Any] | None:
        return dict(self._draft) if self._draft is not None else None

    @property
    def transcript(self) -> str:
        """Final transcript text only (what will be parsed)."""
        return " ".join(self._finals)

    @property
    def simulation(self) -> bool:
        return bool(self._simulation) or bool(getattr(self._parser, "simulation", False))

    # ------------------------------------------------------------------ lifecycle

    def start(self, voice_id: str) -> None:
        if type(voice_id) is not str or not VOICE_ID_RE.fullmatch(voice_id):
            raise VoiceError("Invalid voice session")
        self._generation += 1  # invalidates any in-flight parse and replaces any draft
        self._reset()
        self.metrics = {}
        self.voice_id = voice_id
        self.state = LISTENING

    def accept(self, event: TranscriptEvent) -> dict[str, Any]:
        if self.state != LISTENING:
            raise VoiceError("Not listening")
        if not isinstance(event, TranscriptEvent) or type(event.text) is not str \
                or type(event.final) is not bool or type(event.simulation) is not bool:
            raise VoiceError("Invalid transcript event")
        if self._simulation is not None and event.simulation != self._simulation:
            raise VoiceError("Transcript source changed during listening")
        self._simulation = event.simulation
        text = " ".join(event.text.split())
        if event.final:
            combined = " ".join(self._finals + [text]) if text else self.transcript
            if len(combined) > MAX_TRANSCRIPT_CHARS:
                raise VoiceError("Transcript is too long")
            if text:
                self._finals.append(text)
            self._partial = ""
            shown = self.transcript
        else:
            if len(text) > MAX_TRANSCRIPT_CHARS:
                raise VoiceError("Transcript is too long")
            self._partial = text
            shown = " ".join(p for p in (self.transcript, text) if p)[:MAX_TRANSCRIPT_CHARS]
        return {"type": "transcript", "voice_id": self.voice_id, "text": shown,
                "is_final": event.final, "simulation": self.simulation}

    async def finish(self) -> dict[str, Any]:
        if self.state != LISTENING:
            raise VoiceError("Not listening")
        generation, voice_id = self._generation, self.voice_id
        text = self.transcript
        if not text.strip():
            self._fail()
            raise VoiceError("No speech recognized")
        self.state = PROCESSING
        started = time.perf_counter()
        try:
            customers = self._customers()
            if inspect.isawaitable(customers):
                customers = await customers
            self._check_current(generation)
            result = await self._parser.parse(text, customers)
            self._check_current(generation)
            draft = self._validated(result, customers)
        except VoiceError as exc:
            if generation == self._generation:
                self._fail()
            raise VoiceError(str(exc)) from None
        except DomainError as exc:
            if generation == self._generation:
                self._fail()
            raise VoiceError(str(exc)) from None
        except Exception:
            if generation == self._generation:
                self._fail()
            raise VoiceError("Could not understand the charge") from None
        self.metrics = {"parse_ms": round((time.perf_counter() - started) * 1000, 3)}
        draft["draft_id"] = secrets.token_urlsafe(24)
        self._draft = draft
        self.state = CONFIRM
        return {"type": "confirm", "draft_id": draft["draft_id"], "amount_nano": str(draft["amount_nano"]),
                "asset": "GRAM", "customer": draft["customer_username"], "alternatives": [],
                "voice_id": voice_id, "simulation": self.simulation}

    def discard(self) -> None:
        self._generation += 1
        self._reset()
        self.metrics = {}

    # ------------------------------------------------------------------ helpers

    def _fail(self) -> None:
        voice_id = self.voice_id
        self._reset()
        self.voice_id = voice_id  # keep id so the manager can scope the error frame

    def _check_current(self, generation: int) -> None:
        if generation != self._generation:
            raise _Stale()

    @staticmethod
    def _validated(result: Any, customers: Any) -> dict[str, Any]:
        """Defence in depth: parser output must name a customer from this seller's list."""
        if type(result) is not dict or set(result) != {"amount_nano", "customer_id", "customer_username"}:
            raise VoiceError("Could not understand the charge")
        amount, cid, name = result["amount_nano"], result["customer_id"], result["customer_username"]
        if type(amount) is not int or not 0 < amount <= min(MAX_ORDER_NANO, INT64_MAX):
            raise VoiceError("Amount exceeds the voice charge limit")
        if type(cid) is not int or type(name) is not str or type(customers) is not list:
            raise VoiceError("Could not understand the charge")
        matches = [c for c in customers if type(c) is dict and c.get("customer_id") == cid
                   and type(c.get("customer_id")) is int and c.get("username") == name]
        if len(matches) != 1:
            raise VoiceError("Customer is not one of this seller's customers")
        return {"customer_id": cid, "customer_username": name, "amount_nano": amount}


class _Stale(VoiceError):
    def __init__(self):
        super().__init__("Voice input was replaced or discarded")
