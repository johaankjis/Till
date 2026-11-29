"""M8C aliases (docs/67 §4, docs/68 §5): rules, the 0600 file outside the ledger, the mock-only CLI."""
import io
import json
import os
import stat
from datetime import datetime, timezone

import pytest

from app.orders import ManualClock, OrderEngine
from app.provision import provision_mock
from app.stt import roster_keyterms
from app.voice_aliases import AliasError, AliasStore, alias_pseudo_usernames, main, validate_alias
from m8c_assistant_support import digest

ROSTER = [{"customer_id": 1001, "username": "alex"}, {"customer_id": 1003, "username": "bob"},
          {"customer_id": 1005, "username": "johaan_jis"}, {"customer_id": 1006, "username": "maria_santos"}]


@pytest.mark.parametrize("alias", ["lexi", "Big Al", "  al   great "])
def test_valid_aliases_are_normalized(alias):
    assert validate_alias(alias, 1001, ROSTER, {}) == " ".join(alias.lower().split())


@pytest.mark.parametrize("alias, why", [
    ("", "1-32"), ("x" * 33, "1-32"), ("lex1", "1-32"), ("lexi!", "1-32"), ("léxi", "1-32"), (5, "text"),
    ("bob", "another customer"), ("johaan", "another customer"), ("johaan jis", "another customer"),
    ("maria", "another customer"),
    ("home", "navigation"), ("pending", "navigation"), ("big sales", "navigation"), ("status", "navigation"),
    ("charge", "action"), ("pay me", "action"), ("refund", "action"), ("five", "number"), ("half pint", "number"),
    ("gram", "navigation"),
])
def test_alias_rules(alias, why):
    with pytest.raises(AliasError):
        validate_alias(alias, 1001, ROSTER, {})


def test_alias_uniqueness_and_limits():
    existing = {1003: ["bobby"], 1001: ["a", "b", "c", "d", "e"]}
    with pytest.raises(AliasError):
        validate_alias("bobby", 1001, ROSTER, existing)  # used by another customer
    with pytest.raises(AliasError):
        validate_alias("f", 1001, ROSTER, existing)  # at most 5
    with pytest.raises(AliasError):
        validate_alias("bobby", 1003, ROSTER, existing)  # duplicate
    with pytest.raises(AliasError):
        validate_alias("zed", 4242, ROSTER, {})  # not this seller's customer


def test_store_file_is_private_and_seller_scoped(tmp_path):
    path = tmp_path / "state" / "aliases.json"
    store = AliasStore(path)
    assert store.for_seller(1) == {}  # no file yet: no aliases
    assert store.add(1, 1001, "Lexi", ROSTER) == "lexi"
    store.add(1, 1001, "big al", ROSTER)
    store.add(2, 1001, "other seller name", ROSTER)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text())["sellers"]["1"] == {"1001": ["lexi", "big al"]}
    assert AliasStore(path).for_seller(1, ROSTER) == {1001: ["lexi", "big al"]}
    assert AliasStore(path).for_seller(2, ROSTER) == {1001: ["other seller name"]}
    assert store.remove(1, 1001, "LEXI") and not store.remove(1, 1001, "lexi")
    assert AliasStore(path).for_seller(1, ROSTER) == {1001: ["big al"]}


def test_store_drops_stale_and_conflicting_entries(tmp_path):
    path = tmp_path / "aliases.json"
    path.write_text(json.dumps({"version": 1, "sellers": {"1": {"1001": ["lexi", "sam"], "4242": ["ghost"],
                                                               "x": ["bad"], "1003": ["Not Valid!"]}}}))
    roster = ROSTER + [{"customer_id": 1007, "username": "sam_lee"}]  # "sam" is now someone's first name
    assert AliasStore(path).for_seller(1, roster) == {1001: ["lexi"]}


def test_store_refuses_symlinks_and_bad_files_safely(tmp_path):
    target = tmp_path / "real.json"
    target.write_text(json.dumps({"version": 1, "sellers": {"1": {"1001": ["lexi"]}}}))
    link = tmp_path / "aliases.json"
    os.symlink(target, link)
    assert AliasStore(link).for_seller(1) == {}  # refused, never followed
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert AliasStore(bad).for_seller(1) == {}
    with pytest.raises(AliasError):
        AliasStore(bad).add(1, 1001, "lexi", ROSTER)


def test_aliases_feed_keyterms_and_the_navigation_guard():
    pseudo = alias_pseudo_usernames({1001: ["big al", "lexi"]})
    assert pseudo == ["big_al", "lexi"]
    terms = roster_keyterms(["alex", "bob"] + pseudo)
    assert {"lexi", "big", "al"} - {"al"} <= set(terms)


@pytest.fixture
def mock_db(tmp_path):
    database = tmp_path / "mock.db"
    with OrderEngine(database, clock=ManualClock(datetime(2026, 11, 27, 8, tzinfo=timezone.utc))) as engine:
        provision_mock(engine)
        engine.upsert_customer(1, 1003, 1003, "bob")
    return database


def test_cli_add_list_remove_never_writes_the_ledger(mock_db, tmp_path, monkeypatch):
    monkeypatch.delenv("TILL_MODE", raising=False)
    aliases = tmp_path / "aliases.json"
    with OrderEngine(mock_db) as engine:
        before = digest(engine)
    out = io.StringIO()
    common = ["--database", str(mock_db), "--aliases-file", str(aliases)]
    assert main(["add", *common, "--customer", "alex", "--alias", "Lexi"], out=out) == 0
    assert main(["list", *common], out=out) == 0
    assert "alex: lexi" in out.getvalue() and "bob: -" in out.getvalue()
    assert main(["add", *common, "--customer", "alex", "--alias", "bob"], out=out) == 2
    assert main(["add", *common, "--customer", "nobody", "--alias", "zed"], out=out) == 2
    assert main(["remove", *common, "--customer", "alex", "--alias", "lexi"], out=out) == 0
    assert main(["remove", *common, "--customer", "alex", "--alias", "lexi"], out=out) == 2
    with OrderEngine(mock_db) as engine:
        assert digest(engine) == before
    assert stat.S_IMODE(aliases.stat().st_mode) == 0o600


def test_cli_refuses_non_mock(tmp_path, monkeypatch, mock_db):
    aliases = tmp_path / "aliases.json"
    monkeypatch.setenv("TILL_MODE", "testnet-demo")
    assert main(["list", "--database", str(mock_db), "--aliases-file", str(aliases)]) == 2
    monkeypatch.delenv("TILL_MODE")
    assert main(["list", "--database", str(tmp_path / "missing.db"), "--aliases-file", str(aliases)]) == 2
    assert not (tmp_path / "missing.db").exists() and not aliases.exists()


# ----------------------------------------------------------------- kit flags (docs/68 §3)

class _Runner:
    def __init__(self):
        self.calls = []

    def __call__(self, app, **kwargs):
        self.calls.append((app, kwargs))


def test_kit_capture_and_alias_flags(mock_db, tmp_path, capsys, monkeypatch):
    from fastapi.testclient import TestClient
    from app import voice_kit
    from app.auth import Auth
    monkeypatch.delenv("TILL_MODE", raising=False)
    args = voice_kit.parse_args(["serve", "--database", "x.db"])
    assert args.capture_debug is None and args.capture_wav is False and args.aliases_file is None
    assert voice_kit.main(["serve", "--database", str(mock_db), "--capture-wav"], runner=_Runner(), environ={}) == 2
    assert "--capture-wav needs --capture-debug" in capsys.readouterr().err
    aliases = tmp_path / "kit-aliases.json"
    AliasStore(aliases).add(1, 1001, "lexi", ROSTER)
    debug = tmp_path / "debug"
    runner = _Runner()
    assert voice_kit.main(["serve", "--database", str(mock_db), "--capture-debug", str(debug), "--capture-wav",
                           "--aliases-file", str(aliases)], runner=runner, environ={}) == 0
    assert "capture stats and WAV written locally (mode 0600)" in capsys.readouterr().out
    [(app, _)] = runner.calls
    with OrderEngine(mock_db) as engine:
        code = Auth(engine).issue_pairing_code()
    with TestClient(app) as client:
        token = client.post("/pair", json={"pairing_code": code}).json()["session_token"]
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "authenticate", "token": token})
            assert "assistant" in ws.receive_json()["capabilities"]
            ws.send_json({"type": "listen_start", "simulation": True, "simulation_text": "has lexi paid",
                          "assistant": True, "audio_format": {"encoding": "s16le", "sample_rate": 16000,
                                                              "channels": 1, "sample_width_bits": 16}})
            ws.send_bytes(b"\0" * 6400)
            ws.send_json({"type": "listen_stop"})
            frames = []
            while not frames or frames[-1]["type"] != "voice_metrics":
                frames.append(ws.receive_json())
    answer = next(f for f in frames if f["type"] == "assistant_answer")
    assert answer["query"] == "CUSTOMER_STATUS" and answer["title"] == "alex"  # the alias resolved
    written = sorted(p.suffix for p in debug.iterdir())
    assert written == [".json", ".wav"] and all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in debug.iterdir())
