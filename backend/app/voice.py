"""Per-connection voice lifecycle (docs/17, M8 docs/57). Ephemeral; never creates drafts or orders.

``VoiceSession`` holds one listen at a time: ``start`` -> ``accept``* -> ``finish`` -> a
``voice_proposal`` frame, or ``discard`` at any point. Only final transcript text is parsed. A new
``start`` or ``discard`` invalidates in-flight parsing. A proposal only pre-fills the New Charge
form: no draft id is issued and nothing is stored that ``confirm`` could accept. Orders are created
only through the reviewed M7C path (``prepare_charge`` -> confirm card -> explicit ``confirm``).
"""
from __future__ import annotations

import inspect
import re
import time
from typing import Any, Awaitable, Callable

from .contracts import DomainError
from .voice_contracts import MAX_ORDER_NANO, MAX_TRANSCRIPT_CHARS, TranscriptEvent, VoiceError

VOICE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
INT64_MAX = 2**63 - 1

IDLE, LISTENING, PROCESSING, PROPOSED = "idle", "listening", "processing", "proposed"
MAX_CANDIDATES = 5
MAX_MESSAGE_CHARS = 160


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
        self._generation += 1  # invalidates any in-flight parse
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
            proposal = self._validated(result, customers)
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
        self.state = PROPOSED
        amount = proposal["amount_nano"]
        return {"type": "voice_proposal", "voice_id": voice_id, "transcript": text,
                "customer": proposal["customer"], "amount_nano": None if amount is None else str(amount),
                "candidates": proposal["candidates"], "message": proposal["message"],
                "simulation": self.simulation}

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
        """Defence in depth: every named customer must be exactly one of this seller's customers."""
        if type(result) is not dict or set(result) != {"customer", "amount_nano", "candidates", "message"}:
            raise VoiceError("Could not understand the charge")
        if type(customers) is not list:
            raise VoiceError("Could not understand the charge")

        def known(item: Any) -> dict[str, Any]:
            if type(item) is not dict or set(item) != {"customer_id", "username"} \
                    or type(item["customer_id"]) is not int or type(item["username"]) is not str:
                raise VoiceError("Could not understand the charge")
            matches = [c for c in customers if type(c) is dict and type(c.get("customer_id")) is int
                       and c.get("customer_id") == item["customer_id"] and c.get("username") == item["username"]]
            if len(matches) != 1:
                raise VoiceError("Customer is not one of this seller's customers")
            return {"customer_id": item["customer_id"], "username": item["username"]}

        amount, customer, candidates, message = (result["amount_nano"], result["customer"],
                                                 result["candidates"], result["message"])
        if amount is not None and (type(amount) is not int
                                   or not 0 < amount <= min(MAX_ORDER_NANO, INT64_MAX)):
            raise VoiceError("Amount exceeds the voice charge limit")
        if type(candidates) is not list or len(candidates) > MAX_CANDIDATES:
            raise VoiceError("Could not understand the charge")
        if message is not None and (type(message) is not str or not message.strip()
                                    or len(message) > MAX_MESSAGE_CHARS):
            raise VoiceError("Could not understand the charge")
        customer = None if customer is None else known(customer)
        candidates = [known(item) for item in candidates]
        if len({c["customer_id"] for c in candidates}) != len(candidates) or (customer is not None and candidates):
            raise VoiceError("Could not understand the charge")
        if customer is None and amount is None and not candidates and message is None:
            raise VoiceError("Could not understand the charge")
        return {"customer": customer, "amount_nano": amount, "candidates": candidates, "message": message}


class _Stale(VoiceError):
    def __init__(self):
        super().__init__("Voice input was replaced or discarded")
