"""M8 Mac voice kit: mock-only database, explicit live gates, private key files, loopback bind.

Offline only: no server is started (the runner is injected), no provider is contacted and the
"keys" are throwaway test strings in temporary files.
"""
import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.endpointer import endpoint_config
from app import voice_kit
from app.auth import Auth
from app.orders import ManualClock, OrderEngine
from app.provision import provision_mock, provision_testnet
from app.stt import DeepgramSTTAdapter
from app.voice_contracts import AudioFormat

DG_KEY = "dg-test-not-a-real-key-1234"
CL_KEY = "sk-test-not-a-real-key-5678"
START = datetime(2026, 11, 27, 8, tzinfo=timezone.utc)


def state(directory):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(directory).iterdir())
            if p.is_file()}


@pytest.fixture
def mock_db(tmp_path):
    database = tmp_path / "kit.db"
    with OrderEngine(database) as engine:
        provision_mock(engine)
    return database


def key_file(tmp_path, name, value, mode=0o600):
    path = tmp_path / name
    path.write_text(value + "\n")
    os.chmod(path, mode)
    return str(path)


def live_args(tmp_path, database, **overrides):
    values = {"--deepgram-key-file": key_file(tmp_path, "dg.key", DG_KEY),
              "--claude-key-file": key_file(tmp_path, "cl.key", CL_KEY),
              "--claude-model": "claude-opus-5-5"}
    values.update(overrides)
    argv = ["serve", "--database", str(database), "--enable-live-voice", "--authorize-paid-api",
            "--verified-audio-format"]
    for flag, value in values.items():
        if value is not None:
            argv += [flag, value]
    return argv


class Runner:
    def __init__(self):
        self.calls = []

    def __call__(self, app, **kwargs):
        self.calls.append((app, kwargs))


def snapshot(app, database):
    with OrderEngine(database) as engine:
        code = Auth(engine).issue_pairing_code()
    with TestClient(app) as client:
        token = client.post("/pair", json={"pairing_code": code}).json()["session_token"]
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "authenticate", "token": token})
            return ws.receive_json()


def test_offline_kit_serves_mock_payments_with_simulated_voice_on_loopback(mock_db, capsys):
    runner = Runner()
    assert voice_kit.main(["serve", "--database", str(mock_db), "--port", "8123"], runner=runner, environ={}) == 0
    [(app, kwargs)] = runner.calls
    assert kwargs == {"host": "127.0.0.1", "port": 8123, "workers": 1, "access_log": False}
    state_ = snapshot(app, mock_db)
    assert state_["simulation"] is True and state_["mode"] == "mock"
    assert state_["voice"] == {"live_configured": False, "stack": "offline", "endpoint_ms": 700,
                               "endpoint": endpoint_config(700)}
    assert "voice_proposal" in state_["capabilities"]
    names = {c["username"] for c in state_["customers"]}
    assert {"alex", "bob", "maria_coffee_roasters", "maria_santos", "johaan_jis"} <= names
    assert "offline simulation only" in capsys.readouterr().out


def test_live_kit_composition_without_any_network(mock_db, tmp_path, capsys):
    runner = Runner()
    argv = live_args(tmp_path, mock_db, **{"--parser-effort": "medium"})
    assert voice_kit.main(argv, runner=runner, environ={"TILL_MODE": "mock"}) == 0
    [(app, kwargs)] = runner.calls
    assert kwargs["host"] == "127.0.0.1"
    out = capsys.readouterr()
    assert DG_KEY not in out.out + out.err and CL_KEY not in out.out + out.err
    assert "claude-opus-5-5" in out.out
    assert snapshot(app, mock_db)["voice"] == {"live_configured": True, "stack": "direct", "endpoint_ms": 700,
                                                 "endpoint": endpoint_config(700)}


def test_live_factory_and_parser_settings(mock_db, tmp_path):
    args = voice_kit.parse_args(live_args(tmp_path, mock_db, **{"--claude-model": "claude-haiku-5-5"}))
    seen = {}
    real = voice_kit.KeytermDeepgramFactory

    class Capture(real):
        def __init__(self, key, **kw):
            super().__init__(key, **kw)
            seen["factory"] = self
    original = voice_kit.KeytermDeepgramFactory
    voice_kit.KeytermDeepgramFactory = Capture
    try:
        app, live = voice_kit.build_app(args, environ={})
    finally:
        voice_kit.KeytermDeepgramFactory = original
    assert live is True
    factory = seen["factory"]
    assert factory.wants_keyterms is True and DG_KEY not in repr(factory)
    adapter = factory(None, keyterms=("gram", "grams", "johaan", "jis"))
    assert isinstance(adapter, DeepgramSTTAdapter)
    url = adapter._listen_url(AudioFormat())
    for part in ("model=nova-3", "language=en&", "interim_results=true", "mip_opt_out=true", "numerals=true",
                 "keyterm=johaan", "keyterm=gram&"):
        assert part in url
    assert DG_KEY not in url


def test_parser_receives_model_and_effort(mock_db, tmp_path, monkeypatch):
    captured = {}
    import app.charge_parser as cp
    real = cp.ClaudeChargeParser

    def spy(key, model, **kw):
        captured.update(model=model, **kw)
        assert key == CL_KEY
        return real(key, model, **kw)
    monkeypatch.setattr(cp, "ClaudeChargeParser", spy)
    voice_kit.build_app(voice_kit.parse_args(live_args(tmp_path, mock_db)), environ={})
    assert captured == {"model": "claude-opus-5-5", "effort": "low"}


@pytest.mark.parametrize("model", ["claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-2", "gpt-x", ""])
def test_only_the_two_benchmarked_models_are_allowed(mock_db, tmp_path, capsys, model):
    runner = Runner()
    assert voice_kit.main(live_args(tmp_path, mock_db, **{"--claude-model": model}),
                          runner=runner, environ={}) == 2
    assert runner.calls == [] and "BLOCKED" in capsys.readouterr().err


@pytest.mark.parametrize("missing", ["--enable-live-voice", "--authorize-paid-api", "--verified-audio-format",
                                     "--claude-model", "--deepgram-key-file", "--claude-key-file"])
def test_every_live_flag_is_required_and_nothing_is_read(mock_db, tmp_path, capsys, monkeypatch, missing):
    argv = live_args(tmp_path, mock_db)
    if missing.endswith("-file") or missing == "--claude-model":
        index = argv.index(missing)
        del argv[index:index + 2]
    else:
        argv.remove(missing)
    reads = []
    monkeypatch.setattr(voice_kit, "read_private_key_file", lambda *a: reads.append(a))
    before = state(mock_db.parent)
    runner = Runner()
    assert voice_kit.main(argv, runner=runner, environ={}) == 2
    assert runner.calls == [] and reads == []
    assert state(mock_db.parent) == before  # no roster write either
    err = capsys.readouterr().err
    assert "BLOCKED" in err and str(tmp_path) not in err


def test_testnet_database_is_refused_before_keys_or_writes(tmp_path, capsys, monkeypatch):
    from test_m4_application import config_for, empty_capture
    config = config_for(tmp_path)
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        provision_testnet(engine, config, empty_capture(config, ManualClock(START)))
    reads = []
    monkeypatch.setattr(voice_kit, "read_private_key_file", lambda *a: reads.append(a))
    before = state(tmp_path)
    for argv in (["serve", "--database", config.database_path], live_args(tmp_path, config.database_path)):
        assert voice_kit.main(argv, runner=Runner(), environ={}) == 2
        assert "mock-only" in capsys.readouterr().err
    assert reads == []
    after = state(tmp_path)
    assert {k: v for k, v in after.items() if not k.endswith(".key")} == \
        {k: v for k, v in before.items() if not k.endswith(".key")}


@pytest.mark.parametrize("problem", ["missing", "unprovisioned", "foreign"])
def test_missing_or_non_mock_databases_are_refused(tmp_path, capsys, problem):
    path = tmp_path / "x.db"
    if problem == "unprovisioned":
        OrderEngine(path).close()
    elif problem == "foreign":
        import sqlite3
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE t (x)")
        conn.commit()
        conn.close()
    before = state(tmp_path)
    assert voice_kit.main(["serve", "--database", str(path)], runner=Runner(), environ={}) == 2
    assert "Refusing fixtures" in capsys.readouterr().err
    assert state(tmp_path) == before
    assert problem != "missing" or not path.exists()


@pytest.mark.parametrize("mode", ["testnet-demo", "live", "MOCK"])
def test_non_mock_till_mode_is_refused(mock_db, capsys, mode):
    before = state(mock_db.parent)
    assert voice_kit.main(["serve", "--database", str(mock_db)], runner=Runner(), environ={"TILL_MODE": mode}) == 2
    assert "mock payments only" in capsys.readouterr().err
    assert state(mock_db.parent) == before


@pytest.mark.parametrize("problem", ["mode644", "mode400", "mode660", "symlink", "directory", "empty",
                                     "whitespace", "missing", "other_owner", "too_big"])
def test_key_file_requirements(tmp_path, monkeypatch, problem):
    path = tmp_path / "secret.key"
    if problem == "symlink":
        target = Path(key_file(tmp_path, "target.key", CL_KEY))
        path.symlink_to(target)
    elif problem == "directory":
        path.mkdir()
        os.chmod(path, 0o700)
    elif problem == "missing":
        pass
    else:
        value = {"empty": "", "whitespace": "sk test", "too_big": "k" * 5000}.get(problem, CL_KEY)
        mode = {"mode644": 0o644, "mode400": 0o400, "mode660": 0o660}.get(problem, 0o600)
        key_file(tmp_path, "secret.key", value, mode)
    if problem == "other_owner":
        monkeypatch.setattr(os, "getuid", lambda: os.stat(path).st_uid + 1)
    with pytest.raises(voice_kit.KitRefused) as ctx:
        voice_kit.read_private_key_file(str(path), "Anthropic key")
    text = str(ctx.value)
    assert CL_KEY not in text and str(tmp_path) not in text and "secret.key" not in text
    assert ctx.value.__cause__ is None or isinstance(ctx.value.__cause__, voice_kit.KitRefused)


def test_valid_key_file_is_read_once_and_stripped(tmp_path):
    path = key_file(tmp_path, "ok.key", CL_KEY)
    assert voice_kit.read_private_key_file(path, "Anthropic key") == CL_KEY


def test_bad_key_file_blocks_startup_without_echo(mock_db, tmp_path, capsys):
    bad = key_file(tmp_path, "loose.key", CL_KEY, 0o644)
    runner = Runner()
    assert voice_kit.main(live_args(tmp_path, mock_db, **{"--claude-key-file": bad}), runner=runner,
                          environ={}) == 2
    out = capsys.readouterr()
    assert runner.calls == [] and "Anthropic key file refused" in out.err
    assert CL_KEY not in out.err + out.out and "loose.key" not in out.err


def test_live_runtime_entrypoint_is_unchanged_and_kit_is_separate():
    import app.live as live
    source = Path(live.__file__).read_text()
    assert "voice_kit" not in source and "keyterm" not in source
