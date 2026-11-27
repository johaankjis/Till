"""Per-connection voice lifecycle (docs/17, M8 docs/57). Ephemeral; never creates drafts or orders.

``VoiceSession`` holds one listen at a time: ``start`` -> ``accept``* -> ``finish`` -> a
``voice_proposal`` or (M8B, docs/61 C-2) ``voice_navigate`` frame, or ``discard`` at any point. Only
final transcript text is parsed. A new ``start`` or ``discard`` invalidates in-flight parsing. A
proposal only pre-fills the New Charge form: no draft id is issued and nothing is stored that
``confirm`` could accept. Orders are created only through the reviewed M7C path (``prepare_charge``
-> confirm card -> explicit ``confirm``).

M8B resolution order in ``finish`` (docs/61 §2): (1) the deterministic local navigation matcher
(no model call); (2) a pre-parsed audio intent (stack C) or the parser (``parse_intent`` for the
OpenRouter intent parser, ``parse`` for the M8 parsers); (3) local validation, which stays
authoritative for every proposal and every navigation target.
"""
from __future__ import annotations

import inspect
import re
import time
from typing import Any, Awaitable, Callable

from .contracts import DomainError
from .voice_contracts import MAX_ORDER_NANO, MAX_TRANSCRIPT_CHARS, TranscriptEvent, VoiceError
from .voice_intent import (NAV_TARGETS, PATH_AUDIO_LLM, PATH_LLM, PATH_LOCAL, IntentResult, LocalNavigationMatcher,
                           navigation_allowed, proposal_result, validate_intent_output)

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
        self._matcher = LocalNavigationMatcher()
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

    async def finish(self, preparsed: dict | None = None) -> dict[str, Any]:
        """Resolve the final transcript into one result frame.

        ``preparsed`` is stack C's untrusted audio-model intent object; it is validated here exactly
        like a text intent. ``self.metrics`` then holds ``parse_ms``, ``intent_ms`` (0 when no model
        was called here), ``path`` and ``cost_nano`` (the parser's settled cost for this run; stack C's
        audio call is paid by the STT session and reported there).
        """
        if self.state != LISTENING:
            raise VoiceError("Not listening")
        generation, voice_id = self._generation, self.voice_id
        text = self.transcript
        if not text.strip():
            self._fail()
            raise VoiceError("No speech recognized")
        self.state = PROCESSING
        started = time.perf_counter()
        intent_ms = 0.0
        local_match = False
        try:
            customers = self._customers()
            if inspect.isawaitable(customers):
                customers = await customers
            self._check_current(generation)
            usernames = self._usernames(customers)
            target = self._matcher.match(text, usernames)
            if target is not None:
                local_match = True
                result = IntentResult("navigate", target=target,
                                      path=PATH_AUDIO_LLM if preparsed is not None else PATH_LOCAL)
            elif preparsed is not None:
                result = validate_intent_output(preparsed, text, customers, path=PATH_AUDIO_LLM,
                                                request_sent=True)
            else:
                intent_started = time.perf_counter()
                result = await self._parse(text, customers)
                intent_ms = (time.perf_counter() - intent_started) * 1000
            self._check_current(generation)
            if result.kind == "navigate":
                # Defence in depth: whatever proposed it, a target is one of six and the transcript
                # passes the never-navigation guard (no number, customer or action word).
                if result.target not in NAV_TARGETS or not navigation_allowed(text, usernames):
                    raise VoiceError("Could not understand the charge")
                proposal = None
            else:
                proposal = self._validated(result.proposal, customers)
        except VoiceError as exc:
            if generation == self._generation:
                self._fail()
            error = VoiceError(str(exc))
            error.cost_nano = getattr(exc, "cost_nano", 0)  # a paid call that failed still cost money
            raise error from None
        except DomainError as exc:
            if generation == self._generation:
                self._fail()
            raise VoiceError(str(exc)) from None
        except Exception:
            if generation == self._generation:
                self._fail()
            raise VoiceError("Could not understand the charge") from None
        self.metrics = {"parse_ms": round((time.perf_counter() - started) * 1000, 3),
                        "intent_ms": round(intent_ms, 3), "path": result.path, "cost_nano": result.cost_nano,
                        "local_match": int(local_match)}
        self.state = PROPOSED
        if proposal is None:
            return {"type": "voice_navigate", "voice_id": voice_id, "transcript": text, "target": result.target,
                    "simulation": self.simulation}
        amount = proposal["amount_nano"]
        return {"type": "voice_proposal", "voice_id": voice_id, "transcript": text,
                "customer": proposal["customer"], "amount_nano": None if amount is None else str(amount),
                "candidates": proposal["candidates"], "message": proposal["message"],
                "simulation": self.simulation}

    async def finish_assistant(self, assistant, preparsed: dict | None = None) -> dict[str, Any]:
        """M8C (docs/67 §2): resolve an Ask Till run into exactly one of ``voice_proposal``,
        ``voice_navigate``, ``assistant_answer`` or ``assistant_clarify``.

        ``assistant`` carries the per-connection context, the seller's aliases and the read-only
        query runner. Order: local navigation matcher (roster + aliases guard), then the v3 intent
        (stack C's preparsed audio object, the parser's ``parse_assistant``, or the offline grammar),
        then :func:`app.assistant.decide` (authoritative local validation and resolution).
        """
        from .assistant import CustomerResolver, decide
        from .assistant_contracts import FRAME_ANSWER, FRAME_CLARIFY
        if self.state != LISTENING:
            raise VoiceError("Not listening")
        generation, voice_id = self._generation, self.voice_id
        text = self.transcript
        if not text.strip():
            self._fail()
            raise VoiceError("No speech recognized")
        self.state = PROCESSING
        started = time.perf_counter()
        intent_ms, cost_nano, path, local_match = 0.0, 0, PATH_LOCAL, False
        try:
            customers = self._customers()
            if inspect.isawaitable(customers):
                customers = await customers
            self._check_current(generation)
            self._usernames(customers)
            aliases = assistant.aliases(customers)
            resolver = CustomerResolver(customers, aliases)
            target = self._matcher.match(text, resolver.pseudo_usernames())
            if target is not None:
                local_match = True
                path = PATH_AUDIO_LLM if preparsed is not None else PATH_LOCAL
                frame = {"type": "voice_navigate", "voice_id": voice_id, "transcript": text, "target": target,
                         "simulation": self.simulation}
            else:
                if preparsed is not None:
                    output, path = preparsed, PATH_AUDIO_LLM
                else:
                    intent_started = time.perf_counter()
                    output, cost_nano, sent = await assistant.intent(self._parser, text, customers, aliases)
                    intent_ms = (time.perf_counter() - intent_started) * 1000
                    path = PATH_LLM if sent else PATH_LOCAL
                self._check_current(generation)
                decision = decide(output, text, customers, assistant.context, aliases)
                frame = {"voice_id": voice_id, "transcript": text, "simulation": self.simulation}
                if decision.kind == "navigate":
                    frame = {"type": "voice_navigate", **frame, "target": decision.target}
                elif decision.kind == "proposal":
                    proposal = self._validated(decision.proposal, customers)
                    amount = proposal["amount_nano"]
                    frame = {"type": "voice_proposal", "voice_id": voice_id, "transcript": text,
                             "customer": proposal["customer"],
                             "amount_nano": None if amount is None else str(amount),
                             "candidates": proposal["candidates"], "message": proposal["message"],
                             "simulation": self.simulation}
                elif decision.kind == "answer":
                    answer = await assistant.answer(decision.query, decision.customer)
                    frame = {"type": FRAME_ANSWER, "voice_id": voice_id, "transcript": text, "query": decision.query,
                             **answer, "simulation": self.simulation}
                else:
                    candidates = self._roster_members(decision.candidates, customers)
                    frame = {"type": FRAME_CLARIFY, "voice_id": voice_id, "transcript": text,
                             "reason": decision.reason, "question": decision.question, "heard": decision.heard,
                             "candidates": candidates,
                             "amount_nano": None if decision.amount is None else str(decision.amount),
                             "simulation": self.simulation}
            self._check_current(generation)
            assistant.context.touch()
        except VoiceError as exc:
            if generation == self._generation:
                self._fail()
            error = VoiceError(str(exc))
            error.cost_nano = getattr(exc, "cost_nano", 0) or cost_nano
            raise error from None
        except DomainError as exc:
            if generation == self._generation:
                self._fail()
            raise VoiceError(str(exc)) from None
        except Exception:
            if generation == self._generation:
                self._fail()
            raise VoiceError("Could not understand that; try again") from None
        self.metrics = {"parse_ms": round((time.perf_counter() - started) * 1000, 3),
                        "intent_ms": round(intent_ms, 3), "path": path, "cost_nano": cost_nano,
                        "local_match": int(local_match)}
        self.state = PROPOSED
        return frame

    async def _parse(self, text: str, customers: list) -> IntentResult:
        """Run the configured parser: the M8B intent interface, else the M8 proposal interface."""
        parse_intent = getattr(self._parser, "parse_intent", None)
        if callable(parse_intent):
            result = await parse_intent(text, customers)
            if not isinstance(result, IntentResult):
                raise VoiceError("Could not understand the charge")
            return result
        simulated = getattr(self._parser, "simulation", False) is True
        parse_metered = getattr(self._parser, "parse_metered", None)
        if callable(parse_metered):  # the ledgered M8 Claude parser (stack D)
            proposal, cost_nano, sent = await parse_metered(text, customers)
            return proposal_result(self._shape(proposal), cost_nano=cost_nano, request_sent=sent,
                                   path=PATH_LLM if sent else PATH_LOCAL)
        proposal = await self._parser.parse(text, customers)
        return proposal_result(self._shape(proposal), path=PATH_LOCAL if simulated else PATH_LLM,
                               request_sent=not simulated)

    @staticmethod
    def _shape(proposal: Any) -> dict:
        if type(proposal) is not dict or set(proposal) != {"customer", "amount_nano", "candidates", "message"} \
                or type(proposal["candidates"]) is not list:
            raise VoiceError("Could not understand the charge")
        return proposal

    @staticmethod
    def _usernames(customers: Any) -> list[str]:
        if type(customers) is not list:
            raise VoiceError("Could not understand the charge")
        return [c["username"] for c in customers if type(c) is dict and type(c.get("username")) is str]

    @staticmethod
    def _roster_members(items, customers: list) -> list[dict]:
        """Defence in depth for clarification candidates: each is exactly one roster member."""
        out = []
        for item in items:
            if type(item) is not dict or set(item) != {"customer_id", "username"}:
                raise VoiceError("Could not understand the charge")
            if sum(1 for c in customers if c == item) != 1:
                raise VoiceError("Customer is not one of this seller's customers")
            out.append({"customer_id": item["customer_id"], "username": item["username"]})
        if len(out) > MAX_CANDIDATES or len({c["customer_id"] for c in out}) != len(out):
            raise VoiceError("Could not understand the charge")
        return out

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
