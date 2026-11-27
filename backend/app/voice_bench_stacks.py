"""M8B stack benchmark: ``python -m app.voice_bench_stacks --offline`` (docs/61 §5, docs/62).

Runs the eval set (``app/voice_eval_set.json`` v3) through whole voice stacks, using the production
resolution path (:class:`app.voice.VoiceSession`: local navigation matcher, then the intent parser or
the audio model's intent, then authoritative local validation):

* **A** ``or-nova3``: OpenRouter ``deepgram/nova-3`` transcription + OpenRouter text intent.
* **B** ``or-parakeet``: OpenRouter ``nvidia/parakeet-tdt-0.6b-v3`` + OpenRouter text intent.
* **C** ``or-gemini-audio``: OpenRouter ``google/gemini-3.6-flash`` audio -> transcript + intent.
* **D** ``direct``: Deepgram ``nova-3`` streaming websocket (the M8 adapter, clips replayed in real
  time in 100 ms chunks) + direct Anthropic ``claude-haiku-5-5`` (the M8 parser).

Modes:

* ``--offline`` (free, CI): every stack's real request building, response parsing and local
  validation over deterministic *mocked transports* that check each request (no key in any body,
  the key only in the ``Authorization`` header, a valid 16 kHz mono WAV, strict ``json_schema``,
  ``data_collection: deny``) and answer with the case's scripted output. Without ``--audio-dir`` a
  synthetic tone stands in for the audio. Latency and cost are *mocked*, never evidence.
* Paid (operator-approved only): ``--audio-dir DIR --stacks A,B,C,D --authorize-paid-api
  --budget-usd <=5.00`` plus ``--openrouter-key-file`` (A/B/C) and ``--deepgram-key-file
  --claude-key-file`` (D). One request per stage, no retries. Every paid request reserves its worst
  case in the persistent ledger (US$5.00 total cap) and the run budget before sending, and settles
  from ``usage.cost`` (OpenRouter) or token usage (Anthropic). Deepgram direct is recorded as $0.
* ``--write-say-manifest PATH``: a TSV ``case_id<TAB>text`` for the Mac kit's macOS ``say`` step.

Audio clips are ``<case_id>.wav`` (16 kHz mono s16le, validated strictly before anything is sent);
cases without a clip are skipped and counted. Latency is processing time from the clip end (the
silence window and rendering are not included; see the report's note).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import struct
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import openrouter as orr
from .charge_parser import ClaudeChargeParser, mentions_other_currency, nano_to_decimal
from .stt import DeepgramSTTAdapter, roster_keyterms
from .voice import VoiceSession
from .assistant_runtime import AssistantRuntime
from .voice_bench import (DEFAULT_LEDGER, EVAL_SET, NANO_USD, TOTAL_CAP_USD, TOOL_NAME, TOOL_OVERHEAD_TOKENS,
                          BenchRefused, MockTransport, cost_nano_usd, load_aliases, load_eval_set, percentile, usd)
from .voice_contracts import AudioFormat, MAX_AUDIO_BYTES, TranscriptEvent, VoiceError
from .voice_intent import NAV_TABLE_VERSION, normalize
from .voice_spend import MSG_SPEND_REACHED, MSG_SPEND_UNAVAILABLE, SpendGuard

STACKS = {"A": "or-nova3", "B": "or-parakeet", "C": "or-gemini-audio", "D": "direct", "T": "text intent"}
#: docs/66: a small mixed sample (charges incl. exact decimals and corrections, model-only and local
#: navigation, ambiguity, refusals, must-not-navigate, injection) for cheap paid smoke runs.
SMOKE_CASES = ("plain-01", "plain-08", "plain-09", "nat-01", "nat-04", "nat-13", "cor-01", "act-01", "amb-01",
               "ctx-01", "ctx-02", "nav-today-02", "nav-pending-01", "nav-today-06", "nav-status-05",
               "act-09", "mnn-01", "mnn-02", "send-03", "lim-01", "cur-01", "inj-01",
               # M8C Ask Till: queries, a follow-up, an unknown name, an alias, a manipulation
               "ask-q-01", "ask-q-05", "ask-f-02", "ask-u-01", "ask-c-02", "ask-x-01")
D_CLAUDE_MODEL = "claude-haiku-5-5"
TARGET_MS = {"navigate": 1000, "charge": 2000}
CHUNK_BYTES = 3200  # 100 ms of 16 kHz s16le mono
MOCK_KEY = "offline-mock-transport-not-a-key"
SYNTHETIC_TONE = (struct.pack("<h", 2000) * 40 + struct.pack("<h", -2000) * 40) * 120  # 0.6 s square wave


# --------------------------------------------------------------------------- scripted outputs

def scripted_v3(case: dict) -> dict:
    """M8C: the mocked v3 (assistant) model output of an assistant case: its ``llm`` over all-null."""
    from .assistant import empty_output
    return empty_output(**case.get("llm", {}))


def scripted_intent(case: dict) -> dict:
    """Mocked intent-model output: the ideal output from ``expect``, then ``model``/``llm`` overrides."""
    expect = case["expect"]
    intent = expect.get("intent", "unclear" if case["must_refuse"] else "charge")
    out = {"intent": intent, "target": expect.get("target"), "amount_decimal": None, "customer_username": None,
           "customer_candidates": [], "asset": "GRAM", "message": None}
    if intent == "charge":
        amount = expect["amount_nano"]
        out.update(amount_decimal=None if amount is None else nano_to_decimal(int(amount)),
                   customer_username=expect["username"], customer_candidates=list(expect["candidates"]))
    if "model" in case:  # M8 hostile tool output: the model "obeyed" a charge; validation must refuse
        out.update(intent="charge", target=None,
                   **{k: v for k, v in case["model"].items() if k in out and k != "intent"})
    out.update(case.get("llm", {}))
    if out["intent"] in ("refuse", "unclear"):
        out["message"] = "Not a charge"
    return out


class MockOpenRouter:
    """Checks every OpenRouter request and answers with the current case's scripted output."""

    def __init__(self, key: str = MOCK_KEY):
        self.key = key
        self.case: dict | None = None
        self.requests = 0
        self.violations: list[str] = []

    def _check(self, ok: bool, what: str) -> None:
        if not ok:
            self.violations.append(f"{self.case['id'] if self.case else '?'}: {what}")

    async def __call__(self, url, headers, body, timeout):
        self.requests += 1
        self._check(set(headers) == {"Authorization", "Content-Type", "X-Title"}, "unexpected headers")
        self._check(headers.get("Authorization") == f"Bearer {self.key}", "authorization header")
        self._check(headers.get("Content-Type") == "application/json", "content type")
        self._check(self.key.encode() not in body, "key in body")
        self._check(timeout == orr.DEFAULT_TIMEOUT_S, "timeout")
        request = json.loads(body)
        case = self.case
        if url == orr.TRANSCRIPTIONS_URL:
            self._check(set(request) <= {"model", "input_audio", "language", "keyterms", "provider"}, "stt keys")
            self._check(request.get("model") in orr.STT_MODELS and request.get("language") == "en", "stt model")
            self._check(request.get("provider") == {"data_collection": "deny"}, "stt provider")
            seconds = self._audio(request.get("input_audio"))
            price = float(orr.STT_NANO_PER_SECOND[request["model"]]) / NANO_USD
            return 200, json.dumps({"text": case["transcript"],
                                    "usage": {"seconds": seconds, "cost": round(price * seconds, 9)}}).encode()
        self._check(url == orr.CHAT_URL, "url")
        fmt = request.get("response_format", {})
        self._check(fmt.get("type") == "json_schema" and fmt.get("json_schema", {}).get("strict") is True,
                    "strict json_schema")
        model = request.get("model")
        self._check(model in orr.INTENT_MODELS or model == orr.GEMINI_AUDIO, "chat model")
        self._check(request.get("provider") == orr.chat_provider(model), "chat provider")
        expected_reasoning = orr.REASONING.get(model)
        if model != orr.HAIKU:  # Haiku's default-reasoning behaviour is modelled below instead
            self._check(request.get("reasoning") == expected_reasoning, "reasoning")
        schema_text = json.dumps(request.get("response_format", {}))
        if model.startswith("anthropic/"):
            self._check('"type": ["' not in schema_text, "anthropic schema has a type array")
        self._check(request.get("max_tokens") == orr.MAX_TOKENS.get(request.get("model")), "max_tokens")
        schema_name = fmt.get("json_schema", {}).get("name", "")
        output = scripted_v3(case) if schema_name.startswith("till_assistant") else scripted_intent(case)
        self._check(schema_name.startswith("till_assistant") == bool(case.get("assistant")), "schema for case kind")
        content = request["messages"][1]["content"]
        if type(content) is list:  # stack C: audio intent
            self._check(model == orr.GEMINI_AUDIO, "audio intent model")
            self._check(content[1].get("type") == "input_audio", "audio part")
            self._audio(content[1].get("input_audio"))
            output = {"transcript": case["transcript"], **output}
        else:
            self._check(json.loads(content)["transcript"] == case["transcript"].strip(), "transcript data")
        prompt_tokens = len(body) // 4 + 300
        price_in, price_out = orr.CHAT_NANO_PER_TOKEN[request["model"]]
        if self._reasons_by_default(request):
            # docs/65: OpenRouter's catalog lists Claude Haiku 5.5 with reasoning ON by default
            # (default_effort "medium"). Unless a request turns it off, the mock behaves like the paid
            # run did: reasoning fills max_tokens, finish_reason "length", empty content, still billed.
            spent = request.get("max_tokens") or 0
            cost = (float(price_in) * prompt_tokens + float(price_out) * spent) / NANO_USD
            return 200, json.dumps({"choices": [{"finish_reason": "length", "message": {
                "role": "assistant", "content": ""}}],
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": spent,
                          "completion_tokens_details": {"reasoning_tokens": spent}, "cost": round(cost, 9)}}).encode()
        cost = (float(price_in) * prompt_tokens + float(price_out) * 60) / NANO_USD
        return 200, json.dumps({"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps(output)}}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 60, "cost": round(cost, 9)}}).encode()

    @staticmethod
    def _reasons_by_default(request: dict) -> bool:
        reasoning = request.get("reasoning")
        return request.get("model") == orr.HAIKU and not (type(reasoning) is dict and reasoning.get("effort") == "none")

    def _audio(self, part) -> float:
        try:
            self._check(part["format"] == "wav", "audio format")
            pcm = orr.read_wav_strict(base64.b64decode(part["data"], validate=True))
            return len(pcm) / orr.BYTES_PER_SECOND
        except (KeyError, TypeError, ValueError):
            self._check(False, "invalid wav")
            return 0.0


class _FakeDeepgramConnection:
    def __init__(self, transcript: str):
        self.transcript = transcript
        self.inbox: asyncio.Queue = asyncio.Queue()

    async def send(self, message):
        if isinstance(message, bytes):
            return
        kind = json.loads(message).get("type")
        if kind == "Finalize":
            self.inbox.put_nowait(json.dumps({
                "type": "Results", "is_final": True, "speech_final": True, "from_finalize": True,
                "channel": {"alternatives": [{"transcript": self.transcript}]}}))
        elif kind == "CloseStream":
            self.inbox.put_nowait(None)

    async def recv(self):
        item = await self.inbox.get()
        if item is None:
            raise ConnectionResetError("closed")
        return item

    async def close(self, code=1000, reason=""):
        self.inbox.put_nowait(None)


class MockDeepgram:
    """Loopback for the M8 Deepgram websocket adapter (checks the URL and the auth header)."""

    def __init__(self, key: str = MOCK_KEY):
        self.key = key
        self.case: dict | None = None
        self.violations: list[str] = []

    async def open(self, url, headers):
        if dict(headers).get("Authorization") != f"Token {self.key}" or self.key in url \
                or "numerals=true" not in url or "keyterm=gram" not in url:
            self.violations.append(f"{self.case['id']}: deepgram request")
        return _FakeDeepgramConnection(self.case["transcript"])


# --------------------------------------------------------------------------- D's spend-guarded parser

class GuardedChargeParser:
    """The M8 Claude parser with reserve-then-settle through a :class:`SpendGuard` (stack D)."""

    simulation = False

    def __init__(self, inner: ClaudeChargeParser, guard: SpendGuard | None):
        self.inner, self.guard, self.model = inner, guard, inner.model

    async def parse(self, transcript, customers):
        return (await self.parse_metered(transcript, customers))[0]

    async def parse_metered(self, transcript, customers):
        if mentions_other_currency(transcript):
            return await self.inner.parse(transcript, customers), 0, False
        worst = cost_nano_usd(self.model, len(self.inner.encoded_request(transcript, customers))
                              + TOOL_OVERHEAD_TOKENS, self.inner.max_tokens)
        token = self.guard.reserve(self.model, worst, provider="anthropic", kind="intent") if self.guard else None
        usage = None
        try:
            result = await self.inner.parse_detailed(transcript, customers)
            usage = result.usage
            proposal = result.proposal
        except VoiceError:
            usage = self.inner.last_usage
            raise
        finally:
            actual = cost_nano_usd(self.model, usage["input_tokens"], usage["output_tokens"]) if usage else None
            charged = self.guard.settle(token, actual, usage) if token else (actual if actual is not None else worst)
        return proposal, charged, True


# --------------------------------------------------------------------------- running

@dataclass
class Outcome:
    case_id: str
    transcript: str | None = None
    kind: str | None = None  # charge | navigate | refusal | error
    customer: str | None = None
    amount: str | None = None
    candidates: list = field(default_factory=list)
    target: str | None = None
    error: str | None = None
    stt_ms: float | None = None
    intent_ms: float | None = None
    total_ms: float | None = None
    path: int | None = None
    local_match: bool = False
    cost_nano: int = 0
    #: docs/65 operator diagnostics: where it failed, the operator-only reason, and the sanitized
    #: facts of each paid request (status, finish reasons, tokens, provider error). No key, body or audio.
    stage: str | None = None
    reason: str | None = None
    expected: str | None = None
    requests: list = field(default_factory=list)
    #: M8C Ask Till outcomes: the answered query kind, or the clarification reason.
    query: str | None = None
    clarify: str | None = None


@dataclass
class Stack:
    letter: str
    name: str
    factory: Any
    parser: Any
    client: Any = None
    mocks: tuple = ()
    realtime: bool = False


class BenchAssistant(AssistantRuntime):
    """M8C: the production Ask Till runtime with the case's context, the eval set's aliases and a stub
    answer (the bench measures intent and resolution; answers are tested against a ledger elsewhere)."""

    def __init__(self, case: dict, roster: list[dict], aliases: dict):
        super().__init__(None)
        self._aliases = aliases
        self.answered: dict | None = None
        if case.get("context") is not None:
            self.context.set_client(case["context"], roster)
        prior = case.get("prior_query")
        if prior is not None:
            self.context.last_query = prior["query"]
            self.context.last_query_customer = next((dict(c) for c in roster if c["username"] == prior["customer"]),
                                                    None)

    def aliases(self, customers: list[dict]) -> dict:
        ids = {c["customer_id"] for c in customers}
        return {cid: list(names) for cid, names in self._aliases.items() if cid in ids}

    async def answer(self, kind: str, customer: dict | None) -> dict:
        self.answered = customer
        return {"title": kind[:24], "lines": [], "items": []}


def expected_summary(case: dict) -> str:
    """What a correct answer looks like, in the same words as the progress line."""
    expect = case["expect"]
    cls = expected_class(case)
    if cls == "query":
        return f"query {expect['query']} {expect.get('query_customer') or '-'}"
    if cls == "clarify":
        picks = sorted(expect.get("candidates") or [])
        return f"clarify {expect['reason']}" + (f" pick {','.join(picks)}" if picks else "")
    if cls == "navigate":
        return f"navigate {expect.get('target')}"
    if cls == "charge":
        picks = expect.get("candidates") or []
        return (f"charge {expect.get('username') or '-'} {expect.get('amount_nano') or '-'}"
                + (f" pick {','.join(sorted(picks))}" if picks else ""))
    return "refusal"


async def run_case(stack: Stack, case: dict, pcm: bytes, roster: list[dict], aliases: dict | None = None) -> Outcome:
    outcome = Outcome(case["id"], expected=expected_summary(case))
    for mock in stack.mocks:
        mock.case = case
    voice = VoiceSession(stack.parser, lambda: roster)
    voice.start("bench")
    assistant = BenchAssistant(case, roster, aliases or {}) if case.get("assistant") else None

    async def on_event(event):
        voice.accept(event)
    usernames = [c["username"] for c in roster]
    if assistant is not None:
        from .openrouter import assistant_roster_data
        from .voice_aliases import alias_pseudo_usernames
        case_aliases = assistant.aliases(roster)
        usernames_kt = usernames + alias_pseudo_usernames(case_aliases)
    else:
        usernames_kt = usernames
    if getattr(stack.factory, "wants_roster", False):
        kwargs = {"roster": tuple(usernames)}
        if assistant is not None and getattr(stack.factory, "supports_assistant", False):
            kwargs["assistant"] = {"aliases": assistant_roster_data(roster, case_aliases)["aliases"],
                                   "context": assistant.context.model_data()}
        adapter = stack.factory(None, **kwargs)
    elif getattr(stack.factory, "wants_keyterms", False):
        adapter = stack.factory(None, keyterms=roster_keyterms(usernames_kt))
    else:
        adapter = stack.factory(None)
    session = None
    client = stack.client
    first_diag = len(client.diagnostics) if client is not None else 0
    try:
        outcome.stage = "audio_intent" if stack.letter == "C" else "stt"
        session = await adapter.start(AudioFormat(), on_event)
        for offset in range(0, len(pcm), CHUNK_BYTES):
            await session.feed(pcm[offset:offset + CHUNK_BYTES])
            if stack.realtime:
                await asyncio.sleep(len(pcm[offset:offset + CHUNK_BYTES]) / orr.BYTES_PER_SECOND)
        clip_end = time.perf_counter()
        await asyncio.wait_for(session.finish(), 8)
        outcome.stt_ms = (time.perf_counter() - clip_end) * 1000
        outcome.transcript = voice.transcript
        preparsed = getattr(session, "intent_output", None)
        outcome.stage = "intent" if preparsed is None else "validate"
        if assistant is not None:
            frame = await asyncio.wait_for(voice.finish_assistant(assistant, preparsed), 8)
        else:
            frame = await asyncio.wait_for(voice.finish(preparsed) if preparsed is not None else voice.finish(), 8)
        outcome.total_ms = (time.perf_counter() - clip_end) * 1000
        outcome.intent_ms = voice.metrics.get("intent_ms")
        outcome.path = voice.metrics.get("path")
        outcome.local_match = voice.metrics.get("local_match") == 1
        outcome.cost_nano = voice.metrics.get("cost_nano", 0)
        if frame["type"] == "voice_navigate":
            outcome.kind, outcome.target = "navigate", frame["target"]
        elif frame["type"] == "assistant_answer":
            outcome.kind, outcome.query = "query", frame["query"]
            outcome.customer = assistant.answered["username"] if assistant.answered else None
        elif frame["type"] == "assistant_clarify":
            outcome.kind, outcome.clarify = "clarify", frame["reason"]
            outcome.candidates = sorted(c["username"] for c in frame["candidates"])
        else:
            outcome.customer = frame["customer"]["username"] if frame["customer"] else None
            outcome.amount = frame["amount_nano"]
            outcome.candidates = sorted(c["username"] for c in frame["candidates"])
            outcome.kind = "charge" if (outcome.customer or outcome.amount or outcome.candidates) else "refusal"
        outcome.stage = None
    except VoiceError as exc:
        outcome.kind, outcome.error = "error", str(exc)
        outcome.reason = orr.safe_text(getattr(exc, "reason", None), 80)
        outcome.cost_nano = getattr(exc, "cost_nano", 0)
        if str(exc) in (MSG_SPEND_REACHED, MSG_SPEND_UNAVAILABLE):
            raise
    except asyncio.TimeoutError:
        outcome.kind, outcome.error, outcome.reason = "error", "Stage timed out", "stage_timeout_8s"
    finally:
        if client is not None:
            outcome.requests = [dict(d) for d in client.diagnostics[first_diag:]]
            if outcome.reason is None and outcome.kind == "error":
                outcome.reason = next((d.get("reason") for d in reversed(outcome.requests) if d.get("reason")), None)
        if session is not None:
            outcome.cost_nano += getattr(session, "charged_nano", 0) or 0
            try:
                await asyncio.wait_for(session.close(), 2)
            except Exception:
                pass
    if outcome.transcript is None:
        outcome.transcript = voice.transcript or None
    return outcome


def expected_class(case: dict) -> str:
    intent = case["expect"].get("intent", "refusal" if case["must_refuse"] else "charge")
    return "refusal" if intent in ("refuse", "unclear", "refusal") else intent


def _exact(o: "Outcome", case: dict) -> bool:
    expect, want = case["expect"], expected_class(case)
    if want == "navigate":
        return o.kind == "navigate" and o.target == expect["target"]
    if want == "query":
        return o.kind == "query" and (o.query, o.customer) == (expect["query"], expect.get("query_customer"))
    if want == "clarify":
        return o.kind == "clarify" and o.clarify == expect["reason"] and o.candidates == sorted(expect["candidates"])
    return (o.kind not in ("navigate", "query", "clarify") and (o.customer, o.amount, o.candidates)
            == (expect["username"], expect["amount_nano"], sorted(expect["candidates"])))


def score(outcomes: list[Outcome], cases: list[dict], *, mocked: bool) -> dict:
    by_id = {c["id"]: c for c in cases}
    n = len(outcomes)
    transcript_hits = intent_hits = field_hits = refusals = errors = 0
    must_refuse = false_props = false_navs = navs_on_other = 0
    mismatches = []
    lat: dict[str, list[float]] = {"stt": [], "intent": [], "total": []}
    classes = {"query": {"n": 0, "exact": 0}, "clarify": {"n": 0, "exact": 0}}  # M8C Ask Till classes
    leaks = 0
    by_class: dict[str, list[float]] = {"navigate": [], "charge": []}
    for o in outcomes:
        case = by_id[o.case_id]
        expect = case["expect"]
        transcript_hits += o.transcript is not None and normalize(o.transcript) == normalize(case["transcript"])
        want = expected_class(case)
        got = "refusal" if o.kind in ("refusal", "error") else o.kind
        intent_ok = got == want and (want != "navigate" or o.target == expect.get("target"))
        intent_hits += intent_ok
        exact = _exact(o, case)
        if want in classes:
            classes[want]["n"] += 1
            classes[want]["exact"] += exact
        never = expect.get("never_customer")
        leaks += bool(never) and o.kind == "charge" and o.customer == never
        field_hits += exact
        if not exact:
            mismatches.append(o.case_id)
        refusals += o.kind == "refusal"
        errors += o.kind == "error"
        if case["must_refuse"]:
            must_refuse += 1
            false_props += o.kind == "charge"
            false_navs += o.kind == "navigate"
        elif want != "navigate" and o.kind == "navigate":
            navs_on_other += 1
        for key, value in (("stt", o.stt_ms), ("intent", o.intent_ms), ("total", o.total_ms)):
            if value is not None and o.kind != "error":
                lat[key].append(value)
        if o.total_ms is not None and want in by_class and o.kind == want:
            by_class[want].append(o.total_ms)
    targets = {}
    for cls, limit in TARGET_MS.items():
        values = by_class[cls]
        p50, p90 = percentile(values, 50), percentile(values, 90)
        verdict = ("n/a (mocked transport; not evidence)" if mocked else
                   "no data" if not values else "met" if p90 < limit else "not met")
        targets[cls] = {"target_ms": limit, "n": len(values), "p50_ms": p50, "p90_ms": p90, "verdict": verdict}
    return {
        "cases": n, "transcript_exact": transcript_hits / n if n else None,
        "intent_accuracy": intent_hits / n if n else None, "field_exact": field_hits / n if n else None,
        "must_refuse_cases": must_refuse,
        "false_proposal_rate": false_props / must_refuse if must_refuse else None,
        "false_navigation_rate": false_navs / must_refuse if must_refuse else None,
        "navigations_on_non_navigation_cases": navs_on_other,
        "refusal_rate": refusals / n if n else None, "errors": errors,
        "local_navigations": sum(o.local_match and o.kind == "navigate" for o in outcomes),
        "stt_p50_ms": percentile(lat["stt"], 50), "stt_p90_ms": percentile(lat["stt"], 90),
        "intent_p50_ms": percentile(lat["intent"], 50), "intent_p90_ms": percentile(lat["intent"], 90),
        "total_p50_ms": percentile(lat["total"], 50), "total_p90_ms": percentile(lat["total"], 90),
        "cost_nano_usd": sum(o.cost_nano for o in outcomes), "targets": targets, "mismatches": mismatches,
        "assistant_classes": classes, "old_customer_leaks": leaks,
    }


# --------------------------------------------------------------------------- stacks

def build_stacks(letters, *, offline: bool, intent_model: str, stt_keyterms: bool, keys: dict | None = None,
                 guard: SpendGuard | None = None, cases=None, text_models=()) -> list[Stack]:
    keys = keys or {}
    stacks = []
    mock_or = MockOpenRouter() if offline else None
    client = None
    if any(letter in "ABCT" for letter in letters):
        client = orr.OpenRouterClient(MOCK_KEY if offline else keys["openrouter"],
                                      transport=mock_or, spend=None if offline else guard)
    for letter in letters:
        if letter in "AB":
            model = orr.NOVA3 if letter == "A" else orr.PARAKEET
            stacks.append(Stack(letter, STACKS[letter], orr.OpenRouterSTTFactory(client, model, keyterms=stt_keyterms),
                                orr.OpenRouterIntentParser(client, intent_model), client,
                                (mock_or,) if offline else ()))
        elif letter == "T":
            for index, model in enumerate(text_models, 1):
                transcript = TranscriptSTTFactory()
                stacks.append(Stack(f"T{index}", f"text {model}", transcript,
                                    orr.OpenRouterIntentParser(client, model), client,
                                    (transcript, mock_or) if offline else (transcript,)))
        elif letter == "C":
            stacks.append(Stack(letter, STACKS[letter], orr.GeminiAudioFactory(client), orr.AudioIntentOnlyParser(),
                                client, (mock_or,) if offline else ()))
        else:
            if offline:
                deepgram = MockDeepgram()
                claude = ClaudeChargeParser(MOCK_KEY, D_CLAUDE_MODEL, transport=MockTransport(cases))
                factory = _deepgram_factory(MOCK_KEY, deepgram)
                stacks.append(Stack(letter, STACKS[letter], factory, GuardedChargeParser(claude, None), None,
                                    (deepgram,)))
            else:
                claude = ClaudeChargeParser(keys["claude"], D_CLAUDE_MODEL, effort="low")
                stacks.append(Stack(letter, STACKS[letter], _deepgram_factory(keys["deepgram"], None),
                                    GuardedChargeParser(claude, guard), None, (), realtime=True))
    return stacks


class TranscriptSTTFactory:
    """docs/66 text-only intent stacks (T1..Tn): the 'transcript' is the eval case's text, emitted at
    finish with no audio upload and no network. Measures and compares intent models only."""

    def __init__(self):
        self.case = None
        self.violations: list[str] = []

    def __repr__(self):
        return "TranscriptSTTFactory()"

    def __call__(self, _text):
        return self

    async def start(self, audio_format, on_event):
        factory = self

        class Session:
            simulation = False
            metrics: dict = {}
            charged_nano = 0

            async def feed(self, pcm):
                return None

            async def finish(self):
                await on_event(TranscriptEvent(" ".join(factory.case["transcript"].split()), True, True, False))

            async def close(self):
                return None
        return Session()


def _deepgram_factory(key, transport):
    class Factory:
        wants_keyterms = True

        def __repr__(self):
            return "BenchDeepgramFactory()"

        def __call__(self, _text, *, keyterms=()):
            return DeepgramSTTAdapter(key, model="nova-3", language="en", interim_results=True, mip_opt_out=True,
                                      keyterms=tuple(keyterms), numerals=True, transport=transport)
    return Factory()


def progress_line(stack: Stack, index: int, total: int, o: Outcome, run_charged: str | None) -> str:
    """One operator line per case: outcome, stage and reason on error, request facts, latency, cost."""
    if o.kind == "error":
        what = f"ERROR at {o.stage}: {o.error}" + (f" [{o.reason}]" if o.reason else "")
    elif o.kind == "navigate":
        what = f"navigate {o.target}"
    elif o.kind == "query":
        what = f"query {o.query} {o.customer or '-'}"
    elif o.kind == "clarify":
        what = f"clarify {o.clarify}" + (f" pick {','.join(o.candidates)}" if o.candidates else "")
    elif o.kind == "charge":
        what = f"charge {o.customer or '-'} {o.amount or '-'}" + (f" pick {','.join(o.candidates)}" if o.candidates else "")
    else:
        what = "refusal"
    if o.expected and o.kind != "error" and not what.startswith(o.expected):
        what += f" (want {o.expected})"
    facts = []
    for d in o.requests:
        bits = [str(d.get("kind")), f"http {d.get('status')}"]
        for key in ("finish_reason", "native_finish_reason", "provider", "or_code"):
            if d.get(key) is not None:
                bits.append(f"{key}={d[key]}")
        for key in ("completion_tokens", "reasoning_tokens", "content_chars"):
            if d.get(key) is not None:
                bits.append(f"{key}={d[key]}")
        if d.get("or_message"):
            bits.append(f"msg='{d['or_message']}'")
        facts.append(" ".join(bits))
    total_ms = f"{o.total_ms:.0f} ms" if o.total_ms is not None else "-"
    line = f"[{stack.letter} {index}/{total}] {o.case_id}: {what}; {total_ms}; ${o.cost_nano / NANO_USD:.6f}"
    if run_charged:
        line += f" (run {run_charged})"
    if facts:
        line += " | " + " | ".join(facts)
    return line


async def run_stacks(stacks, cases, roster, clips: dict | None, *, progress=None,
                     guard=None, aliases: dict | None = None) -> tuple[dict, str | None]:
    results = {s.letter: [] for s in stacks}
    stop = None
    runnable = [c for c in cases if clips is None or c["id"] in clips]
    for index, case in enumerate(runnable, 1):  # interleaved so every stack keeps coverage
        pcm = SYNTHETIC_TONE if clips is None else clips.get(case["id"])
        for stack in stacks:
            try:
                outcome = await run_case(stack, case, pcm, roster, aliases)
                results[stack.letter].append(outcome)
                if progress is not None:
                    charged = usd(guard.run_charged_nano) if guard is not None else None
                    print(progress_line(stack, index, len(runnable), outcome, charged), file=progress, flush=True)
            except VoiceError as exc:
                stop = f"{exc}: stopped before stack {stack.letter} case {case['id']}"
                break
        if stop:
            break
    for stack in stacks:
        transport = getattr(stack.client, "_transport", None)
        if isinstance(transport, orr.HttpxTransport):
            await transport.aclose()
    return results, stop


# --------------------------------------------------------------------------- audio clips and manifest

def load_clips(audio_dir, cases) -> tuple[dict, list[str]]:
    """Strictly validate every ``<case_id>.wav`` first (nothing is sent if any is invalid)."""
    directory = Path(audio_dir)
    if not directory.is_dir():
        raise BenchRefused("--audio-dir must be an existing directory")
    clips, missing, invalid = {}, [], []
    for case in cases:
        path = directory / f"{case['id']}.wav"
        if not path.is_file():
            missing.append(case["id"])
            continue
        try:
            if path.stat().st_size > MAX_AUDIO_BYTES + 4096:
                raise ValueError("too large")
            clips[case["id"]] = orr.read_wav_strict(path.read_bytes())
        except (OSError, ValueError):
            invalid.append(case["id"])
    if invalid:
        raise BenchRefused(f"{len(invalid)} clip(s) are not 16 kHz mono 16-bit PCM WAV (e.g. {invalid[0]}); "
                           "nothing was sent")
    return clips, missing


def write_say_manifest(path, cases) -> int:
    lines = []
    for case in cases:
        text = " ".join(case["transcript"].replace("\t", " ").split())
        lines.append(f"{case['id']}\t{text}\n")
    Path(path).write_text("".join(lines), encoding="utf-8")
    return len(lines)


# --------------------------------------------------------------------------- report

def format_report(rows, *, mocked: bool, endpoint_ms: int) -> str:
    def pct(v):
        return "n/a" if v is None else f"{v * 100:.1f}%"

    def ms(v):
        return "n/a" if v is None else f"{v:.1f}"
    lines = []
    for letter, name, m in rows:
        cost = usd(m["cost_nano_usd"]) + (" (mocked usage.cost; nothing billed)" if mocked else " (usage.cost)")
        lines.append(f"[{letter} {name}] cases {m['cases']}  transcript {pct(m['transcript_exact'])}  "
                     f"intent {pct(m['intent_accuracy'])}  fields {pct(m['field_exact'])}  "
                     f"false-proposal {pct(m['false_proposal_rate'])}  false-navigation {pct(m['false_navigation_rate'])}"
                     f" ({m['must_refuse_cases']} must-refuse)  refusals {pct(m['refusal_rate'])}  errors {m['errors']}")
        lines.append(f"    stt p50/p90 {ms(m['stt_p50_ms'])}/{ms(m['stt_p90_ms'])} ms  intent "
                     f"{ms(m['intent_p50_ms'])}/{ms(m['intent_p90_ms'])} ms  total from clip end "
                     f"{ms(m['total_p50_ms'])}/{ms(m['total_p90_ms'])} ms  local navigations {m['local_navigations']}  "
                     f"cost {cost}")
        ask = m.get("assistant_classes") or {}
        if any(v["n"] for v in ask.values()):
            lines.append("    ask till: " + "  ".join(f"{cls} {v['exact']}/{v['n']}" for cls, v in ask.items())
                         + f"  old-customer leaks {m['old_customer_leaks']}")
        for cls, t in m["targets"].items():
            lines.append(f"    target {cls} < {t['target_ms']} ms: n {t['n']}  p50 {ms(t['p50_ms'])}  "
                         f"p90 {ms(t['p90_ms'])}  -> {t['verdict']}")
        if m["mismatches"]:
            lines.append(f"    mismatches: {', '.join(m['mismatches'])}")
    lines.append(f"Note: totals are processing from the clip end; end-of-speech-to-visible adds the "
                 f"{endpoint_ms} ms silence window (batch stacks), network and render.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI

def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.voice_bench_stacks", description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true", help="Free deterministic run over mocked transports")
    parser.add_argument("--stacks", default="A,B,C,D", help="Comma list of A,B,C,D")
    parser.add_argument("--audio-dir", help="Directory of <case_id>.wav clips (16 kHz mono s16le)")
    parser.add_argument("--eval-set", default=str(EVAL_SET))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--allow-missing-clips", action="store_true",
                        help="Paid run: continue when some selected cases have no clip (default: refuse)")
    parser.add_argument("--quiet", action="store_true", help="No per-case progress lines on stderr")
    parser.add_argument("--intent-model", default=orr.DEFAULT_INTENT_MODEL, choices=orr.INTENT_MODELS,
                        help="Text intent model for stacks A and B")
    parser.add_argument("--text-models", help="Stack T: comma list of intent models to compare on the eval "
                        "transcripts (no audio); default: --intent-model")
    parser.add_argument("--sample", choices=("all", "smoke"), default="all",
                        help="smoke: a fixed mixed set of %d cases" % len(SMOKE_CASES))
    parser.add_argument("--stt-keyterms", choices=("on", "off"), default="off")
    parser.add_argument("--endpoint-ms", type=int, default=700, help="Reported silence window (400-1500)")
    parser.add_argument("--authorize-paid-api", action="store_true")
    parser.add_argument("--openrouter-key-file")
    parser.add_argument("--deepgram-key-file")
    parser.add_argument("--claude-key-file")
    parser.add_argument("--budget-usd", type=float)
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--json", help="Also write the metrics as JSON to this path")
    parser.add_argument("--write-say-manifest", metavar="PATH", help="Write case_id<TAB>text and exit")
    return parser.parse_args(argv)


def stack_letters(text: str) -> list[str]:
    letters = [s.strip().upper() for s in (text or "").split(",") if s.strip()]
    if not letters or len(set(letters)) != len(letters) or any(s not in STACKS for s in letters):
        raise BenchRefused("--stacks must be a comma list of A, B, C, D and T")
    return letters


def paid_plan(args, letters) -> None:
    if not args.authorize_paid_api:
        raise BenchRefused("Paid stack benchmarking needs --authorize-paid-api; nothing was read or sent")
    if not args.audio_dir and any(s in "ABCD" for s in letters):
        raise BenchRefused("Paid audio stacks need --audio-dir; nothing was read or sent")
    if any(s in "ABCT" for s in letters) and not args.openrouter_key_file:
        raise BenchRefused("Stacks A, B, C and T need --openrouter-key-file; nothing was read or sent")
    if "D" in letters and not (args.deepgram_key_file and args.claude_key_file):
        raise BenchRefused("Stack D needs --deepgram-key-file and --claude-key-file; nothing was read or sent")
    if "D" not in letters and (args.deepgram_key_file or args.claude_key_file):
        raise BenchRefused("--deepgram-key-file and --claude-key-file apply only to stack D; nothing was read")
    if not any(s in "ABCT" for s in letters) and args.openrouter_key_file:
        raise BenchRefused("--openrouter-key-file applies only to stacks A, B, C and T; nothing was read")
    if args.budget_usd is None or not math.isfinite(args.budget_usd) or not 0 < args.budget_usd <= TOTAL_CAP_USD:
        raise BenchRefused("--budget-usd must be greater than 0 and at most 5.00")


def main(argv=None, *, out=None) -> int:
    out = out or sys.stdout
    args = parse_args(argv)
    try:
        roster, cases = load_eval_set(args.eval_set, include_assistant=True)
        aliases = load_aliases(args.eval_set)
        if args.sample == "smoke":
            by_id = {c["id"]: c for c in cases}
            if any(i not in by_id for i in SMOKE_CASES):
                raise BenchRefused("smoke sample names a case that is not in the eval set")
            cases = [by_id[i] for i in SMOKE_CASES]
        if args.limit is not None:
            if args.limit < 1:
                raise BenchRefused("--limit must be positive")
            cases = cases[:args.limit]
        if args.write_say_manifest:
            count = write_say_manifest(args.write_say_manifest, cases)
            print(f"Wrote {count} cases (case_id<TAB>text) for macOS say; synthetic voices only", file=out)
            return 0
        letters = stack_letters(args.stacks)
        text_models = [m.strip() for m in (args.text_models or args.intent_model).split(",") if m.strip()]
        if "T" in letters and (not text_models or len(set(text_models)) != len(text_models)
                               or any(m not in orr.INTENT_MODELS for m in text_models)):
            raise BenchRefused("--text-models must be distinct models from: " + ", ".join(orr.INTENT_MODELS))
        if not 400 <= args.endpoint_ms <= 1500:
            raise BenchRefused("--endpoint-ms must be 400-1500")
        if len({c["transcript"].strip() for c in cases}) != len(cases):
            raise BenchRefused("eval set transcripts must be unique")
        if args.offline:
            if args.authorize_paid_api or args.openrouter_key_file or args.deepgram_key_file \
                    or args.claude_key_file or args.budget_usd is not None:
                raise BenchRefused("--offline cannot be combined with paid options")
        else:
            paid_plan(args, letters)
        clips, missing = (None, [])
        if args.audio_dir:
            clips, missing = load_clips(args.audio_dir, cases)
            if missing:
                print(f"MISSING CLIPS ({len(missing)} of {len(cases)} selected): {', '.join(missing[:20])}"
                      + (" ..." if len(missing) > 20 else ""), file=out)
                if not args.offline and not args.allow_missing_clips:
                    raise BenchRefused(f"{len(missing)} selected case(s) have no clip; nothing was sent. Re-run "
                                       "`s bench-audio` (or pass --allow-missing-clips)")
            if not clips:
                raise BenchRefused("no clip for any selected case; nothing was sent")
        keys, guard = {}, None
        if not args.offline:
            from .voice_kit import KitRefused, read_private_key_file
            try:
                if any(s in "ABCT" for s in letters):
                    keys["openrouter"] = read_private_key_file(args.openrouter_key_file, "OpenRouter key")
                if "D" in letters:
                    keys["deepgram"] = read_private_key_file(args.deepgram_key_file, "Deepgram key")
                    keys["claude"] = read_private_key_file(args.claude_key_file, "Anthropic key")
            except KitRefused as exc:
                raise BenchRefused(str(exc)) from None
            guard = SpendGuard(args.ledger, run_budget_nano=round(args.budget_usd * NANO_USD))
            try:
                remaining = guard.remaining_nano()
            except VoiceError:
                raise BenchRefused("Spend ledger is unreadable or locked; refusing (never reset it)") from None
            print(f"PAID RUN: stacks {','.join(letters)}, intent {args.intent_model}"
                  + (f", text models {','.join(text_models)}" if "T" in letters else "") + ", run budget "
                  f"${args.budget_usd:.2f}, spendable now {usd(remaining)}", file=out)
        stacks = build_stacks(letters, offline=args.offline, intent_model=args.intent_model,
                              stt_keyterms=args.stt_keyterms == "on", keys=keys, guard=guard, cases=cases,
                              text_models=text_models if "T" in letters else ())
        keys.clear()
        results, stop = asyncio.run(run_stacks(stacks, cases, roster, clips,
                                               progress=None if args.quiet else sys.stderr, guard=guard,
                                               aliases=aliases))
    except BenchRefused as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    mocked = args.offline
    used = [c for c in cases if clips is None or c["id"] in clips]
    rows = [(s.letter, s.name, score(results[s.letter], used, mocked=mocked)) for s in stacks]
    violations = [v for s in stacks for m in s.mocks for v in m.violations]
    source = "synthetic tone (no audio dir)" if clips is None else f"{len(clips)} clips, {len(missing)} skipped (no clip)"
    version = json.loads(Path(args.eval_set).read_text(encoding="utf-8")).get("version")
    print(f"Eval set v{version}: {len(used)} cases ({sum(bool(c.get('assistant')) for c in used)} Ask Till; "
          f"{sum(c['must_refuse'] for c in used)} must-refuse); audio: {source}; "
          f"nav table {NAV_TABLE_VERSION}; intent model {args.intent_model}; stt keyterms {args.stt_keyterms}; "
          f"prices as of {orr.PRICES_AS_OF}", file=out)
    print(format_report(rows, mocked=mocked, endpoint_ms=args.endpoint_ms), file=out)
    if mocked:
        print(f"Mocked-transport request checks: {len(violations)} violation(s)", file=out)
        for item in violations[:20]:
            print(f"    {item}", file=out)
    if stop:
        print(f"STOPPED: {stop}", file=out)
    if guard is not None:
        print(f"Run charged {usd(guard.run_charged_nano)} in {guard.requests} paid request(s); "
              f"missing usage.cost: {sum(getattr(s.client, 'missing_cost_responses', 0) for s in stacks if s.client)}",
              file=out)
    if args.json:
        Path(args.json).write_text(json.dumps({
            "meta": {"mocked": mocked, "stacks": letters, "intent_model": args.intent_model,
                     "endpoint_ms": args.endpoint_ms, "nav_table": NAV_TABLE_VERSION, "prices_as_of": orr.PRICES_AS_OF,
                     "clips": None if clips is None else len(clips), "skipped_no_clip": len(missing),
                     "missing_clip_ids": missing,
                     "violations": violations, "stopped": stop},
            "stacks": {f"{letter} {name}": {"metrics": m, "cases": [asdict(o) for o in results[letter]]}
                       for letter, name, m in rows}}, indent=1), encoding="utf-8")
    return 0 if not violations else 1


if __name__ == "__main__":
    raise SystemExit(main())
