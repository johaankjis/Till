"""docs/65: the M8B paid-benchmark investigation -- Haiku 5.5 reasoning, sanitized per-request
diagnostics, per-case progress, and missing-clip refusal. Offline only: fake transports, no key."""
import io
import json
import wave

import pytest

from app import openrouter as orr
from app import voice_bench_stacks as vbs
from app.voice_contracts import VoiceError
from app.voice_intent import MSG_INVALID, DiagnosedError, check_intent_shape
from tests.test_m8b_openrouter import KEY, ROSTER, Fake, chat, client, intent, run


def test_haiku_reasoning_is_turned_off_and_reserved_without_reasoning_margin():
    payload = orr.OpenRouterIntentParser(client(Fake()), orr.HAIKU).request_body("charge alex two grams", ROSTER)
    assert payload["reasoning"] == {"effort": "none"}
    # Gemini models keep their lowest mandatory level and the reasoning margin in the worst case.
    assert orr.REASONING[orr.GEMINI_AUDIO] == orr.REASONING[orr.FLASH_LITE] == {"effort": "minimal"}
    assert orr.chat_worst_nano(orr.HAIKU, 1000, 256) < orr.chat_worst_nano(orr.HAIKU, 1000, 256 + 1024)
    flash = orr.chat_worst_nano(orr.FLASH_LITE, 1000, 512)
    assert flash == int(300 * (1000 + orr.INPUT_OVERHEAD_TOKENS) + 2500 * (512 + orr.REASONING_MARGIN_TOKENS))


def test_finish_length_is_diagnosed_but_the_seller_message_stays_fixed(tmp_path):
    body = chat("", finish="length")
    body["usage"]["completion_tokens_details"] = {"reasoning_tokens": 256}
    body["provider"] = "Anthropic"
    c = client(Fake(body=body), tmp_path)
    parser = orr.OpenRouterIntentParser(c, orr.HAIKU)
    with pytest.raises(VoiceError) as exc:
        run(parser.parse_intent("charge alex two grams", ROSTER))
    assert str(exc.value) == orr.MSG_BUDGET  # what the glasses could ever show
    [d] = c.diagnostics
    assert d["kind"] == "intent" and d["status"] == 200 and d["finish_reason"] == "length"
    assert d["reasoning_tokens"] == 256 and d["content_chars"] == 0 and d["provider"] == "Anthropic"
    assert d["reason"] == "finish_length" and d["charged_nano"] > 0


def test_http_error_body_is_summarised_sanitized_and_never_leaks_the_key(tmp_path):
    secret_echo = f"Invalid schema for response_format; Authorization: Bearer {KEY} token=" + "A" * 40
    body = {"error": {"code": 400, "message": secret_echo,
                      "metadata": {"provider_name": "Anthropic", "raw": "output_config.format: <bad> \x00 enum"}}}
    c = client(Fake(status=400, body=body), tmp_path)
    with pytest.raises(VoiceError) as exc:
        run(orr.OpenRouterIntentParser(c, orr.HAIKU).parse_intent("charge alex two grams", ROSTER))
    assert str(exc.value) == orr.MSG_REJECTED
    [d] = c.diagnostics
    assert d["status"] == 400 and d["or_code"] == "400" and d["provider"] == "Anthropic"
    assert d["reason"] == "http_400"
    dumped = json.dumps(c.diagnostics)
    assert KEY not in dumped and "A" * 30 not in dumped and "Bearer sk" not in dumped
    assert "<redacted>" in d["or_message"] and "Invalid schema for response_format" in d["or_message"]
    assert d["provider_message"] == "output_config.format: bad enum"  # markup and control characters dropped
    assert len(d["or_message"]) <= 160


@pytest.mark.parametrize("output, reason", [
    ([], "output_not_object"),
    ({**intent(), "extra": 1}, "keys missing= extra=1"),
    ({k: v for k, v in intent().items() if k != "asset"}, "keys missing=asset extra=0"),
    (intent(intent="pay"), "intent_not_enum"),
    (intent(target="WALLET"), "target_not_enum"),
    (intent(amount_decimal=3), "type_amount_decimal"),
    (intent(customer_candidates="bob"), "type_customer_candidates"),
])
def test_shape_failures_carry_a_reason_and_the_fixed_message(output, reason):
    with pytest.raises(DiagnosedError) as exc:
        check_intent_shape(output)
    assert str(exc.value) == MSG_INVALID and exc.value.reason == reason


@pytest.mark.parametrize("content, finish, reason", [
    ("not json", "stop", "content_not_json"),
    ("   ", "stop", "empty_content"),
    ('{"a": 1}', "tool_calls", "finish_tool_calls"),
    ('{"a": 1}', "content_filter", "finish_content_filter"),
])
def test_chat_json_reasons(content, finish, reason):
    with pytest.raises(DiagnosedError) as exc:
        orr.chat_json(chat(content, finish=finish))
    assert exc.value.reason == reason


def test_validation_reason_is_attached_to_the_request(tmp_path):
    c = client(Fake(body=chat(intent(intent="charge", target="HOME"))), tmp_path)
    with pytest.raises(VoiceError):
        run(orr.OpenRouterIntentParser(c, orr.HAIKU).parse_intent("charge alex two grams", ROSTER))
    assert c.diagnostics[-1]["reason"] == "target_with_intent_charge"


def test_offline_mock_reproduces_haiku_default_reasoning(tmp_path, monkeypatch):
    """Regression guard: had the offline mock modelled Haiku's default reasoning, the free bench
    would have shown stacks A/B at 0% before the paid run."""
    monkeypatch.setitem(orr.REASONING, orr.HAIKU, None)  # the pre-fix request
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(vbs.sys, "stderr", err)
    path = tmp_path / "r.json"
    code = vbs.main(["--offline", "--stacks", "A", "--limit", "2", "--intent-model", orr.HAIKU,
                     "--json", str(path)], out=out)
    assert code == 0
    [stack] = json.loads(path.read_text())["stacks"].values()
    assert stack["metrics"]["errors"] == 2
    case = stack["cases"][0]
    assert case["stage"] == "intent" and case["reason"] == "finish_length"
    assert [r["kind"] for r in case["requests"]] == ["stt", "intent"]
    assert "ERROR at intent: Voice provider ran out of output budget [finish_length]" in err.getvalue()
    assert "reasoning_tokens=256" in err.getvalue()


def test_progress_lines_cover_every_case_and_stack(tmp_path, monkeypatch):
    err = io.StringIO()
    monkeypatch.setattr(vbs.sys, "stderr", err)
    code = vbs.main(["--offline", "--stacks", "A,C", "--limit", "3"], out=io.StringIO())
    lines = [l for l in err.getvalue().splitlines() if l.startswith("[")]
    assert code == 0 and len(lines) == 6
    assert lines[0].startswith("[A 1/3] plain-01: charge alex 12000000000;")
    assert "intent http 200 finish_reason=stop" in lines[0]
    assert KEY not in err.getvalue() and vbs.MOCK_KEY not in err.getvalue()
    quiet = io.StringIO()
    monkeypatch.setattr(vbs.sys, "stderr", quiet)
    vbs.main(["--offline", "--stacks", "A", "--limit", "1", "--quiet"], out=io.StringIO())
    assert quiet.getvalue() == ""


def _clip(path):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\x10\x27\xf0\xd8" * 4000)


def test_missing_clips_are_listed_and_a_paid_run_is_refused_before_any_key_or_request(tmp_path):
    audio = tmp_path / "clips"
    audio.mkdir()
    for case_id in ("plain-01", "plain-02"):
        _clip(audio / f"{case_id}.wav")
    out = io.StringIO()
    code = vbs.main(["--authorize-paid-api", "--audio-dir", str(audio), "--stacks", "A", "--limit", "4",
                     "--budget-usd", "0.10", "--openrouter-key-file", str(tmp_path / "no-such.key"),
                     "--ledger", str(tmp_path / "ledger.json")], out=out)
    assert code == 2
    assert "MISSING CLIPS (2 of 4 selected): plain-03, plain-04" in out.getvalue()
    assert not (tmp_path / "ledger.json").exists()  # refused before the ledger or the key was touched
    # Offline, the run continues over the clips that exist and records the missing ids.
    path = tmp_path / "o.json"
    code = vbs.main(["--offline", "--audio-dir", str(audio), "--stacks", "A", "--limit", "4", "--quiet",
                     "--json", str(path)], out=io.StringIO())
    meta = json.loads(path.read_text())["meta"]
    assert code == 0 and meta["missing_clip_ids"] == ["plain-03", "plain-04"] and meta["clips"] == 2
