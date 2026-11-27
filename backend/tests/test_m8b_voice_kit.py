"""M8B kit flags: --voice-stack, --openrouter-key-file, --intent-model, --endpoint-ms, --stt-keyterms.

Offline only: no server is started (the runner is injected), no provider is contacted, keys are
throwaway strings in temporary files.
"""
import os

import pytest

from app.endpointer import endpoint_config
from app import openrouter as orr
from app import voice_bench as vb
from app import voice_kit
from app.voice_contracts import AudioFormat
from test_m8_voice_kit import CL_KEY, DG_KEY, Runner, key_file, live_args, mock_db, snapshot, state  # noqa: F401

OR_KEY = "sk-or-test-not-a-real-key-kit-9d2c"
GATES = ["--enable-live-voice", "--authorize-paid-api", "--verified-audio-format"]


def or_args(tmp_path, database, stack="or-nova3", *extra, gates=GATES, key=True):
    argv = ["serve", "--database", str(database), *gates, "--voice-stack", stack]
    if key:
        argv += ["--openrouter-key-file", key_file(tmp_path, "or.key", OR_KEY)]
    return argv + list(extra)


@pytest.mark.parametrize("stack,extra,models", [
    ("or-nova3", [], "deepgram/nova-3 + google/gemini-3.6-flash"),
    ("or-parakeet", ["--intent-model", "google/gemini-3.5-flash-lite", "--stt-keyterms", "on"],
     "nvidia/parakeet-tdt-0.6b-v3 + google/gemini-3.5-flash-lite"),
    ("or-gemini-audio", ["--endpoint-ms", "500"], "google/gemini-3.6-flash (audio)"),
])
def test_openrouter_stacks_compose_with_only_their_key(mock_db, tmp_path, capsys, monkeypatch, stack, extra, models):
    reads = []
    real = voice_kit.read_private_key_file
    monkeypatch.setattr(voice_kit, "read_private_key_file", lambda p, label: reads.append(label) or real(p, label))
    runner = Runner()
    assert voice_kit.main(or_args(tmp_path, mock_db, stack, *extra), runner=runner, environ={}) == 0
    assert reads == ["OpenRouter key"]
    [(app, kwargs)] = runner.calls
    assert kwargs["host"] == "127.0.0.1"
    out = capsys.readouterr()
    assert OR_KEY not in out.out + out.err and models in out.out and stack in out.out
    endpoint = 500 if "--endpoint-ms" in extra else 700
    assert snapshot(app, mock_db)["voice"] == {"live_configured": True, "stack": stack, "endpoint_ms": endpoint,
                                                 "endpoint": endpoint_config(endpoint)}


def test_openrouter_composition_details(tmp_path):
    args = voice_kit.parse_args(["serve", "--database", "x", *GATES, "--voice-stack", "or-parakeet",
                                 "--openrouter-key-file", "k", "--stt-keyterms", "on"])
    voice = voice_kit.openrouter_voice(args, OR_KEY)
    parser, factory = voice["voice_parser"], voice["voice_stt_factory"]
    assert isinstance(parser, orr.OpenRouterIntentParser) and parser.model == orr.DEFAULT_INTENT_MODEL == orr.GEMINI_FLASH
    assert isinstance(factory, orr.OpenRouterSTTFactory) and factory.model == orr.PARAKEET and factory.wants_keyterms
    assert parser.client is factory.client and parser.client.spend.ledger_path == vb.DEFAULT_LEDGER
    assert parser.client.spend.cap_usd == vb.TOTAL_CAP_USD
    assert voice["verified_live_voice"] is True and voice["voice_stack"] == "or-parakeet"
    for item in (parser, factory, parser.client, parser.client.spend, voice):
        assert OR_KEY not in repr(item)
    gemini = voice_kit.openrouter_voice(voice_kit.parse_args(
        ["serve", "--database", "x", *GATES, "--voice-stack", "or-gemini-audio", "--openrouter-key-file", "k"]), OR_KEY)
    assert isinstance(gemini["voice_parser"], orr.AudioIntentOnlyParser)
    assert isinstance(gemini["voice_stt_factory"], orr.GeminiAudioFactory)


@pytest.mark.parametrize("argv_fn,needle", [
    (lambda t, d: or_args(t, d, gates=["--enable-live-voice", "--authorize-paid-api"]), "--verified-audio-format"),
    (lambda t, d: or_args(t, d, gates=["--enable-live-voice", "--verified-audio-format"]), "--authorize-paid-api"),
    (lambda t, d: or_args(t, d, gates=["--authorize-paid-api", "--verified-audio-format"]), "--enable-live-voice"),
    (lambda t, d: or_args(t, d, key=False), "--openrouter-key-file"),
    (lambda t, d: or_args(t, d, "or-nova3", "--deepgram-key-file", key_file(t, "dg.key", DG_KEY)), "need only"),
    (lambda t, d: or_args(t, d, "or-nova3", "--claude-key-file", key_file(t, "cl.key", CL_KEY)), "need only"),
    (lambda t, d: or_args(t, d, "or-nova3", "--claude-model", "claude-haiku-5-5"), "need only"),
    (lambda t, d: or_args(t, d, "or-nova3", "--dg-speech-final", "on"), "need only"),
    (lambda t, d: or_args(t, d, "or-gemini-audio", "--intent-model", orr.HAIKU), "fixed model"),
    (lambda t, d: or_args(t, d, "or-gemini-audio", "--stt-keyterms", "on"), "fixed model"),
    (lambda t, d: or_args(t, d, "or-nova3", "--intent-model", "anthropic/claude-opus-5.5"), "--intent-model"),
    (lambda t, d: or_args(t, d, "or-nova3", "--endpoint-ms", "399"), "--endpoint-ms"),
    (lambda t, d: or_args(t, d, "or-nova3", "--endpoint-ms", "1501"), "--endpoint-ms"),
    (lambda t, d: live_args(t, d) + ["--openrouter-key-file", key_file(t, "or.key", OR_KEY)], "OpenRouter stacks"),
    (lambda t, d: live_args(t, d) + ["--intent-model", orr.HAIKU], "OpenRouter stacks"),
    (lambda t, d: live_args(t, d) + ["--stt-keyterms", "off"], "OpenRouter stacks"),
    (lambda t, d: ["serve", "--database", str(d), "--voice-stack", "or-nova3"], "--enable-live-voice"),
    (lambda t, d: ["serve", "--database", str(d), "--voice-stack", "direct"], "--enable-live-voice"),
    (lambda t, d: ["serve", "--database", str(d), "--openrouter-key-file", "k"], "--enable-live-voice"),
])
def test_flag_validation_refuses_before_reading_or_writing(mock_db, tmp_path, capsys, monkeypatch, argv_fn, needle):
    argv = argv_fn(tmp_path, mock_db)
    reads = []
    monkeypatch.setattr(voice_kit, "read_private_key_file", lambda *a: reads.append(a))
    before = state(mock_db.parent)
    runner = Runner()
    assert voice_kit.main(argv, runner=runner, environ={}) == 2
    assert runner.calls == [] and reads == []
    assert state(mock_db.parent) == before
    err = capsys.readouterr().err
    assert "BLOCKED" in err and needle in err and str(tmp_path) not in err and OR_KEY not in err


@pytest.mark.parametrize("problem", ["mode", "symlink", "empty", "whitespace"])
def test_openrouter_key_file_refusal(mock_db, tmp_path, capsys, problem):
    path = tmp_path / "or.key"
    if problem == "mode":
        path.write_text(OR_KEY)
        os.chmod(path, 0o644)
    elif problem == "symlink":
        target = tmp_path / "real.key"
        target.write_text(OR_KEY)
        os.chmod(target, 0o600)
        path.symlink_to(target)
    else:
        path.write_text("" if problem == "empty" else "sk-or with space")
        os.chmod(path, 0o600)
    argv = ["serve", "--database", str(mock_db), *GATES, "--voice-stack", "or-nova3", "--openrouter-key-file", str(path)]
    before = state(mock_db.parent)
    runner = Runner()
    assert voice_kit.main(argv, runner=runner, environ={}) == 2
    err = capsys.readouterr().err
    assert "OpenRouter key file refused" in err and OR_KEY not in err and str(tmp_path) not in err
    assert runner.calls == [] and state(mock_db.parent) == before


def test_offline_kit_reports_the_endpoint(mock_db, capsys):
    runner = Runner()
    assert voice_kit.main(["serve", "--database", str(mock_db), "--endpoint-ms", "1000"], runner=runner,
                          environ={}) == 0
    [(app, _)] = runner.calls
    assert snapshot(app, mock_db)["voice"] == {"live_configured": False, "stack": "offline", "endpoint_ms": 1000,
                                                 "endpoint": endpoint_config(1000)}
    assert "silence window 1000 ms" in capsys.readouterr().out


def test_direct_stack_is_the_default_and_speech_final_is_opt_in(mock_db, tmp_path):
    args = voice_kit.parse_args(live_args(tmp_path, mock_db))
    assert args.voice_stack is None and args.endpoint_ms == 700
    seen = []
    real = voice_kit.KeytermDeepgramFactory

    class Capture(real):
        def __init__(self, key, **kw):
            super().__init__(key, **kw)
            seen.append(self)
    voice_kit.KeytermDeepgramFactory = Capture
    try:
        voice_kit.build_app(args, environ={})
        voice_kit.build_app(voice_kit.parse_args(live_args(tmp_path, mock_db) + ["--dg-speech-final", "on",
                                                                                  "--voice-stack", "direct"]),
                            environ={})
    finally:
        voice_kit.KeytermDeepgramFactory = real
    default, speech_final = (f(None, keyterms=("gram",))._listen_url(AudioFormat()) for f in seen)
    assert "endpointing" not in default  # M8 URL unchanged
    assert "endpointing=700" in speech_final
