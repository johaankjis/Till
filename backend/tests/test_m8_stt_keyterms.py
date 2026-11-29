"""M8 Deepgram keyterm prompting and numerals (loopback only; no network, no credentials)."""
import asyncio
from urllib.parse import parse_qs, urlsplit

import pytest

from app.stt import (MAX_KEYTERM_TOTAL_CHARS, MAX_KEYTERMS, roster_keyterms, validate_keyterms)
from app.voice_contracts import AudioFormat, TranscriptEvent, VoiceError
from test_stt_deepgram import API_KEY, FakeTransport, Recorder, make_adapter, run


def opened_url(**overrides):
    async def scenario():
        transport = FakeTransport()
        session = await make_adapter(transport, **overrides).start(AudioFormat(), Recorder())
        await session.close()
        return transport.open_calls[0]
    return run(scenario())


def test_repeated_keyterm_params_and_numerals():
    url, headers = opened_url(keyterms=("gram", "grams", "johaan", "jis"), numerals=True, language="en")
    query = parse_qs(urlsplit(url).query)
    assert query["keyterm"] == ["gram", "grams", "johaan", "jis"]
    assert query["numerals"] == ["true"]
    assert (query["model"], query["language"], query["interim_results"], query["mip_opt_out"]) == \
        (["nova-3"], ["en"], ["true"], ["true"])
    assert API_KEY not in url and headers == [("Authorization", f"Token {API_KEY}")]


def test_defaults_send_no_keyterms_or_numerals():
    url, _ = opened_url()
    query = parse_qs(urlsplit(url).query)
    assert "keyterm" not in query and "numerals" not in query


@pytest.mark.parametrize("keyterms", [
    "gram", ["Gram"], ["gram!"], ["two  words"], [" gram"], ["a" * 41], [""], [1], ["gram", "gram"],
    ["x%d" % i for i in range(MAX_KEYTERMS + 1)], ["abcdefghij"[: (i % 10) + 1] * 4 for i in range(11)],
    ["café"], ["gram&model=nova-2"], ["gram\nx"],
])
def test_invalid_keyterms_refused_without_echo(keyterms):
    with pytest.raises(VoiceError) as ctx:
        make_adapter(FakeTransport(), keyterms=keyterms)
    assert "café" not in str(ctx.value) and "model=" not in str(ctx.value)


def test_numerals_must_be_bool():
    with pytest.raises(VoiceError):
        make_adapter(FakeTransport(), numerals="true")


def test_roster_keyterms_split_dedupe_and_bounds():
    terms = roster_keyterms(["johaan_jis", "maria_coffee_roasters", "maria_santos", "bob", "x_1",
                             "merchant_vip_customer_dubai_2026", 5, None])
    assert terms[:2] == ("gram", "grams")
    assert terms == ("gram", "grams", "johaan", "jis", "maria", "coffee", "roasters", "santos", "bob",
                     "merchant", "vip", "customer", "dubai")
    assert validate_keyterms(list(terms)) == terms
    big = roster_keyterms([f"customer{i:04d}_name{i:04d}" for i in range(500)])
    assert len(big) <= MAX_KEYTERMS and sum(map(len, big)) <= MAX_KEYTERM_TOTAL_CHARS
    assert roster_keyterms([]) == ("gram", "grams")
    assert roster_keyterms(None) == ("gram", "grams")


def test_voice_connection_passes_roster_keyterms_to_opt_in_factory(tmp_path):
    from app.orders import OrderEngine
    from app.provision import DEMO_CUSTOMERS, provision_mock
    from app.voice_connection import VoiceConnection

    class Parser:
        simulation = False

        async def parse(self, transcript, customers):
            return {"customer": None, "amount_nano": 1, "candidates": [], "message": "Say which customer to charge"}

    class STT:
        metrics = {}

        async def start(self, fmt, cb):
            self.cb = cb
            return self

        async def feed(self, pcm):
            pass

        async def finish(self):
            await self.cb(TranscriptEvent("one nano gram", True, True, False))

        async def close(self):
            pass

    seen = []

    class Factory:
        wants_keyterms = True

        def __call__(self, text, *, keyterms):
            seen.append((text, keyterms))
            return STT()

    async def scenario():
        with OrderEngine(tmp_path / "kt.db") as engine:
            provision_mock(engine)
            for cid, name in DEMO_CUSTOMERS:
                engine.upsert_customer(1, cid, cid, name)
            frames = []

            async def send(frame):
                frames.append(frame)
            conn = VoiceConnection(engine, 1, send, parser=Parser(), stt_factory=Factory(), verified_live_voice=True)
            await conn.start({"simulation": False})
            await conn.stop()
            await conn.task
            await conn.close()
            return frames
    frames = run(scenario())
    [(text, keyterms)] = seen
    assert text is None and keyterms[:2] == ("gram", "grams")
    assert {"alex", "maria", "coffee", "roasters", "bob", "merchant", "vip", "customer", "dubai"} <= set(keyterms)
    assert any(f["type"] == "voice_proposal" for f in frames)
