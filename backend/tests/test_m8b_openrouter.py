"""M8B OpenRouter providers: request bodies, headers, WAV, response parsing, safe errors, spend.

No network: every transport is an in-process fake. The "key" is a throwaway test string.
"""
import asyncio
import base64
import json
import struct

import pytest

from app import openrouter as orr
from app.voice_bench import SpendLedger
from app.voice_contracts import AudioFormat, MAX_AUDIO_BYTES, TranscriptEvent, VoiceError
from app.voice_intent import MSG_INVALID, PATH_LLM
from app.voice_spend import MSG_SPEND_REACHED, MSG_SPEND_UNAVAILABLE, SpendGuard, usd_to_nano

KEY = "sk-or-test-not-a-real-key-7f3a"
ROSTER = [{"customer_id": 1001, "username": "alex"}, {"customer_id": 1003, "username": "bob"},
          {"customer_id": 1005, "username": "johaan_jis"}, {"customer_id": 1006, "username": "maria_santos"},
          {"customer_id": 1002, "username": "maria_coffee_roasters"}]
SPEECH = struct.pack("<h", 1500) * 1600  # 100 ms above the speech threshold
SILENCE = b"\0" * 3200


def run(coro):
    return asyncio.run(coro)


class Fake:
    """Records requests; answers with a scripted status/body, or raises/sleeps."""

    def __init__(self, status=200, body=None, raises=None, delay=None):
        self.status, self.body, self.raises, self.delay = status, body, raises, delay
        self.calls = []

    async def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "body": body, "timeout": timeout})
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.raises:
            raise self.raises
        body = self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()
        return self.status, body


def chat(content, cost=0.00002, finish="stop"):
    usage = {"prompt_tokens": 900, "completion_tokens": 40}
    if cost is not None:
        usage["cost"] = cost
    return {"choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": json.dumps(content)
                                                              if not isinstance(content, str) else content}}],
            "usage": usage}


def intent(**fields):
    base = {"intent": "charge", "target": None, "amount_decimal": None, "customer_username": None,
            "customer_candidates": [], "asset": "GRAM", "message": None}
    base.update(fields)
    return base


def client(fake, tmp_path=None, **kw):
    spend = SpendGuard(tmp_path / "ledger.json") if tmp_path is not None else None
    return orr.OpenRouterClient(KEY, transport=fake, spend=spend, **kw)


def assert_key_only_in_header(call):
    assert KEY.encode() not in call["body"]
    assert call["headers"] == {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json",
                               "X-Title": "Till voice kit"}
    assert call["url"].startswith("https://openrouter.ai/api/v1/")


# --------------------------------------------------------------------------- WAV

def test_wav_wrap_is_a_strict_16k_mono_s16_wav():
    pcm = SPEECH + SILENCE
    wav = orr.wav_wrap(pcm)
    assert wav[:4] == b"RIFF" and wav[8:16] == b"WAVEfmt " and len(wav) == 44 + len(pcm)
    assert struct.unpack_from("<HHIIHH", wav, 20) == (1, 1, 16000, 32000, 2, 16)
    assert orr.read_wav_strict(wav) == pcm
    with pytest.raises(VoiceError):
        orr.wav_wrap(b"\0")


def _wav(pcm=SPEECH, *, tag=1, channels=1, rate=16000, bits=16, extra=b"", riff_delta=0):
    align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + extra + b"data" + struct.pack("<I", len(pcm)) + pcm
    return b"RIFF" + struct.pack("<I", len(body) + riff_delta) + body


def test_read_wav_strict_accepts_extra_chunks_and_rejects_everything_else():
    assert orr.read_wav_strict(_wav(extra=b"LIST" + struct.pack("<I", 4) + b"abcd")) == SPEECH
    for bad in (_wav(rate=44100), _wav(channels=2), _wav(bits=8), _wav(tag=3), _wav(riff_delta=2), _wav(pcm=b""),
                _wav(pcm=b"\0" * (MAX_AUDIO_BYTES + 2)), b"RIFX" + _wav()[4:], _wav()[:-1], b"", b"not a wav" * 10):
        with pytest.raises(ValueError):
            orr.read_wav_strict(bad)


# --------------------------------------------------------------------------- STT (A/B)

@pytest.mark.parametrize("model", [orr.NOVA3, orr.PARAKEET])
def test_transcription_request_body_and_final_event(model, tmp_path):
    fake = Fake(body={"text": " Charge  alex two grams ", "usage": {"seconds": 0.2, "cost": 0.0000143}})
    events = []

    async def on_event(event):
        events.append(event)

    async def go():
        adapter = orr.OpenRouterTranscriptionAdapter(client(fake, tmp_path), model, keyterms=("gram", "alex"))
        session = await adapter.start(AudioFormat(), on_event)
        await session.feed(SPEECH)
        await session.feed(SILENCE)
        await session.finish()
        await session.close()
        return session
    session = run(go())
    [call] = fake.calls
    assert_key_only_in_header(call)
    assert call["url"] == orr.TRANSCRIPTIONS_URL and call["timeout"] == orr.DEFAULT_TIMEOUT_S
    body = json.loads(call["body"])
    assert set(body) == {"model", "input_audio", "language", "keyterms", "provider"}
    assert body["model"] == model and body["language"] == "en" and body["keyterms"] == ["gram", "alex"]
    assert body["provider"] == {"data_collection": "deny"} and body["input_audio"]["format"] == "wav"
    assert orr.read_wav_strict(base64.b64decode(body["input_audio"]["data"])) == SPEECH + SILENCE
    assert events == [TranscriptEvent("Charge alex two grams", True, True, False)]
    assert session.charged_nano == 14300 and session.metrics["audio_ms"] == 200
    assert session.metrics["request_ms"] >= 0
    ledger = json.loads((tmp_path / "ledger.json").read_text())
    [entry] = ledger["requests"]
    assert entry["status"] == "settled" and entry["cost_nano_usd"] == 14300 and entry["provider"] == "openrouter"
    assert entry["kind"] == "stt" and entry["model"] == model and ledger["spent_nano_usd"] == 14300
    assert KEY not in json.dumps(ledger) and KEY not in repr(adapter_repr(fake, model))


def adapter_repr(fake, model):
    c = client(fake)
    return [c, orr.OpenRouterTranscriptionAdapter(c, model), orr.OpenRouterIntentParser(c), orr.GeminiAudioIntent(c),
            orr.OpenRouterSTTFactory(c, model), orr.GeminiAudioFactory(c)]


def test_keyterms_are_omitted_unless_enabled_and_no_upload_sends_nothing(tmp_path):
    """M8C (docs/67 §3.5): the connection's endpointer decides the upload (``upload_audio``); with
    no speech heard and no manual stop it is False and nothing is sent or paid."""
    fake = Fake(body={"text": "hi", "usage": {"cost": 0.00001}})
    factory = orr.OpenRouterSTTFactory(client(fake, tmp_path), orr.NOVA3, keyterms=False)
    assert factory.wants_keyterms is False
    adapter = factory(None, keyterms=("gram",))
    assert "keyterms" not in adapter.request_body(SPEECH)
    events = []

    async def on_event(event):
        events.append(event)

    async def go():
        session = await adapter.start(AudioFormat(), on_event)
        await session.feed(SILENCE)
        session.upload_audio = False
        await session.finish()
        assert session.uploaded is False
    run(go())
    assert fake.calls == [] and events == [TranscriptEvent("", True, True, False)]
    assert not (tmp_path / "ledger.json").exists() or json.loads((tmp_path / "ledger.json").read_text())["requests"] == []


def test_no_fixed_peak_gate_decides_the_upload(tmp_path):
    """E-2: soft audio (every sample under the old 300 peak) is uploaded when the connection allows it;
    left undecided (direct use, the bench), any audio is uploaded."""
    fake = Fake(body={"text": "charge alex three grams", "usage": {"cost": 0.00001}})
    adapter = orr.OpenRouterSTTFactory(client(fake, tmp_path), orr.PARAKEET)(None)
    soft = struct.pack("<h", 200) * 3200
    for decision in (True, None):
        events = []

        async def on_event(event):
            events.append(event)

        async def go():
            session = await adapter.start(AudioFormat(), on_event)
            await session.feed(soft)
            session.upload_audio = decision
            await session.finish()
            assert session.uploaded is True
        run(go())
        assert events[-1].text == "charge alex three grams"
    assert len(fake.calls) == 2


def test_session_bounds_and_lifecycle(tmp_path):
    adapter = orr.OpenRouterTranscriptionAdapter(client(Fake(body={"text": ""})), orr.NOVA3)

    async def on_event(event):
        pass

    async def go():
        session = await adapter.start(AudioFormat(), on_event)
        for bad in (b"", b"\0", "text", b"\0" * 64002):
            with pytest.raises(VoiceError):
                await session.feed(bad)
        await session.close()
        with pytest.raises(VoiceError):
            await session.feed(SPEECH)
        with pytest.raises(VoiceError):
            await adapter.start(AudioFormat(sample_rate=48000), on_event)
    run(go())
    with pytest.raises(VoiceError):
        orr.OpenRouterTranscriptionAdapter(client(Fake()), "openai/whisper-1")


# --------------------------------------------------------------------------- text intent

@pytest.mark.parametrize("model", orr.INTENT_MODELS)
def test_intent_request_body(model, tmp_path):
    fake = Fake(body=chat(intent(amount_decimal="2", customer_username="alex")))
    parser = orr.OpenRouterIntentParser(client(fake, tmp_path), model)
    result = run(parser.parse_intent("charge alex two grams", ROSTER))
    assert result.kind == "charge" and result.path == PATH_LLM and result.request_sent
    assert result.proposal["amount_nano"] == 2_000_000_000 and result.cost_nano == 20000
    [call] = fake.calls
    assert_key_only_in_header(call)
    body = json.loads(call["body"])
    assert call["url"] == orr.CHAT_URL and body["model"] == model
    # docs/66: only providers whose endpoint lists structured outputs; base slugs (no flex tier).
    assert body["provider"] == {"require_parameters": True, "data_collection": "deny",
                                "only": list(orr.PROVIDERS_ONLY[model])}
    assert body["response_format"]["type"] == "json_schema"
    schema = body["response_format"]["json_schema"]
    assert schema["strict"] is True and schema["schema"]["additionalProperties"] is False
    assert body["max_tokens"] == orr.MAX_TOKENS[model] <= 2048
    # docs/65: Haiku 5.5 reasons by default (catalog default_effort "medium"); it must be turned off
    # explicitly or its thinking consumes the small output budget. Gemini's lowest level is "minimal".
    expected = {orr.HAIKU: {"effort": "none"}, orr.MISTRAL_SMALL: {"effort": "none"},
                orr.GEMINI_FLASH: {"effort": "minimal"}, orr.FLASH_LITE: {"effort": "minimal"},
                orr.GEMINI_38_FLASH: {"effort": "low"}, orr.GPT_OSS_120B: {"effort": "low"},
                orr.GPT_OSS_20B: {"effort": "low"}}
    assert body.get("reasoning") == expected.get(model)  # Qwen instruct: no reasoning field
    if model.startswith("anthropic/"):
        assert '"type": [' not in json.dumps(schema)  # anyOf dialect, no type arrays
    assert "temperature" not in body
    data = json.loads(body["messages"][1]["content"])
    assert data == {"transcript": "charge alex two grams",
                    "known_customers": sorted(c["username"] for c in ROSTER)}
    assert "bare correction" in body["messages"][0]["content"]


def test_intent_precheck_sends_and_reserves_nothing(tmp_path):
    fake = Fake(body=chat(intent()))
    parser = orr.OpenRouterIntentParser(client(fake, tmp_path))
    for text in ("ten euros for bob", "cancel the last order", "refund alex"):
        result = run(parser.parse_intent(text, ROSTER))
        assert result.kind == "refusal" and not result.request_sent
    assert fake.calls == []


def test_intent_navigation_and_legacy_parse(tmp_path):
    fake = Fake(body=chat(intent(intent="navigate", target="TODAY")))
    parser = orr.OpenRouterIntentParser(client(fake, tmp_path))
    result = run(parser.parse_intent("how am I doing today", ROSTER))
    assert result.kind == "navigate" and result.target == "TODAY"
    proposal = run(parser.parse("how am I doing today", ROSTER))
    assert proposal["customer"] is None and proposal["amount_nano"] is None and proposal["message"]


# --------------------------------------------------------------------------- audio intent (C)

def test_gemini_audio_request_and_preparsed_intent(tmp_path):
    output = {"transcript": "Charge johaan zero point three grams",
              **intent(amount_decimal="0.3", customer_username="johaan_jis")}
    fake = Fake(body=chat(output, cost=0.0004))
    events = []

    async def on_event(event):
        events.append(event)

    factory = orr.GeminiAudioFactory(client(fake, tmp_path))
    assert factory.wants_roster is True

    async def go():
        session = await factory(None, roster=("bob", "alex", "johaan_jis")).start(AudioFormat(), on_event)
        await session.feed(SPEECH)
        await session.finish()
        return session
    session = run(go())
    [call] = fake.calls
    assert_key_only_in_header(call)
    body = json.loads(call["body"])
    assert body["model"] == "google/gemini-3.6-flash" and body["reasoning"] == {"effort": "minimal"}
    assert body["provider"] == orr.chat_provider(orr.GEMINI_AUDIO)
    assert body["response_format"]["json_schema"]["strict"] is True
    assert "transcript" in body["response_format"]["json_schema"]["schema"]["required"]
    text_part, audio_part = body["messages"][1]["content"]
    assert json.loads(text_part["text"]) == {"known_customers": ["alex", "bob", "johaan_jis"]}
    assert audio_part["type"] == "input_audio" and audio_part["input_audio"]["format"] == "wav"
    assert orr.read_wav_strict(base64.b64decode(audio_part["input_audio"]["data"])) == SPEECH
    assert events == [TranscriptEvent("Charge johaan zero point three grams", True, True, False)]
    assert session.intent_output == intent(amount_decimal="0.3", customer_username="johaan_jis")
    assert session.charged_nano == 400000


@pytest.mark.parametrize("content", [
    {"transcript": "x", **intent(), "extra": True}, intent(), {"transcript": 5, **intent()},
    {"transcript": "x", **intent(target="SETTINGS")}, "not json", "[1, 2]",
])
def test_gemini_audio_schema_violations(content, tmp_path):
    fake = Fake(body=chat(content))
    adapter = orr.GeminiAudioIntent(client(fake, tmp_path))
    with pytest.raises(VoiceError) as caught:
        run(adapter.understand(SPEECH))
    assert str(caught.value) == MSG_INVALID and KEY not in str(caught.value)
    entry = json.loads((tmp_path / "ledger.json").read_text())["requests"][0]
    assert entry["status"] == "settled"  # the call was paid even though its output was refused


def test_audio_only_parser_never_parses_text():
    with pytest.raises(VoiceError):
        run(orr.AudioIntentOnlyParser().parse("charge alex", ROSTER))


# --------------------------------------------------------------------------- failures

@pytest.mark.parametrize("status,message", [
    (400, "Voice provider rejected the request"), (401, "Voice provider rejected the key"),
    (402, "Voice provider credit exhausted"), (403, "Voice provider refused the request"),
    (404, "Voice model unavailable"), (408, "Voice provider timed out"), (429, "Voice provider is busy; try again"),
    (500, "Voice provider unavailable"), (502, "Voice provider unavailable"), (503, "Voice provider unavailable"),
    (302, "Voice provider unavailable"),
])
def test_http_failures_map_to_fixed_safe_messages(status, message, tmp_path):
    fake = Fake(status=status, body={"error": {"code": status, "message": f"bad key {KEY} at /Users/me"}})
    parser = orr.OpenRouterIntentParser(client(fake, tmp_path))
    with pytest.raises(VoiceError) as caught:
        run(parser.parse_intent("show me something", ROSTER))
    assert str(caught.value) == message
    assert KEY not in repr(caught.value) and caught.value.__cause__ is None and caught.value.__suppress_context__
    entry = json.loads((tmp_path / "ledger.json").read_text())["requests"][0]
    assert entry["status"] == "charged_worst_case"  # no usage.cost: the reservation stands


@pytest.mark.parametrize("fake,message", [
    (Fake(delay=5), "Voice provider timed out"),
    (Fake(raises=OSError(f"connect failed key={KEY}")), "Voice provider unavailable"),
    (Fake(raises=RuntimeError(KEY)), "Voice provider unavailable"),
    (Fake(body=b"{not json"), MSG_INVALID), (Fake(body=b"[]"), MSG_INVALID),
    (Fake(body={"error": {"message": KEY}}), "Voice provider unavailable"),
    (Fake(body={"choices": []}), MSG_INVALID),
    (Fake(body=chat(intent(), finish="length")), "Voice provider ran out of output budget"),
    (Fake(body=chat(intent(), finish="content_filter")), "Voice provider refused the request"),
    (Fake(body=chat("{bad")), MSG_INVALID),
    (Fake(body=chat({**intent(), "extra": 1})), MSG_INVALID),
    (Fake(body=chat(intent(intent="navigate", target="WALLET"))), MSG_INVALID),
])
def test_timeouts_transport_and_malformed_bodies_are_safe(fake, message, tmp_path):
    c = client(fake, tmp_path, timeout=0.05)
    with pytest.raises(VoiceError) as caught:
        run(orr.OpenRouterIntentParser(c).parse_intent("anything unpaid right now", ROSTER))
    assert str(caught.value) == message and KEY not in str(caught.value)


def test_schema_violation_values_are_refused_locally(tmp_path):
    cases = [(intent(amount_decimal="25", customer_username="bob"), "twenty five grams to bob"),
             (intent(customer_username="carol", amount_decimal="1"), "one gram to carol")]
    for output, text in cases:
        result = run(orr.OpenRouterIntentParser(client(Fake(body=chat(output)), tmp_path)).parse_intent(text, ROSTER))
        assert result.kind == "refusal" and result.proposal["customer"] is None
        assert result.proposal["amount_nano"] is None


def test_missing_usage_cost_keeps_the_worst_case(tmp_path):
    fake = Fake(body=chat(intent(intent="navigate", target="HOME"), cost=None))
    c = client(fake, tmp_path)
    parser = orr.OpenRouterIntentParser(c)
    result = run(parser.parse_intent("return to the dashboard", ROSTER))
    worst = parser.worst_nano("return to the dashboard", ROSTER)
    assert result.cost_nano == worst > 0 and c.missing_cost_responses == 1
    ledger = json.loads((tmp_path / "ledger.json").read_text())
    assert ledger["requests"][0]["status"] == "charged_worst_case" and ledger["spent_nano_usd"] == worst
    assert ledger["requests"][0]["cost_source"] == "missing"


def test_client_configuration_guards():
    for bad in ("", "has space", "line\nbreak", None, 5):
        with pytest.raises(VoiceError):
            orr.OpenRouterClient(bad, transport=Fake())
    with pytest.raises(VoiceError):
        orr.OpenRouterClient(KEY)  # a real transport without a spend ledger is refused
    with pytest.raises(VoiceError):
        orr.OpenRouterClient(KEY, transport=Fake(), timeout=0)
    c = orr.OpenRouterClient(KEY, transport=Fake(), send_title=False)
    assert c.headers() == {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
    assert KEY not in repr(c) and KEY not in str(vars(orr.OpenRouterIntentParser(c)).get("model"))
    with pytest.raises(VoiceError):
        orr.OpenRouterIntentParser(c, "openai/gpt-x")


def test_real_transport_refuses_plain_http():
    with pytest.raises(VoiceError):
        run(orr.HttpxTransport()("http://openrouter.ai/api/v1/chat/completions", {}, b"{}", 1.0))


# --------------------------------------------------------------------------- spend and prices

def test_prices_and_worst_cases():
    assert orr.PRICES_AS_OF == "2026-11-27"
    assert orr.stt_worst_nano(orr.NOVA3, 32000) == 71667  # $0.0000716667/s, rounded up
    assert orr.stt_worst_nano(orr.PARAKEET, 32000 * 3 + 2) == 100000  # 4 whole seconds
    assert orr.stt_worst_nano(orr.PARAKEET, 2) == 25000  # at least one second
    assert orr.chat_worst_nano(orr.HAIKU, 1000, 256) == (1000 + 512) * 110 + 256 * 550  # worst listed provider
    assert orr.chat_worst_nano(orr.FLASH_LITE, 0, 512) == 512 * 300 + (512 + 1024) * 2500
    assert orr.chat_worst_nano(orr.GEMINI_AUDIO, 0, 1024, 32000) == (512 + 64) * 750 + (1024 + 1024) * 3750
    assert usd_to_nano(0.0000143) == 14300 and usd_to_nano(0) == 0
    for bad in (None, "0.1", -1.0, float("nan"), float("inf"), True, 2.0):
        assert usd_to_nano(bad) is None


def test_spend_cap_refuses_before_sending(tmp_path):
    fake = Fake(body=chat(intent()))
    guard = SpendGuard(tmp_path / "ledger.json", run_budget_nano=1000)  # far below one worst case
    parser = orr.OpenRouterIntentParser(orr.OpenRouterClient(KEY, transport=fake, spend=guard))
    with pytest.raises(VoiceError) as caught:
        run(parser.parse_intent("is everything connected", ROSTER))
    assert str(caught.value) == MSG_SPEND_REACHED and fake.calls == []


def test_ledger_io_errors_refuse_all_paid_calls(tmp_path):
    (tmp_path / "ledger.json").write_text("{corrupt")
    fake = Fake(body=chat(intent()))
    parser = orr.OpenRouterIntentParser(client(fake, tmp_path))
    with pytest.raises(VoiceError) as caught:
        run(parser.parse_intent("is everything connected", ROSTER))
    assert str(caught.value) == MSG_SPEND_UNAVAILABLE and fake.calls == []
    assert (tmp_path / "ledger.json").read_text() == "{corrupt"  # never reset


def test_cancelled_request_keeps_the_worst_case(tmp_path):
    fake = Fake(body=chat(intent()), delay=10)
    parser = orr.OpenRouterIntentParser(client(fake, tmp_path))

    async def go():
        task = asyncio.create_task(parser.parse_intent("is everything connected", ROSTER))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    run(go())
    entry = json.loads((tmp_path / "ledger.json").read_text())["requests"][0]
    assert entry["status"] == "charged_worst_case"


def test_ledger_is_released_between_operations(tmp_path):
    fake = Fake(body=chat(intent(intent="navigate", target="HOME")))
    parser = orr.OpenRouterIntentParser(client(fake, tmp_path))
    run(parser.parse_intent("return to the dashboard", ROSTER))
    ledger = SpendLedger(tmp_path / "ledger.json")  # would raise if a lock were still held
    ledger.close()
