"""M8 voice kit: live Claude parses spend against the persistent bench ledger and US$5.00 cap.

Offline only: the Messages API is a loopback stand-in, keys are throwaway strings, the ledger
lives in a temporary directory, and no server is started.
"""
import asyncio
import json
import os

import pytest

from app import voice_bench as vb
from app import voice_kit
from app.charge_parser import TOOL_NAME, ClaudeChargeParser
from app.orders import OrderEngine
from app.provision import provision_mock
from app.voice import VoiceSession
from app.voice_contracts import TranscriptEvent, VoiceError

KEY = "sk-test-not-a-real-key-kit-ledger"
ROSTER = [{"customer_id": 1005, "username": "johaan_jis"}, {"customer_id": 1006, "username": "maria_santos"}]
CHARGE = {"amount_decimal": "0.3", "customer_username": "johaan_jis", "customer_candidates": [],
          "asset": "GRAM", "intent": "charge"}


class Provider:
    def __init__(self, usage=(900, 120), with_usage=True, status=200, stop="tool_use"):
        self.usage, self.with_usage, self.status, self.stop, self.calls = usage, with_usage, status, stop, 0

    async def __call__(self, url, headers, body, timeout):
        self.calls += 1
        message = {"type": "message", "stop_reason": self.stop,
                   "content": [{"type": "tool_use", "id": "t", "name": TOOL_NAME, "input": CHARGE}]}
        if self.with_usage:
            message["usage"] = {"input_tokens": self.usage[0], "output_tokens": self.usage[1]}
        return self.status, json.dumps(message).encode()


def ledgered(tmp_path, provider, model="claude-opus-5-5", **kw):
    inner = ClaudeChargeParser(KEY, model, transport=provider)
    return vb.LedgeredChargeParser(inner, ledger_path=tmp_path / "ledger.json", **kw), inner


def ledger(tmp_path):
    return json.loads((tmp_path / "ledger.json").read_text())


def run(coro):
    return asyncio.run(coro)


def test_live_parse_reserves_then_settles_from_usage(tmp_path):
    provider = Provider()
    parser, inner = ledgered(tmp_path, provider)
    seen = {}
    real = inner.parse_detailed

    async def spy(text, customers):
        # The worst case is persisted BEFORE the request is sent.
        data = ledger(tmp_path)
        seen["before"] = (data["spent_nano_usd"], [r["status"] for r in data["requests"]])
        return await real(text, customers)
    inner.parse_detailed = spy
    proposal = run(parser.parse("charge johaan zero point three grams", ROSTER))
    assert proposal["customer"] == {"customer_id": 1005, "username": "johaan_jis"}
    assert proposal["amount_nano"] == 300_000_000
    worst = vb.cost_nano_usd("claude-opus-5-5", len(inner.encoded_request("charge johaan zero point three grams",
                                                                          ROSTER)) + vb.TOOL_OVERHEAD_TOKENS,
                             inner.max_tokens)
    assert seen["before"] == (worst, ["reserved"])
    data = ledger(tmp_path)
    assert data["spent_nano_usd"] == vb.cost_nano_usd("claude-opus-5-5", 900, 120)
    assert [r["status"] for r in data["requests"]] == ["settled"] and provider.calls == 1
    assert oct(os.stat(tmp_path / "ledger.json").st_mode & 0o777) == "0o600"
    assert KEY not in (tmp_path / "ledger.json").read_text() and KEY not in repr(parser)


def test_cap_refuses_the_parse_before_any_request(tmp_path):
    (tmp_path / "ledger.json").write_text(json.dumps({"version": 1, "cap_nano_usd": 5 * vb.NANO_USD,
                                                      "spent_nano_usd": 5 * vb.NANO_USD - 1000, "requests": []}))
    provider = Provider()
    parser, _ = ledgered(tmp_path, provider)
    with pytest.raises(VoiceError) as exc:
        run(parser.parse("charge johaan zero point three grams", ROSTER))
    assert str(exc.value) == "Voice spend limit reached"
    assert provider.calls == 0
    assert ledger(tmp_path)["spent_nano_usd"] == 5 * vb.NANO_USD - 1000 and ledger(tmp_path)["requests"] == []


def test_repeated_parses_never_exceed_the_total_cap(tmp_path):
    provider = Provider(with_usage=False)  # every request stays charged at its worst case
    parser, _ = ledgered(tmp_path, provider, model="claude-opus-5-5", cap_usd=0.30)
    sent = refused = 0
    for _ in range(20):
        try:
            run(parser.parse("charge johaan zero point three grams", ROSTER))
            sent += 1
        except VoiceError as exc:
            assert str(exc) == "Voice spend limit reached"
            refused += 1
    data = ledger(tmp_path)
    assert sent == provider.calls and sent >= 1 and refused >= 1
    assert data["spent_nano_usd"] <= round(0.30 * vb.NANO_USD)
    assert all(r["status"] == "charged_worst_case" for r in data["requests"])


def test_failed_request_with_usage_is_settled_and_without_usage_stays_worst_case(tmp_path):
    parser, _ = ledgered(tmp_path, Provider(stop="refusal"))
    with pytest.raises(VoiceError):
        run(parser.parse("charge johaan zero point three grams", ROSTER))
    first = ledger(tmp_path)["requests"][0]
    assert first["status"] == "settled" and first["cost_nano_usd"] == vb.cost_nano_usd("claude-opus-5-5", 900, 120)
    parser2, _ = ledgered(tmp_path, Provider(status=500))
    with pytest.raises(VoiceError):
        run(parser2.parse("charge johaan zero point three grams", ROSTER))
    second = ledger(tmp_path)["requests"][1]
    assert second["status"] == "charged_worst_case"
    assert ledger(tmp_path)["spent_nano_usd"] == first["cost_nano_usd"] + second["reserved_nano_usd"]


def test_currency_refusal_sends_and_reserves_nothing(tmp_path):
    provider = Provider()
    parser, _ = ledgered(tmp_path, provider)
    proposal = run(parser.parse("charge johaan five dollars", ROSTER))
    assert proposal["customer"] is None and proposal["amount_nano"] is None and proposal["message"]
    assert provider.calls == 0 and not (tmp_path / "ledger.json").exists()


def test_unreadable_or_locked_ledger_refuses_safely(tmp_path):
    (tmp_path / "ledger.json").write_text("{not json")
    provider = Provider()
    parser, _ = ledgered(tmp_path, provider)
    with pytest.raises(VoiceError) as exc:
        run(parser.parse("charge johaan zero point three grams", ROSTER))
    assert str(exc.value) == "Voice spend limit unavailable" and provider.calls == 0
    assert (tmp_path / "ledger.json").read_text() == "{not json"  # never reset
    (tmp_path / "ledger.json").unlink()
    holder = vb.SpendLedger(tmp_path / "ledger.json")
    try:
        with pytest.raises(VoiceError) as exc:
            run(parser.parse("charge johaan zero point three grams", ROSTER))
        assert str(exc.value) == "Voice spend limit unavailable" and provider.calls == 0
    finally:
        holder.close()


def test_voice_session_turns_the_cap_into_a_safe_voice_error(tmp_path):
    (tmp_path / "ledger.json").write_text(json.dumps({"version": 1, "cap_nano_usd": 5 * vb.NANO_USD,
                                                      "spent_nano_usd": 5 * vb.NANO_USD, "requests": []}))
    provider = Provider()
    parser, _ = ledgered(tmp_path, provider)
    session = VoiceSession(parser, lambda: ROSTER)
    session.start("v1")
    session.accept(TranscriptEvent(text="charge johaan zero point three grams", final=True, simulation=False))
    with pytest.raises(VoiceError) as exc:
        run(session.finish())
    assert str(exc.value) == "Voice spend limit reached" and provider.calls == 0


def test_only_live_priced_parsers_can_be_ledgered(tmp_path):
    from app.charge_parser import OfflineChargeParser
    with pytest.raises(ValueError):
        vb.LedgeredChargeParser(OfflineChargeParser(), ledger_path=tmp_path / "l.json")


def test_kit_wraps_the_live_parser_with_the_default_ledger(tmp_path, monkeypatch):
    database = tmp_path / "kit.db"
    with OrderEngine(database) as engine:
        provision_mock(engine)
    monkeypatch.setattr(vb, "DEFAULT_LEDGER", tmp_path / "home-ledger.json")
    captured = {}
    import app.main as main_module
    real_create = main_module.create_app

    def spy(**kw):
        captured.update(kw)
        return real_create(**kw)
    monkeypatch.setattr(main_module, "create_app", spy)

    def key(name, value):
        path = tmp_path / name
        path.write_text(value)
        os.chmod(path, 0o600)
        return str(path)
    args = voice_kit.parse_args(["serve", "--database", str(database), "--enable-live-voice",
                                 "--authorize-paid-api", "--verified-audio-format",
                                 "--claude-model", "claude-haiku-5-5",
                                 "--deepgram-key-file", key("dg.key", "dg-test-not-a-key"),
                                 "--claude-key-file", key("cl.key", KEY)])
    _, live = voice_kit.build_app(args, environ={})
    parser = captured["voice_parser"]
    assert live is True and isinstance(parser, vb.LedgeredChargeParser)
    assert parser.simulation is False and parser.model == "claude-haiku-5-5" and parser.ledger_path is None
    assert KEY not in repr(parser)
    assert not (tmp_path / "home-ledger.json").exists()  # nothing is opened until a live parse
    provider = Provider()
    parser._parser._transport = provider
    run(parser.parse("charge johaan zero point three grams", ROSTER))
    data = json.loads((tmp_path / "home-ledger.json").read_text())
    assert data["cap_nano_usd"] == 5 * vb.NANO_USD and data["requests"][0]["model"] == "claude-haiku-5-5"
    assert data["requests"][0]["status"] == "settled" and provider.calls == 1
