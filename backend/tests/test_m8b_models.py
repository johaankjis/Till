"""docs/66: intent-model registry, provider filtering, Anthropic schema dialect, text-only intent
stacks, the smoke sample and exact decimals. Offline only: fake transports, no key, nothing billed."""
import io
import json
import os

import pytest

from app import openrouter as orr
from app import voice_bench_stacks as vbs
from app.charge_parser import decimal_to_nano
from app.voice_bench import load_eval_set
from app.voice_contracts import VoiceError
from app.voice_intent import INTENT_SCHEMA, check_intent_shape
from tests.test_m8b_openrouter import ROSTER, Fake, chat, client, intent, run


def test_registry_is_complete_and_the_default_is_gemini_flash():
    assert orr.DEFAULT_INTENT_MODEL == orr.GEMINI_FLASH == "google/gemini-3.6-flash"
    for model in orr.INTENT_MODELS:
        assert model in orr.CHAT_NANO_PER_TOKEN and model in orr.MAX_TOKENS and model in orr.REASONING
        assert orr.PROVIDERS_ONLY[model] and all("/" not in slug for slug in orr.PROVIDERS_ONLY[model])
    # Haiku 5.5 endpoints without structured outputs (Claude Platform on AWS, Amazon Bedrock) are excluded.
    assert set(orr.PROVIDERS_ONLY[orr.HAIKU]) == {"anthropic", "google-vertex", "azure"}
    assert orr.REASONING[orr.QWEN3_30B] is None  # no reasoning control on the instruct model


def test_anthropic_schema_dialect_is_equivalent_and_has_no_type_arrays():
    converted = orr.anthropic_schema(INTENT_SCHEMA)
    assert '"type": [' not in json.dumps(converted)
    assert converted["properties"]["target"]["anyOf"] == [
        {"type": "string", "enum": ["HOME", "TODAY", "PENDING", "HISTORY", "CUSTOMERS", "STATUS"]}, {"type": "null"}]
    assert converted["properties"]["amount_decimal"]["anyOf"] == [{"type": "string"}, {"type": "null"}]
    assert converted["properties"]["intent"] == INTENT_SCHEMA["properties"]["intent"]  # untouched
    assert converted["required"] == INTENT_SCHEMA["required"] and converted["additionalProperties"] is False
    assert INTENT_SCHEMA["properties"]["target"]["type"] == ["string", "null"]  # the original is not mutated
    body = orr.OpenRouterIntentParser(client(Fake()), orr.GEMINI_FLASH).request_body("go home", ROSTER)
    assert body["response_format"]["json_schema"]["schema"] == INTENT_SCHEMA  # Gemini keeps the proven schema


@pytest.mark.parametrize("model", orr.INTENT_MODELS)
def test_every_intent_model_round_trips_offline(model, tmp_path):
    fake = Fake(body=chat(intent(amount_decimal="19.999999999", customer_username="bob")))
    result = run(orr.OpenRouterIntentParser(client(fake, tmp_path), model).parse_intent("19.999999999 grams for bob",
                                                                                        ROSTER))
    assert result.kind == "charge" and result.proposal["amount_nano"] == 19_999_999_999
    body = json.loads(fake.calls[0]["body"])
    assert body["model"] == model and body["provider"]["only"] == list(orr.PROVIDERS_ONLY[model])


@pytest.mark.parametrize("text, nano", [
    ("19.999999999", 19_999_999_999), ("0.000000001", 1), ("0.3", 300_000_000), ("1.25", 1_250_000_000),
    ("20", 20_000_000_000), ("20.000000000", 20_000_000_000), ("2.50", 2_500_000_000), ("00.5", 500_000_000),
])
def test_exact_decimals_are_converted_without_rounding(text, nano):
    assert decimal_to_nano(text) == nano


@pytest.mark.parametrize("text", ["19.9999999999", "20.000000001", "0", "1e1", "1,5", " 3", "+3", "-1", "NaN",
                                  ".5", "5.", "٣", "0x10"])
def test_inexact_or_non_plain_decimals_are_refused_never_rounded(text):
    with pytest.raises(VoiceError):
        decimal_to_nano(text)


def test_a_model_rounding_19_999999999_to_20_is_a_wrong_amount_not_a_silent_fix(tmp_path):
    fake = Fake(body=chat(intent(amount_decimal="20", customer_username="bob")))
    result = run(orr.OpenRouterIntentParser(client(fake, tmp_path), orr.GEMINI_FLASH)
                 .parse_intent("19.999999999 grams for bob", ROSTER))
    assert result.proposal["amount_nano"] == 20_000_000_000  # exactly what the model said; scored as a mismatch


def test_smoke_sample_mixes_charges_navigation_and_refusals():
    _, cases = load_eval_set(include_assistant=True)
    by_id = {c["id"]: c for c in cases}
    sample = [by_id[i] for i in vbs.SMOKE_CASES]
    classes = {vbs.expected_class(c) for c in sample}
    assert classes == {"charge", "navigate", "refusal", "query", "clarify"}  # M8C adds Ask Till classes
    assert sum(vbs.expected_class(c) == "navigate" for c in sample) >= 5
    assert sum(c["must_refuse"] for c in sample) >= 6
    assert {"plain-08", "plain-09", "nat-13"} <= set(vbs.SMOKE_CASES)  # exact decimals
    assert any(c.get("prior") for c in sample)  # context corrections


def test_text_only_stacks_compare_models_offline_without_audio(tmp_path, monkeypatch):
    monkeypatch.setattr(vbs.sys, "stderr", io.StringIO())
    path = tmp_path / "t.json"
    models = ",".join(orr.INTENT_MODELS)
    code = vbs.main(["--offline", "--stacks", "T", "--text-models", models, "--sample", "smoke",
                     "--json", str(path)], out=io.StringIO())
    data = json.loads(path.read_text())
    assert code == 0 and data["meta"]["violations"] == []
    assert len(data["stacks"]) == len(orr.INTENT_MODELS)
    for name, stack in data["stacks"].items():
        m = stack["metrics"]
        assert m["false_proposal_rate"] == 0 and m["false_navigation_rate"] == 0 and m["errors"] == 0, name
        assert all(c["expected"] for c in stack["cases"])
        assert [r["kind"] for r in stack["cases"][0]["requests"]] == ["intent"]  # no STT request


def test_text_only_paid_run_needs_no_audio_but_still_needs_its_key(tmp_path, capsys):
    key = tmp_path / "or.key"
    key.write_text("sk-or-test-not-a-real-key")
    os.chmod(key, 0o644)  # loose: refused before anything is sent or reserved
    code = vbs.main(["--authorize-paid-api", "--stacks", "T", "--text-models", orr.GEMINI_FLASH, "--sample", "smoke",
                     "--openrouter-key-file", str(key), "--budget-usd", "0.05",
                     "--ledger", str(tmp_path / "ledger.json")], out=io.StringIO())
    err = capsys.readouterr().err
    assert code == 2 and "OpenRouter key file refused" in err and "audio-dir" not in err
    assert not (tmp_path / "ledger.json").exists()


@pytest.mark.parametrize("argv, needle", [
    (["--offline", "--stacks", "T", "--text-models", "openai/gpt-9"], "--text-models"),
    (["--offline", "--stacks", "T", "--text-models", f"{orr.HAIKU},{orr.HAIKU}"], "--text-models"),
    (["--authorize-paid-api", "--stacks", "A", "--openrouter-key-file", "k", "--budget-usd", "1"], "--audio-dir"),
])
def test_text_model_and_audio_gates(argv, needle, capsys):
    assert vbs.main(argv, out=io.StringIO()) == 2
    assert needle in capsys.readouterr().err


def test_progress_shows_what_was_wanted_on_a_wrong_answer(tmp_path, monkeypatch):
    err = io.StringIO()
    monkeypatch.setattr(vbs.sys, "stderr", err)
    original = vbs.scripted_intent

    def wrong(case):
        out = original(case)
        if case["id"] == "plain-09":
            out["amount_decimal"] = "20"
        return out
    monkeypatch.setattr(vbs, "scripted_intent", wrong)
    vbs.main(["--offline", "--stacks", "T", "--sample", "smoke"], out=io.StringIO())
    [line] = [l for l in err.getvalue().splitlines() if "plain-09" in l]
    assert "charge bob 20000000000 (want charge bob 19999999999)" in line


def test_check_intent_shape_accepts_anyof_style_null_outputs():
    # The dialect changes the schema only; outputs are the same JSON values either way.
    assert check_intent_shape(intent(target=None, amount_decimal=None))["target"] is None
