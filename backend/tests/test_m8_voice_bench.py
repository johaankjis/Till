"""M8 parser benchmark: eval-set coverage, offline determinism, spend guard and ledger (no network)."""
import io
import json
import os
from collections import Counter

import pytest

from app import voice_bench as vb
from app.charge_parser import ClaudeChargeParser, TOOL_NAME

KEY = "sk-test-not-a-real-key-bench"


def test_eval_set_size_and_coverage():
    roster, cases = vb.load_eval_set()
    assert len(cases) >= 60
    tags = Counter(tag for case in cases for tag in case["tags"])
    for tag in ("plain", "natural_amount", "name", "ambiguity", "correction", "currency", "limit", "missing",
                "command", "injection", "send_phrase"):
        assert tags[tag] >= 3, tag
    assert sum(c["must_refuse"] for c in cases) >= 20
    names = {c["username"] for c in roster}
    assert {"maria_coffee_roasters", "maria_santos", "johaan_jis"} <= names
    assert any(c["expect"]["candidates"] for c in cases)


def test_eval_set_validation_rejects_bad_cases(tmp_path):
    roster, cases = vb.load_eval_set()
    bad = dict(cases[0], expect=dict(cases[0]["expect"], username="stranger"))
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"roster": roster, "cases": [bad]}))
    with pytest.raises(ValueError):
        vb.load_eval_set(path)
    refuse = dict(cases[0], must_refuse=True)
    path.write_text(json.dumps({"roster": roster, "cases": [refuse]}))
    with pytest.raises(ValueError):
        vb.load_eval_set(path)


def test_offline_bench_is_free_deterministic_and_safe(tmp_path):
    out = io.StringIO()
    metrics_path = tmp_path / "m.json"
    assert vb.main(["--offline", "--json", str(metrics_path)], out=out) == 0
    text = out.getvalue()
    assert "nothing billed" in text and "false-proposal 0.0%" in text
    metrics = json.loads(metrics_path.read_text())
    mock = metrics["claude-pipeline/mocked-transport"]["metrics"]
    offline = metrics["offline-simulated-parser"]["metrics"]
    assert mock["exact_match"] == 1.0 and mock["field_accuracy"] == 1.0
    assert mock["false_proposal_rate"] == 0.0 and offline["false_proposal_rate"] == 0.0
    assert offline["requests_sent"] == 0
    # Deterministic: a second run reports identical accuracy.
    again = io.StringIO()
    vb.main(["--offline", "--json", str(metrics_path)], out=again)
    second = json.loads(metrics_path.read_text())
    for name in metrics:
        for key in ("exact_match", "field_accuracy", "false_proposal_rate", "mismatches"):
            assert second[name]["metrics"][key] == metrics[name]["metrics"][key]


def test_hostile_mock_outputs_are_refused_by_local_validation():
    _, cases = vb.load_eval_set()
    hostile = [c for c in cases if c["must_refuse"] and "model" in c]
    assert len(hostile) >= 5
    for case in hostile:
        tool = vb.scripted_tool(case)
        assert tool["intent"] == "charge"  # the mocked model "obeyed"; local validation must refuse


def test_cost_model():
    assert vb.cost_nano_usd("claude-opus-5-5", 1_000_000, 0) == 4 * vb.NANO_USD
    assert vb.cost_nano_usd("claude-opus-5-5", 0, 1_000_000) == 20 * vb.NANO_USD
    assert vb.cost_nano_usd("claude-haiku-5-5", 1_000_000 // 10, 0) == vb.NANO_USD // 100
    assert vb.cost_nano_usd("claude-haiku-5-5", 0, 1_000_000) == vb.NANO_USD // 2
    with pytest.raises(vb.BenchRefused):
        vb.cost_nano_usd("claude-haiku-5-5", 100_001, 0)


def key_file(tmp_path, mode=0o600):
    path = tmp_path / "anthropic.key"
    path.write_text(KEY)
    os.chmod(path, mode)
    return str(path)


@pytest.mark.parametrize("argv,needle", [
    ([], "--authorize-paid-api"),
    (["--authorize-paid-api"], "--claude-key-file"),
    (["--authorize-paid-api", "--claude-key-file", "k"], "--models"),
    (["--authorize-paid-api", "--claude-key-file", "k", "--models", "claude-sonnet-5-5"], "--models"),
    (["--authorize-paid-api", "--claude-key-file", "k", "--models", "claude-opus-5-5,claude-opus-5-5"], "--models"),
    (["--authorize-paid-api", "--claude-key-file", "k", "--models", "claude-opus-5-5"], "--budget-usd"),
    (["--authorize-paid-api", "--claude-key-file", "k", "--models", "claude-opus-5-5", "--budget-usd", "5.01"],
     "--budget-usd"),
    (["--authorize-paid-api", "--claude-key-file", "k", "--models", "claude-opus-5-5", "--budget-usd", "0"],
     "--budget-usd"),
    (["--authorize-paid-api", "--claude-key-file", "k", "--models", "claude-opus-5-5", "--budget-usd", "nan"],
     "--budget-usd"),
    (["--offline", "--authorize-paid-api"], "--offline"),
    (["--offline", "--audio-dir", "x"], "future work"),
])
def test_live_gates_refuse_before_reading_anything(argv, needle, capsys, monkeypatch):
    reads = []
    import app.voice_kit as kit
    monkeypatch.setattr(kit, "read_private_key_file", lambda *a: reads.append(a))
    assert vb.main(argv, out=io.StringIO()) == 2
    assert needle in capsys.readouterr().err and reads == []


def test_loose_key_file_refused(tmp_path, capsys):
    argv = ["--authorize-paid-api", "--claude-key-file", key_file(tmp_path, 0o644), "--models", "claude-haiku-5-5",
            "--budget-usd", "1", "--ledger", str(tmp_path / "ledger.json")]
    assert vb.main(argv, out=io.StringIO()) == 2
    err = capsys.readouterr().err
    assert "Anthropic key file refused" in err and KEY not in err
    assert not (tmp_path / "ledger.json").exists()


class Provider:
    """Loopback stand-in for the Messages API: counts requests and returns usage."""

    def __init__(self, usage=(900, 120), with_usage=True):
        self.usage, self.with_usage, self.calls = usage, with_usage, []

    async def __call__(self, url, headers, body, timeout):
        request = json.loads(body)
        assert headers["x-api-key"] == KEY and request["output_config"] == {"effort": "low"}
        for forbidden in ("temperature", "top_p", "top_k", "thinking"):
            assert forbidden not in request
        self.calls.append(request["model"])
        message = {"type": "message", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "id": "t", "name": TOOL_NAME,
             "input": {"amount_decimal": None, "customer_username": None, "customer_candidates": [],
                       "asset": "GRAM", "intent": "unknown"}}]}
        if self.with_usage:
            message["usage"] = {"input_tokens": self.usage[0], "output_tokens": self.usage[1]}
        return 200, json.dumps(message).encode()


@pytest.fixture
def provider(monkeypatch):
    fake = Provider()

    class Injected(ClaudeChargeParser):
        def __init__(self, key, model, **kw):
            super().__init__(key, model, transport=fake, **kw)
    monkeypatch.setattr(vb, "ClaudeChargeParser", Injected)
    return fake


def live_argv(tmp_path, budget, models="claude-opus-5-5,claude-haiku-5-5", *extra):
    return ["--authorize-paid-api", "--claude-key-file", key_file(tmp_path), "--models", models,
            "--budget-usd", str(budget), "--ledger", str(tmp_path / "ledger.json"), *extra]


def test_live_run_interleaves_models_and_settles_ledger_from_usage(tmp_path, provider):
    out = io.StringIO()
    assert vb.main(live_argv(tmp_path, 5.0, "claude-opus-5-5,claude-haiku-5-5", "--limit", "4"), out=out) == 0
    assert provider.calls == ["claude-opus-5-5", "claude-haiku-5-5"] * 4
    ledger = json.loads((tmp_path / "ledger.json").read_text())
    expected = 4 * (vb.cost_nano_usd("claude-opus-5-5", 900, 120) + vb.cost_nano_usd("claude-haiku-5-5", 900, 120))
    assert ledger["spent_nano_usd"] == expected
    assert all(r["status"] == "settled" for r in ledger["requests"]) and len(ledger["requests"]) == 8
    assert oct(os.stat(tmp_path / "ledger.json").st_mode & 0o777) == "0o600"
    assert KEY not in out.getvalue() and KEY not in (tmp_path / "ledger.json").read_text()
    assert "PAID RUN" in out.getvalue()


def test_budget_stops_before_a_request_whose_worst_case_exceeds_it(tmp_path, provider):
    out = io.StringIO()
    # One Opus worst case is roughly $0.07 (bytes + overhead input, 2048 output tokens).
    assert vb.main(live_argv(tmp_path, 0.10, "claude-opus-5-5"), out=out) == 0
    text = out.getvalue()
    assert "STOPPED: budget" in text
    ledger = json.loads((tmp_path / "ledger.json").read_text())
    assert ledger["spent_nano_usd"] <= round(0.10 * vb.NANO_USD)
    assert 1 <= len(provider.calls) < 70  # settled actual cost frees budget for a few more


def test_repeated_runs_cannot_exceed_the_total_cap(tmp_path, provider):
    ledger_path = tmp_path / "ledger.json"
    ledger_path.write_text(json.dumps({"version": 1, "cap_nano_usd": 5 * vb.NANO_USD,
                                       "spent_nano_usd": 5 * vb.NANO_USD - 1000, "requests": []}))
    out = io.StringIO()
    assert vb.main(live_argv(tmp_path, 5.0), out=out) == 0
    assert provider.calls == [] and "STOPPED: budget" in out.getvalue()
    assert json.loads(ledger_path.read_text())["spent_nano_usd"] == 5 * vb.NANO_USD - 1000


def test_missing_usage_keeps_the_worst_case_charge(tmp_path, provider):
    provider.with_usage = False
    assert vb.main(live_argv(tmp_path, 5.0, "claude-haiku-5-5", "--limit", "2"), out=io.StringIO()) == 0
    ledger = json.loads((tmp_path / "ledger.json").read_text())
    assert [r["status"] for r in ledger["requests"]] == ["charged_worst_case"] * 2
    assert ledger["spent_nano_usd"] == sum(r["reserved_nano_usd"] for r in ledger["requests"])


def test_unreadable_or_locked_ledger_is_refused(tmp_path, provider, capsys):
    (tmp_path / "ledger.json").write_text("{not json")
    assert vb.main(live_argv(tmp_path, 1.0), out=io.StringIO()) == 2
    assert "never reset" in capsys.readouterr().err and provider.calls == []
    (tmp_path / "ledger.json").unlink()
    holder = vb.SpendLedger(tmp_path / "ledger.json")
    try:
        assert vb.main(live_argv(tmp_path, 1.0), out=io.StringIO()) == 2
        assert "holds the spend ledger" in capsys.readouterr().err and provider.calls == []
    finally:
        holder.close()


def test_currency_cases_send_no_request_and_reserve_nothing(tmp_path, provider):
    roster, cases = vb.load_eval_set()
    currency = [c for c in cases if "currency" in c["tags"]]
    import asyncio
    parser = vb.ClaudeChargeParser(KEY, "claude-haiku-5-5")
    ledger = vb.SpendLedger(tmp_path / "ledger.json")
    try:
        outcomes, stop = asyncio.run(vb.run_parser(parser, currency, roster, model="claude-haiku-5-5",
                                                   budget=vb.Budget(run_cap=vb.NANO_USD, ledger=ledger)))
    finally:
        ledger.close()
    assert stop is None and provider.calls == [] and all(not o.sent for o in outcomes)
    assert json.loads((tmp_path / "ledger.json").read_text())["requests"] == []
