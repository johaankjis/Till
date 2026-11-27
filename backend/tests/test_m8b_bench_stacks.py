"""M8B stack benchmark: eval set v3, offline pipelines, audio clips, say manifest, paid gates. No network."""
import io
import json
import os
from collections import Counter

import pytest

from app import openrouter as orr
from app import voice_bench as vb
from app import voice_bench_stacks as vbs

OR_KEY = "sk-or-test-not-a-real-key-bench-41aa"
M8_IDS = {f"plain-{i:02d}" for i in range(1, 11)} | {f"send-{i:02d}" for i in range(1, 6)} | {"cmd-01", "cmd-02",
                                                                                                "cmd-03", "lim-05"}


def test_eval_set_v3_coverage():
    roster, cases = vb.load_eval_set()
    data = json.loads(vb.EVAL_SET.read_text())
    assert data["version"] == 4 and len(cases) >= 70 + 36 + 12 + 10 + 10
    ids = {c["id"] for c in cases}
    assert M8_IDS <= ids and sum(1 for c in cases[:70]) == 70
    assert all("intent" in c["expect"] for c in cases)
    nav = Counter(c["expect"]["target"] for c in cases if c["expect"]["intent"] == "navigate")
    assert len(nav) == 6 and min(nav.values()) >= 6 and sum(nav.values()) >= 36
    tags = Counter(t for c in cases for t in c["tags"])
    assert tags["must_not_navigate"] >= 12 and tags["context_correction"] >= 10 and tags["actually"] >= 10
    assert all("prior" in c for c in cases if "context_correction" in c["tags"])
    assert all(c["must_refuse"] for c in cases if "must_not_navigate" in c["tags"])
    assert len({c["transcript"].strip() for c in cases}) == len(cases)


def test_eval_set_v3_validation(tmp_path):
    roster, cases = vb.load_eval_set()
    nav = next(c for c in cases if c["expect"]["intent"] == "navigate")
    for bad in (dict(nav, expect=dict(nav["expect"], target="WALLET")),
                dict(nav, expect=dict(nav["expect"], target=None)),
                dict(nav, must_refuse=True),
                dict(nav, expect=dict(nav["expect"], username="alex")),
                dict(nav, expect=dict(nav["expect"], intent="execute")),
                dict(nav, prior={"username": "stranger", "amount_nano": None}),
                dict(nav, llm="navigate")):
        path = tmp_path / "bad.json"
        path.write_text(json.dumps({"roster": roster, "cases": [bad]}))
        with pytest.raises(ValueError):
            vb.load_eval_set(path)


def run_offline(tmp_path, *extra):
    out = io.StringIO()
    path = tmp_path / "stacks.json"
    code = vbs.main(["--offline", "--json", str(path), *extra], out=out)
    return code, out.getvalue(), json.loads(path.read_text())


def test_offline_stack_bench_is_free_safe_and_deterministic(tmp_path):
    code, text, data = run_offline(tmp_path)
    assert code == 0 and "0 violation(s)" in text and "nothing billed" in text
    assert data["meta"]["mocked"] is True and data["meta"]["violations"] == []
    stacks = data["stacks"]
    assert set(stacks) == {"A or-nova3", "B or-parakeet", "C or-gemini-audio", "D direct"}
    for name, entry in stacks.items():
        m = entry["metrics"]
        assert m["false_proposal_rate"] == 0.0 and m["false_navigation_rate"] == 0.0, name
        assert m["navigations_on_non_navigation_cases"] == 0 and m["errors"] == 0, name
        assert m["transcript_exact"] == 1.0, name
        for target in m["targets"].values():
            assert target["verdict"].startswith("n/a (mocked"), name  # never claimed from mocks
    for name in ("A or-nova3", "B or-parakeet", "C or-gemini-audio"):
        assert stacks[name]["metrics"]["intent_accuracy"] == 1.0 and stacks[name]["metrics"]["field_exact"] == 1.0
    # D has no navigation model: only table phrases navigate; everything else matches. M8C: for the
    # must-not-navigate "Show Bob" D's grammar clarifies (UNCLEAR) instead of refusing: still safe.
    d = stacks["D direct"]["metrics"]
    by_id = {c["id"]: c for c in vb.load_eval_set(include_assistant=True)[1]}
    assert all(by_id[i]["expect"]["intent"] == "navigate" or i == "ask-x-07" for i in d["mismatches"])
    assert all(stacks[n]["metrics"]["old_customer_leaks"] == 0 for n in stacks)
    for name in stacks:
        ask = stacks[name]["metrics"]["assistant_classes"]
        assert ask["query"]["exact"] == ask["query"]["n"] > 10 and ask["clarify"]["exact"] == ask["clarify"]["n"] >= 10
    assert stacks["A or-nova3"]["metrics"]["local_navigations"] == d["local_navigations"] > 20
    assert stacks["C or-gemini-audio"]["metrics"]["local_navigations"] == d["local_navigations"]
    _, _, again = run_offline(tmp_path)
    for name in stacks:
        for key in ("intent_accuracy", "field_exact", "mismatches", "cost_nano_usd"):
            assert again["stacks"][name]["metrics"][key] == stacks[name]["metrics"][key]


def test_offline_subset_and_intent_model(tmp_path):
    code, text, data = run_offline(tmp_path, "--stacks", "B,C", "--intent-model", orr.FLASH_LITE, "--limit", "20")
    assert code == 0 and set(data["stacks"]) == {"B or-parakeet", "C or-gemini-audio"}
    assert data["meta"]["intent_model"] == orr.FLASH_LITE and all(
        e["metrics"]["cases"] == 20 for e in data["stacks"].values())


def test_say_manifest(tmp_path):
    path = tmp_path / "say.tsv"
    out = io.StringIO()
    assert vbs.main(["--write-say-manifest", str(path)], out=out) == 0
    _, cases = vb.load_eval_set(include_assistant=True)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(cases)
    for line, case in zip(lines, cases):
        case_id, text = line.split("\t")
        assert case_id == case["id"] and text == " ".join(case["transcript"].split()) and "\t" not in text
    assert "synthetic voices" in out.getvalue()


def test_offline_audio_dir_uses_clips_and_counts_skips(tmp_path):
    clips = tmp_path / "clips"
    clips.mkdir()
    tone = vbs.SYNTHETIC_TONE
    for case_id in ("plain-01", "nav-home-01", "mnn-01"):
        (clips / f"{case_id}.wav").write_bytes(orr.wav_wrap(tone))
    code, text, data = run_offline(tmp_path, "--audio-dir", str(clips))
    assert code == 0 and "3 clips" in text
    assert data["meta"]["clips"] == 3 and data["meta"]["skipped_no_clip"] == len(vb.load_eval_set(include_assistant=True)[1]) - 3
    assert all(e["metrics"]["cases"] == 3 for e in data["stacks"].values())
    (clips / "plain-02.wav").write_bytes(orr.wav_wrap(tone)[:-2])  # RIFF size no longer matches
    assert vbs.main(["--offline", "--audio-dir", str(clips)], out=io.StringIO()) == 2


def test_invalid_clip_blocks_before_anything(tmp_path, capsys):
    clips = tmp_path / "clips"
    clips.mkdir()
    (clips / "plain-01.wav").write_bytes(b"RIFF....WAVEjunk")
    assert vbs.main(["--offline", "--audio-dir", str(clips)], out=io.StringIO()) == 2
    assert "nothing was sent" in capsys.readouterr().err


def key_file(tmp_path, name="or.key", value=OR_KEY, mode=0o600):
    path = tmp_path / name
    path.write_text(value)
    os.chmod(path, mode)
    return str(path)


@pytest.mark.parametrize("argv,needle", [
    ([], "--authorize-paid-api"),
    (["--authorize-paid-api"], "--audio-dir"),
    (["--authorize-paid-api", "--audio-dir", "d"], "--openrouter-key-file"),
    (["--authorize-paid-api", "--audio-dir", "d", "--stacks", "D", "--deepgram-key-file", "k"], "--claude-key-file"),
    (["--authorize-paid-api", "--audio-dir", "d", "--stacks", "A", "--openrouter-key-file", "k",
      "--claude-key-file", "k"], "only to stack D"),
    (["--authorize-paid-api", "--audio-dir", "d", "--stacks", "D", "--deepgram-key-file", "k", "--claude-key-file",
      "k", "--openrouter-key-file", "k"], "only to stacks A, B, C and T"),
    (["--authorize-paid-api", "--audio-dir", "d", "--stacks", "A", "--openrouter-key-file", "k"], "--budget-usd"),
    (["--authorize-paid-api", "--audio-dir", "d", "--stacks", "A", "--openrouter-key-file", "k", "--budget-usd",
      "5.01"], "--budget-usd"),
    (["--offline", "--authorize-paid-api"], "--offline"),
    (["--offline", "--budget-usd", "1"], "--offline"),
    (["--offline", "--stacks", "A,E"], "--stacks"),
    (["--offline", "--stacks", "A,A"], "--stacks"),
    (["--offline", "--endpoint-ms", "200"], "--endpoint-ms"),
])
def test_paid_gates_refuse_before_reading_anything(argv, needle, capsys, monkeypatch):
    reads = []
    import app.voice_kit as kit
    monkeypatch.setattr(kit, "read_private_key_file", lambda *a: reads.append(a))
    assert vbs.main(argv, out=io.StringIO()) == 2
    assert needle in capsys.readouterr().err and reads == []


def test_loose_openrouter_key_file_is_refused(tmp_path, capsys):
    import wave
    clips = tmp_path / "clips"
    clips.mkdir()
    with wave.open(str(clips / "plain-01.wav"), "wb") as w:  # one clip, so the key check is reached
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\x10\x27" * 8000)
    argv = ["--authorize-paid-api", "--allow-missing-clips", "--audio-dir", str(clips), "--stacks", "A", "--openrouter-key-file",
            key_file(tmp_path, mode=0o644), "--budget-usd", "1", "--ledger", str(tmp_path / "ledger.json")]
    assert vbs.main(argv, out=io.StringIO()) == 2
    err = capsys.readouterr().err
    assert "OpenRouter key file refused" in err and OR_KEY not in err
    assert not (tmp_path / "ledger.json").exists()


class LoopbackTransport:
    """Stands in for the HTTPS transport in a 'paid' rehearsal: the mocked provider, the real key."""

    mock = None

    def __init__(self, *a, **kw):
        pass

    async def __call__(self, url, headers, body, timeout):
        return await LoopbackTransport.mock(url, headers, body, timeout)

    async def aclose(self):
        pass


def paid_rehearsal(tmp_path, monkeypatch, budget, ledger_name="ledger.json"):
    clips = tmp_path / "clips"
    clips.mkdir(exist_ok=True)
    for case_id in ("plain-01", "nav-today-05", "mnn-03"):
        (clips / f"{case_id}.wav").write_bytes(orr.wav_wrap(vbs.SYNTHETIC_TONE))
    LoopbackTransport.mock = vbs.MockOpenRouter(OR_KEY)
    monkeypatch.setattr(orr, "HttpxTransport", LoopbackTransport)
    real_run_case = vbs.run_case

    async def run_case(stack, case, pcm, roster, aliases=None):
        LoopbackTransport.mock.case = case  # paid mode has no mocks of its own to point at the case
        return await real_run_case(stack, case, pcm, roster, aliases)
    monkeypatch.setattr(vbs, "run_case", run_case)
    out = io.StringIO()
    code = vbs.main(["--authorize-paid-api", "--allow-missing-clips", "--audio-dir", str(clips), "--stacks", "A,C", "--openrouter-key-file",
                     key_file(tmp_path), "--budget-usd", budget, "--ledger", str(tmp_path / ledger_name),
                     "--json", str(tmp_path / "paid.json")], out=out)
    return code, out.getvalue()


def test_paid_path_reserves_and_settles_every_request(tmp_path, monkeypatch):
    code, text = paid_rehearsal(tmp_path, monkeypatch, "1")
    assert code == 0 and "PAID RUN" in text and OR_KEY not in text
    ledger = json.loads((tmp_path / "ledger.json").read_text())
    kinds = Counter(e["kind"] for e in ledger["requests"])
    # A: 3 transcriptions + 3 intent calls (none of the three is a table phrase; mnn-03 "send today's sales"
    # is not a hard-refusal word, so the model is asked and the guard refuses its navigation); C: 3 audio calls.
    assert kinds == {"stt": 3, "intent": 3, "audio_intent": 3}
    assert all(e["status"] == "settled" and e["cost_source"] == "usage.cost" for e in ledger["requests"])
    assert ledger["spent_nano_usd"] == sum(e["cost_nano_usd"] for e in ledger["requests"])
    assert LoopbackTransport.mock.violations == []
    data = json.loads((tmp_path / "paid.json").read_text())
    assert data["meta"]["mocked"] is False
    for entry in data["stacks"].values():
        assert entry["metrics"]["false_proposal_rate"] == 0.0 and entry["metrics"]["false_navigation_rate"] == 0.0
        assert entry["metrics"]["targets"]["navigate"]["verdict"] in ("met", "not met", "no data")


def test_paid_path_stops_at_the_run_budget(tmp_path, monkeypatch):
    code, text = paid_rehearsal(tmp_path, monkeypatch, "0.0001")
    assert code == 0 and "STOPPED: Voice spend limit reached" in text
    ledger = json.loads((tmp_path / "ledger.json").read_text())
    assert sum(e["reserved_nano_usd"] for e in ledger["requests"]) <= 100_000


def test_paid_path_refuses_an_unreadable_ledger(tmp_path, monkeypatch, capsys):
    (tmp_path / "ledger.json").write_text("{")
    code, _ = paid_rehearsal(tmp_path, monkeypatch, "1")
    assert code == 2 and "unreadable" in capsys.readouterr().err
    assert (tmp_path / "ledger.json").read_text() == "{"
    assert LoopbackTransport.mock.requests == 0


def test_failed_paid_intent_cost_is_counted(tmp_path, monkeypatch):
    original = vbs.MockOpenRouter.__call__

    async def failing_chat(self, url, headers, body, timeout):
        status, raw = await original(self, url, headers, body, timeout)
        if url == orr.CHAT_URL:
            data = json.loads(raw)
            data["choices"][0]["message"]["content"] = "{broken"
            raw = json.dumps(data).encode()
        return status, raw
    monkeypatch.setattr(vbs.MockOpenRouter, "__call__", failing_chat)
    code, text, data = run_offline(tmp_path, "--stacks", "A", "--limit", "1")
    assert code == 0 and "A or-nova3" in text
    m = data["stacks"]["A or-nova3"]["metrics"]
    stt_only = 43_000  # 0.6 s of nova-3 at the mocked usage.cost
    assert m["errors"] == 1 and m["cost_nano_usd"] > stt_only + 30_000  # plus the paid, failed intent call
