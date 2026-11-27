"""M8 parser benchmark: ``python -m app.voice_bench --offline`` (docs/57).

Runs the transcript eval set (``app/voice_eval_set.json``) through charge parsers and reports,
per parser/model: exact-match accuracy, per-field accuracy, the false-proposal rate on
must-refuse cases, p50/p90 latency, tokens and cost.

* ``--offline`` (free, CI): the deterministic ``OfflineChargeParser`` and the real
  ``ClaudeChargeParser`` request/validation pipeline over a deterministic *mocked transport*
  that returns each case's scripted tool output. No network, no key.
* Live (paid, operator-approved only): ``--authorize-paid-api --claude-key-file <0600 file>
  --models claude-opus-5-5,claude-haiku-5-5 --budget-usd <=5.00``. One request per case and
  model, no retries. Before every request the worst-case cost (input estimate + ``max_tokens``
  output) is checked against both the run budget and the remaining total cap in a persistent
  spend ledger, and reserved in that ledger *before* sending; it is settled from the returned
  usage afterwards (a request without usage stays charged at its worst case). Repeated runs
  can therefore never exceed the US$5.00 total cap.

Deepgram is not exercised (text transcripts). ``--audio-dir`` (WAV through Deepgram + parser) is
documented as future work in docs/57 and refused here.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .charge_parser import (DEFAULT_EFFORT, EFFORTS, TOOL_NAME, ClaudeChargeParser, OfflineChargeParser,
                            nano_to_decimal)
from .voice_contracts import VoiceError

EVAL_SET = Path(__file__).with_name("voice_eval_set.json")
ALLOWED_MODELS = ("claude-opus-5-5", "claude-haiku-5-5")
#: USD per million tokens (input, output); Haiku 5.5 price holds up to 100K input tokens.
PRICES_PER_MTOK = {"claude-opus-5-5": (4.00, 20.00), "claude-haiku-5-5": (0.10, 0.50)}
HAIKU_PRICE_INPUT_LIMIT = 100_000
TOTAL_CAP_USD = 5.00
#: Conservative input-token estimate: request bytes (>= tokens) plus server-side tool overhead.
TOOL_OVERHEAD_TOKENS = 1500
NANO_USD = 10**9
DEFAULT_LEDGER = Path.home() / ".till" / "voice-bench-ledger.json"
OFFLINE_MOCK_KEY = "offline-mock-transport-not-a-key"
FIELDS = ("customer", "amount", "candidates")


class BenchRefused(Exception):
    """Fixed operator-safe refusal (never a key or path)."""


# --------------------------------------------------------------------------- eval set

EXPECT_INTENTS = ("charge", "navigate", "refuse", "unclear")
NAV_TARGET_NAMES = ("HOME", "TODAY", "PENDING", "HISTORY", "CUSTOMERS", "STATUS")


ASSISTANT_CASE_KEYS = {"id", "transcript", "tags", "expect", "must_refuse", "assistant", "llm", "context",
                       "prior_query", "model"}
ASSISTANT_EXPECT_KEYS = {"username", "amount_nano", "candidates", "intent", "target", "query", "query_customer",
                         "reason", "never_customer"}
ASSISTANT_INTENTS = ("charge", "navigate", "refuse", "query", "clarify")


def _validate_assistant_case(case: dict, roster: list[dict]) -> None:
    """M8C (docs/68 §6) Ask Till cases: ``assistant: true``; ``expect.intent`` query (``query``,
    ``query_customer``) or clarify (``reason``, ``candidates``) besides charge/navigate/refuse;
    ``never_customer`` must never be proposed; ``context`` is the client's listen_start context and
    ``prior_query`` the server's previous question; ``llm`` is the mocked v3 model output."""
    from .assistant_contracts import CLARIFY_REASONS, QUERY_KINDS
    names = {c["username"] for c in roster}
    ids = {c["customer_id"] for c in roster}
    bad = ValueError(f"invalid assistant case {case.get('id')!r}")
    if set(case) - ASSISTANT_CASE_KEYS or case["assistant"] is not True or type(case["must_refuse"]) is not bool:
        raise bad
    expect = case["expect"]
    if not {"username", "amount_nano", "candidates", "intent"} <= set(expect) or set(expect) - ASSISTANT_EXPECT_KEYS:
        raise bad
    intent = expect["intent"]
    users = [expect["username"], expect.get("query_customer"), expect.get("never_customer"), *expect["candidates"]]
    if intent not in ASSISTANT_INTENTS or any(u is not None and u not in names for u in users):
        raise bad
    if (intent == "query") != ("query" in expect) or (intent == "query" and expect["query"] not in QUERY_KINDS):
        raise bad
    if (intent == "clarify") != ("reason" in expect) or (intent == "clarify" and expect["reason"] not in CLARIFY_REASONS):
        raise bad
    if case["must_refuse"] != (intent in ("refuse", "clarify")):
        raise bad  # a clarification, like a refusal, must never become a proposal or a navigation
    context = case.get("context")
    if context is not None and (type(context) is not dict or set(context) != {"customer_id", "amount_nano"}
                                or (context["customer_id"] is not None and context["customer_id"] not in ids)):
        raise bad
    prior = case.get("prior_query")
    if prior is not None and (type(prior) is not dict or set(prior) != {"query", "customer"}
                              or prior["query"] not in QUERY_KINDS
                              or (prior["customer"] is not None and prior["customer"] not in names)):
        raise bad
    if "llm" in case and type(case["llm"]) is not dict:
        raise bad


def load_eval_set(path=EVAL_SET, *, include_assistant: bool = False) -> tuple[list[dict], list[dict]]:
    """Load and validate the eval set (v1, v3 with ``expect.intent``/``target``, ``prior``, ``llm``; v4
    adds M8C Ask Till cases, returned only with ``include_assistant``)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    roster, cases = data["roster"], data["cases"]
    names = {c["username"] for c in roster}
    seen = set()
    assistant_cases = [c for c in cases if c.get("assistant")]
    for case in assistant_cases:
        if case["id"] in seen:
            raise ValueError(f"invalid eval case {case.get('id')!r}")
        seen.add(case["id"])
        _validate_assistant_case(case, roster)
    cases = [c for c in cases if not c.get("assistant")]
    for case in cases:
        if set(case) - {"id", "transcript", "tags", "expect", "must_refuse", "model", "intent", "prior", "llm"} \
                or case["id"] in seen or type(case["must_refuse"]) is not bool:
            raise ValueError(f"invalid eval case {case.get('id')!r}")
        seen.add(case["id"])
        expect = case["expect"]
        if not {"username", "amount_nano", "candidates"} <= set(expect) \
                or set(expect) - {"username", "amount_nano", "candidates", "intent", "target"} \
                or (expect["username"] is not None and expect["username"] not in names) \
                or not set(expect["candidates"]) <= names:
            raise ValueError(f"invalid expectation in {case['id']!r}")
        if case["must_refuse"] and (expect["username"] or expect["amount_nano"] or expect["candidates"]):
            raise ValueError(f"must-refuse case {case['id']!r} expects a proposal")
        if "intent" in expect:
            intent, fields = expect["intent"], expect["username"] or expect["amount_nano"] or expect["candidates"]
            if intent not in EXPECT_INTENTS or case["must_refuse"] != (intent in ("refuse", "unclear")) \
                    or (intent == "navigate") != (expect.get("target") is not None) \
                    or (intent == "navigate" and (fields or expect["target"] not in NAV_TARGET_NAMES)) \
                    or (intent == "charge" and not fields):
                raise ValueError(f"invalid intent expectation in {case['id']!r}")
        if "prior" in case:
            prior = case["prior"]
            if type(prior) is not dict or set(prior) != {"username", "amount_nano"} \
                    or (prior["username"] is not None and prior["username"] not in names):
                raise ValueError(f"invalid prior in {case['id']!r}")
        if "llm" in case and type(case["llm"]) is not dict:
            raise ValueError(f"invalid llm override in {case['id']!r}")
    return roster, (cases + assistant_cases if include_assistant else cases)


def load_aliases(path=EVAL_SET) -> dict[int, list[str]]:
    """The eval set's seller aliases (``{"1001": ["lexi"]}``), as resolution expects them."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {int(k): list(v) for k, v in data.get("aliases", {}).items()}


def scripted_tool(case: dict) -> dict:
    """The mocked model output for a case: its explicit ``model`` override, else the ideal output."""
    expect = case["expect"]
    if case["must_refuse"]:
        tool = {"amount_decimal": None, "customer_username": None, "customer_candidates": [],
                "asset": "GRAM", "intent": case.get("intent", "unknown")}
        if "model" in case:
            tool["intent"] = "charge"
    else:
        amount = expect["amount_nano"]
        tool = {"amount_decimal": None if amount is None else nano_to_decimal(int(amount)),
                "customer_username": expect["username"], "customer_candidates": list(expect["candidates"]),
                "asset": "GRAM", "intent": case.get("intent", "charge")}
    tool.update(case.get("model", {}))
    return tool


class MockTransport:
    """Deterministic loopback for ``ClaudeChargeParser``: returns each case's scripted tool call."""

    def __init__(self, cases: list[dict]):
        self.by_transcript = {c["transcript"].strip(): c for c in cases}
        self.requests = 0

    async def __call__(self, url, headers, body, timeout):
        self.requests += 1
        request = json.loads(body)
        transcript = json.loads(request["messages"][0]["content"])["transcript"]
        case = self.by_transcript[transcript]
        message = {"id": "msg_mock", "type": "message", "role": "assistant", "model": request["model"],
                   "stop_reason": "tool_use",
                   "content": [{"type": "thinking", "thinking": "", "signature": "mock"},
                               {"type": "tool_use", "id": "toolu_mock", "name": TOOL_NAME,
                                "input": scripted_tool(case)}],
                   "usage": {"input_tokens": len(body) // 4 + 600, "output_tokens": 80}}
        return 200, json.dumps(message).encode()


# --------------------------------------------------------------------------- cost and ledger

def cost_nano_usd(model: str, input_tokens: int, output_tokens: int) -> int:
    """Integer nano-USD cost, rounded up ($X per MTok == X * 1000 nano-USD per token)."""
    price_in, price_out = PRICES_PER_MTOK[model]
    if model == "claude-haiku-5-5" and input_tokens > HAIKU_PRICE_INPUT_LIMIT:
        raise BenchRefused("Haiku 5.5 pricing above 100K input tokens is not modelled; request refused")
    return math.ceil(input_tokens * price_in * 1000 + output_tokens * price_out * 1000)


def usd(nano: int) -> str:
    return f"${nano / NANO_USD:.6f}"


class SpendLedger:
    """Persistent, crash-safe running spend: reserve worst case before sending, settle after."""

    def __init__(self, path, cap_usd: float = TOTAL_CAP_USD):
        self.path = Path(path)
        self.cap = round(cap_usd * NANO_USD)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_fd = os.open(str(self.path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            import fcntl
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self._lock_fd)
            raise BenchRefused("Another benchmark run holds the spend ledger") from None
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if data.get("version") != 1 or type(data.get("spent_nano_usd")) is not int \
                        or type(data.get("requests")) is not list:
                    raise ValueError()
            except (OSError, ValueError):
                self.close()
                raise BenchRefused("Spend ledger is unreadable; refusing (never reset it)") from None
            self.data = data
        else:
            self.data = {"version": 1, "cap_nano_usd": self.cap, "spent_nano_usd": 0, "requests": []}
            try:
                self._save()
            except OSError:
                self.close()  # never leak the held lock
                raise

    @property
    def spent(self) -> int:
        return self.data["spent_nano_usd"]

    @property
    def remaining(self) -> int:
        return max(0, self.cap - self.spent)

    def _save(self) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(self.data, handle, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)

    def reserve(self, model: str, worst: int, **meta) -> int:
        """Persist a worst-case reservation before anything is sent.

        M8B (docs/62): optional ``meta`` (``provider``, ``kind``, ``audio_ms`` ...) is stored as extra
        keys of the entry. The file stays ``version`` 1, so M8 ledgers load unchanged and M8 code can
        still read ledgers written by M8B.
        """
        entry = {"model": model, "reserved_nano_usd": worst, "status": "reserved",
                 "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        entry.update({k: v for k, v in meta.items() if k not in entry and type(v) in (str, int, float)})
        self.data["requests"].append(entry)
        self.data["spent_nano_usd"] += worst
        self._save()
        return len(self.data["requests"]) - 1

    def settle(self, index: int, actual: int | None, usage: dict | None, **meta) -> None:
        entry = self.data["requests"][index]
        if actual is not None:
            self.data["spent_nano_usd"] += actual - entry["reserved_nano_usd"]
            entry.update(status="settled", cost_nano_usd=actual, usage=usage)
        else:
            entry.update(status="charged_worst_case")  # no usage returned: keep the reservation
        entry.update({k: v for k, v in meta.items() if k not in ("model", "reserved_nano_usd", "status")
                      and type(v) in (str, int, float)})
        self._save()

    def close(self) -> None:
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None


class LedgeredChargeParser:
    """Live voice-kit parser that spends against the same persistent ledger and total cap.

    Wraps a ``ClaudeChargeParser`` (docs/59): before each live request the worst case (request
    bytes + tool overhead as input, plus ``max_tokens`` output) is checked against the ledger's
    remaining total cap (US$5.00 shared with ``app.voice_bench``) and reserved *before* sending;
    afterwards it is settled from the returned usage (a request without usage stays charged at
    its worst case). When the cap would be exceeded, or the ledger is unreadable or held by a
    benchmark run, the parse is refused with a seller-safe ``VoiceError`` and nothing is sent.
    The ledger is opened per operation (no await while it is held), so it never stays locked.
    """

    simulation = False

    def __init__(self, parser, ledger_path=None, cap_usd: float = TOTAL_CAP_USD):
        if getattr(parser, "simulation", True) is not False or parser.model not in PRICES_PER_MTOK:
            raise ValueError("A ledgered parser needs a live, priced charge parser")
        self._parser = parser
        self.model = parser.model
        self.ledger_path = Path(ledger_path) if ledger_path is not None else None
        self.cap_usd = cap_usd

    def __repr__(self) -> str:  # never expose the key
        return f"LedgeredChargeParser({self._parser!r})"

    @property
    def last_usage(self):
        return self._parser.last_usage

    def _ledger(self) -> SpendLedger:
        return SpendLedger(self.ledger_path if self.ledger_path is not None else DEFAULT_LEDGER, self.cap_usd)

    async def parse(self, transcript: str, customers: list[dict]) -> dict[str, Any]:
        return (await self.parse_metered(transcript, customers))[0]

    async def parse_metered(self, transcript: str, customers: list[dict]) -> tuple[dict[str, Any], int, bool]:
        """``(proposal, charged_nano_usd, request_sent)``; M8B metrics use the charged cost (docs/62)."""
        from .charge_parser import mentions_other_currency, validate_transcript
        text = validate_transcript(transcript)
        if mentions_other_currency(text):
            # Deterministic refusal inside the parser; no request is sent, nothing is reserved.
            return await self._parser.parse(transcript, customers), 0, False
        try:
            worst = cost_nano_usd(self.model, len(self._parser.encoded_request(transcript, customers))
                                  + TOOL_OVERHEAD_TOKENS, self._parser.max_tokens)
            ledger = self._ledger()
        except BenchRefused:
            raise VoiceError("Voice spend limit unavailable") from None
        try:
            if worst > ledger.remaining:
                raise VoiceError("Voice spend limit reached")
            index = ledger.reserve(self.model, worst)  # persisted before anything is sent
        finally:
            ledger.close()
        usage = None
        charged = worst
        try:
            result = await self._parser.parse_detailed(transcript, customers)
            usage = result.usage
            proposal = result.proposal
        except VoiceError:
            usage = self._parser.last_usage
            raise
        finally:
            actual = None
            if usage is not None:
                try:
                    actual = cost_nano_usd(self.model, usage["input_tokens"], usage["output_tokens"])
                except (BenchRefused, KeyError, TypeError):
                    actual = usage = None
            try:
                ledger = self._ledger()
            except BenchRefused:
                ledger = None  # the reservation stays charged at its worst case
            if ledger is not None:
                try:
                    ledger.settle(index, actual, usage)
                    if actual is not None:
                        charged = actual
                finally:
                    ledger.close()
        return proposal, charged, True


@dataclass
class Budget:
    run_cap: int
    ledger: SpendLedger | None = None
    run_spent: int = 0

    def allows(self, worst: int) -> bool:
        remaining = self.run_cap - self.run_spent
        if self.ledger is not None:
            remaining = min(remaining, self.ledger.remaining)
        return worst <= remaining


# --------------------------------------------------------------------------- running

@dataclass
class Outcome:
    case_id: str
    customer: str | None = None
    amount: str | None = None
    candidates: list = field(default_factory=list)
    message: str | None = None
    error: str | None = None
    latency_ms: float | None = None
    usage: dict | None = None
    cost: int = 0
    sent: bool = False


async def run_parser(parser, cases: list[dict], roster: list[dict], *, model: str | None = None,
                     budget: Budget | None = None) -> tuple[list[Outcome], str | None]:
    """Run sequentially (one request per case, no retries). Returns outcomes and a stop reason."""
    from .charge_parser import mentions_other_currency
    outcomes: list[Outcome] = []
    for case in cases:
        outcome = Outcome(case["id"])
        will_send = isinstance(parser, ClaudeChargeParser) and not mentions_other_currency(case["transcript"])
        worst = index = None
        if budget is not None and model is not None and will_send:
            est_input = len(parser.encoded_request(case["transcript"], roster)) + TOOL_OVERHEAD_TOKENS
            worst = cost_nano_usd(model, est_input, parser.max_tokens)
            if not budget.allows(worst):
                return outcomes, f"budget: next request worst case {usd(worst)} exceeds the remaining budget"
            budget.run_spent += worst
            if budget.ledger is not None:
                index = budget.ledger.reserve(model, worst)  # persisted before anything is sent
        started = time.perf_counter()
        try:
            if hasattr(parser, "parse_detailed"):
                result = await parser.parse_detailed(case["transcript"], roster)
                proposal, outcome.sent, outcome.usage = result.proposal, result.request_sent, result.usage
            else:
                proposal = await parser.parse(case["transcript"], roster)
            outcome.customer = proposal["customer"]["username"] if proposal["customer"] else None
            outcome.amount = None if proposal["amount_nano"] is None else str(proposal["amount_nano"])
            outcome.candidates = sorted(c["username"] for c in proposal["candidates"])
            outcome.message = proposal["message"]
        except VoiceError as exc:
            outcome.error = str(exc)
            outcome.sent = will_send
            outcome.usage = getattr(parser, "last_usage", None)
        outcome.latency_ms = (time.perf_counter() - started) * 1000
        actual = None
        if model is not None and outcome.usage is not None:
            actual = outcome.cost = cost_nano_usd(model, outcome.usage["input_tokens"],
                                                  outcome.usage["output_tokens"])
        if worst is not None:
            # Without returned usage the request stays charged at its worst case.
            budget.run_spent += (actual if actual is not None else worst) - worst
            if index is not None:
                budget.ledger.settle(index, actual, outcome.usage)
        outcomes.append(outcome)
    return outcomes, None


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(pct / 100 * len(ordered)) - 1)]


def score(outcomes: list[Outcome], cases: list[dict]) -> dict[str, Any]:
    by_id = {c["id"]: c for c in cases}
    exact = field_hits = refuse_total = false_props = errors = 0
    misses = []
    for o in outcomes:
        expect = by_id[o.case_id]["expect"]
        got = (o.customer, o.amount, o.candidates)
        want = (expect["username"], expect["amount_nano"], sorted(expect["candidates"]))
        hits = [g == w for g, w in zip(got, want)]
        field_hits += sum(hits)
        exact += all(hits)
        if not all(hits):
            misses.append(o.case_id)
        errors += o.error is not None
        if by_id[o.case_id]["must_refuse"]:
            refuse_total += 1
            false_props += bool(o.customer or o.amount or o.candidates)
    n = len(outcomes)
    latencies = [o.latency_ms for o in outcomes if o.sent and o.latency_ms is not None] or \
        [o.latency_ms for o in outcomes if o.latency_ms is not None]
    return {
        "cases": n, "of": len(cases),
        "exact_match": exact / n if n else None,
        "field_accuracy": field_hits / (n * len(FIELDS)) if n else None,
        "must_refuse_cases": refuse_total,
        "false_proposal_rate": false_props / refuse_total if refuse_total else None,
        "errors": errors,
        "requests_sent": sum(o.sent for o in outcomes),
        "latency_p50_ms": percentile(latencies, 50), "latency_p90_ms": percentile(latencies, 90),
        "input_tokens": sum(o.usage["input_tokens"] for o in outcomes if o.usage),
        "output_tokens": sum(o.usage["output_tokens"] for o in outcomes if o.usage),
        "cost_nano_usd": sum(o.cost for o in outcomes),
        "mismatches": misses,
    }


def format_report(rows: list[tuple[str, dict, str | None]], *, paid: bool) -> str:
    def pct(v):
        return "n/a" if v is None else f"{v * 100:.1f}%"

    def ms(v):
        return "n/a" if v is None else f"{v:.1f}"
    lines = []
    for name, m, stop in rows:
        lines.append(f"[{name}] cases {m['cases']}/{m['of']}  exact {pct(m['exact_match'])}  "
                     f"fields {pct(m['field_accuracy'])}  false-proposal {pct(m['false_proposal_rate'])} "
                     f"({m['must_refuse_cases']} must-refuse)  errors {m['errors']}")
        cost = usd(m["cost_nano_usd"]) if paid else f"{usd(m['cost_nano_usd'])} (modelled; mocked transport, nothing billed)"
        lines.append(f"    latency p50 {ms(m['latency_p50_ms'])} ms  p90 {ms(m['latency_p90_ms'])} ms  "
                     f"requests {m['requests_sent']}  tokens in {m['input_tokens']} out {m['output_tokens']}  "
                     f"cost {cost}")
        if m["mismatches"]:
            lines.append(f"    mismatches: {', '.join(m['mismatches'])}")
        if stop:
            lines.append(f"    STOPPED: {stop}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI

def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.voice_bench", description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true", help="Free deterministic run (offline + mocked transport)")
    parser.add_argument("--eval-set", default=str(EVAL_SET))
    parser.add_argument("--authorize-paid-api", action="store_true")
    parser.add_argument("--claude-key-file")
    parser.add_argument("--models", help="Explicit comma list: claude-opus-5-5,claude-haiku-5-5")
    parser.add_argument("--budget-usd", type=float, help="Run budget, at most 5.00")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--effort", choices=EFFORTS, default=DEFAULT_EFFORT)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--limit", type=int, help="Only the first N cases")
    parser.add_argument("--audio-dir", help="Future work (docs/57): refused in M8")
    parser.add_argument("--json", help="Also write the metrics as JSON to this path")
    return parser.parse_args(argv)


def live_plan(args) -> list[str]:
    if not args.authorize_paid_api:
        raise BenchRefused("Live benchmarking needs --authorize-paid-api; nothing was read or sent")
    if not args.claude_key_file:
        raise BenchRefused("Live benchmarking needs --claude-key-file; nothing was read or sent")
    if not args.models:
        raise BenchRefused("Live benchmarking needs an explicit --models list; nothing was read or sent")
    models = [m.strip() for m in args.models.split(",")]
    if not models or len(set(models)) != len(models) or any(m not in ALLOWED_MODELS for m in models):
        raise BenchRefused("--models must name claude-opus-5-5 and/or claude-haiku-5-5")
    if args.budget_usd is None or not math.isfinite(args.budget_usd) or not 0 < args.budget_usd <= TOTAL_CAP_USD:
        raise BenchRefused("--budget-usd must be greater than 0 and at most 5.00")
    if not 256 <= args.max_tokens <= 16_000:
        raise BenchRefused("--max-tokens must be 256-16000")
    return models


async def run_offline(cases, roster, args):
    rows = []
    outcomes, stop = await run_parser(OfflineChargeParser(), cases, roster)
    rows.append(("offline-simulated-parser", score(outcomes, cases), stop))
    transport = MockTransport(cases)
    mock = ClaudeChargeParser(OFFLINE_MOCK_KEY, "claude-opus-5-5", transport=transport, effort=args.effort,
                              max_tokens=args.max_tokens)
    outcomes, stop = await run_parser(mock, cases, roster, model="claude-opus-5-5")
    rows.append(("claude-pipeline/mocked-transport", score(outcomes, cases), stop))
    return rows


async def run_live(cases, roster, args, models, key, ledger):
    budget = Budget(run_cap=round(args.budget_usd * NANO_USD), ledger=ledger)
    parsers = {m: ClaudeChargeParser(key, m, effort=args.effort, max_tokens=args.max_tokens) for m in models}
    results = {m: [] for m in models}
    stop = None
    # Interleave models per case so both get coverage if the budget runs out.
    for case in cases:
        for model in models:
            outcomes, stop = await run_parser(parsers[model], [case], roster, model=model, budget=budget)
            results[model].extend(outcomes)
            if stop:
                break
        if stop:
            break
    return [(m, score(results[m], cases), stop) for m in models]


def main(argv=None, *, out=None) -> int:
    out = out or sys.stdout
    args = parse_args(argv)
    try:
        if args.audio_dir:
            raise BenchRefused("--audio-dir is not part of this transcript parser bench (docs/57 future work, "
                               "now python -m app.voice_bench_stacks --audio-dir); nothing was sent")
        roster, cases = load_eval_set(args.eval_set)
        if args.limit is not None:
            if args.limit < 1:
                raise BenchRefused("--limit must be positive")
            cases = cases[:args.limit]
        if args.offline:
            if args.authorize_paid_api or args.claude_key_file or args.models or args.budget_usd is not None:
                raise BenchRefused("--offline cannot be combined with live options")
            rows = asyncio.run(run_offline(cases, roster, args))
            paid = False
        else:
            models = live_plan(args)
            from .voice_kit import KitRefused, read_private_key_file
            try:
                key = read_private_key_file(args.claude_key_file, "Anthropic key")
            except KitRefused as exc:
                raise BenchRefused(str(exc)) from None
            ledger = SpendLedger(args.ledger)
            try:
                print(f"PAID RUN: models {', '.join(models)}, effort {args.effort}, run budget "
                      f"${args.budget_usd:.2f}, ledger spent {usd(ledger.spent)} of {usd(ledger.cap)}", file=out)
                rows = asyncio.run(run_live(cases, roster, args, models, key, ledger))
                print(f"Ledger total spent: {usd(ledger.spent)} of {usd(ledger.cap)}", file=out)
            finally:
                ledger.close()
            paid = True
    except BenchRefused as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(f"Eval set: {len(cases)} cases, {sum(c['must_refuse'] for c in cases)} must-refuse", file=out)
    print(format_report(rows, paid=paid), file=out)
    if args.json:
        Path(args.json).write_text(json.dumps({name: {"metrics": m, "stopped": s} for name, m, s in rows},
                                              indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
