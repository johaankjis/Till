"""Deepgram adapter tests against in-memory mock transports (M3, OpenCode).

No test contacts api.deepgram.com or any external service: the transport is a
scriptable in-process double speaking the documented /v1/listen wire protocol
(binary audio frames, KeepAlive/Finalize/CloseStream text control frames,
Results/Metadata/Error server messages). Failure, timeout, cancellation-safe
cleanup and credential-hygiene behaviour are exercised end to end.
"""

from __future__ import annotations

import asyncio
import json
from time import monotonic
from urllib.parse import parse_qs, urlsplit

import pytest

from app.stt import (
    DEEPGRAM_LISTEN_URL,
    DEEPGRAM_MODELS,
    DeepgramSTTAdapter,
    DeepgramWebSocketTransport,
    WhisperSTTAdapter,
)
from app.voice_contracts import (
    MAX_AUDIO_BYTES,
    MAX_AUDIO_FRAME_BYTES,
    AudioFormat,
    TranscriptEvent,
    VoiceError,
)

API_KEY = "k-test-never-a-live-credential"

#: Allowed stage metric names (numeric millisecond durations only).
STAGE_METRICS = {
    "connect_ms", "first_feed_ms", "first_partial_ms", "first_final_ms",
    "finalize_ms", "close_ms", "total_ms",
}


def run(coro):
    """Run a coroutine to completion (no pytest-asyncio in the lock file)."""
    return asyncio.run(coro)


async def wait_until(predicate, timeout: float = 2.0, step: float = 0.001):
    """Await a predicate (white-box checks included) with a hard bound."""
    deadline = monotonic() + timeout
    while not predicate():
        assert monotonic() < deadline, "expected condition was not reached"
        await asyncio.sleep(step)


def results_message(text, *, final=False, speech_final=False, from_finalize=False):
    message = {
        "type": "Results",
        "channel_index": [0, 1],
        "duration": 0.05,
        "start": 0.0,
        "is_final": final,
        "speech_final": speech_final,
        "channel": {
            "alternatives": [{"transcript": text, "confidence": 1.0, "words": []}]
        },
        "metadata": {"request_id": "r", "model_info": {"name": "m", "version": "v", "arch": "a"},
                     "model_uuid": "u"},
    }
    if from_finalize:
        message["from_finalize"] = True
    return json.dumps(message)


METADATA_MESSAGE = json.dumps({
    "type": "Metadata", "transaction_key": "deprecated", "request_id": "r",
    "sha256": "s", "created": "c", "duration": 0.0, "channels": 1,
})


class FakeServerConnection:
    """In-memory server double implementing the transport interface."""

    def __init__(self, *, auto_interim=True, auto_finalize=True, auto_close=True,
                 finalize_text="final words", fail_sends_after=None):
        self.sent: list = []
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.server_closed = False
        self.close_code = None
        self.client_closes = 0
        self.auto_interim = auto_interim
        self.auto_finalize = auto_finalize
        self.auto_close = auto_close
        self.finalize_text = finalize_text
        self.fail_sends_after = fail_sends_after
        self._sends = 0

    # -- client -> server ----------------------------------------------------

    async def send(self, message):
        self._sends += 1
        if self.fail_sends_after is not None and self._sends > self.fail_sends_after:
            raise OSError("simulated transport failure with key API_KEY_LEAK")
        self.sent.append(message)
        if isinstance(message, bytes):
            if self.auto_interim:
                self.inbox.put_nowait(
                    results_message(f"interim {self._sends}", final=False)
                )
            return
        try:
            control = json.loads(message)
        except ValueError:
            return
        kind = control.get("type") if isinstance(control, dict) else None
        if kind == "Finalize" and self.auto_finalize:
            self.inbox.put_nowait(
                results_message(
                    self.finalize_text, final=True, speech_final=True,
                    from_finalize=True,
                )
            )
        elif kind == "CloseStream" and self.auto_close:
            self.inbox.put_nowait(METADATA_MESSAGE)
            self.server_close(1000)

    # -- server -> client ----------------------------------------------------

    def push(self, message) -> None:
        self.inbox.put_nowait(message)

    def server_close(self, code=1011) -> None:
        """Close after draining already-queued messages, like a real socket."""
        self.close_code = code
        self.server_closed = True
        self.inbox.put_nowait(None)  # sentinel wakes a blocked recv()

    async def recv(self):
        item = await self.inbox.get()
        if item is None:
            raise ConnectionResetError(f"server closed {self.close_code}")
        return item

    async def close(self, code=1000, reason=""):
        self.client_closes += 1

    # -- helpers -------------------------------------------------------------

    @property
    def text_frames(self):
        return [m for m in self.sent if isinstance(m, str)]

    @property
    def binary_frames(self):
        return [m for m in self.sent if isinstance(m, bytes)]

    def keepalive_count(self):
        return sum(1 for m in self.text_frames if json.loads(m).get("type") == "KeepAlive")


class FakeTransport:
    """Records open() calls; returns the scripted connection."""

    def __init__(self, connection=None, *, fail_open=None, open_delay_s=None):
        self.connection = connection if connection is not None else FakeServerConnection()
        self.open_calls: list = []
        self.fail_open = fail_open
        self.open_delay_s = open_delay_s

    async def open(self, url, headers):
        self.open_calls.append((url, headers))
        if self.open_delay_s is not None:
            await asyncio.sleep(self.open_delay_s)
        if self.fail_open is not None:
            raise self.fail_open
        return self.connection


class Recorder:
    def __init__(self, *, fail_on=None):
        self.events: list[TranscriptEvent] = []
        self.fail_on = fail_on

    async def __call__(self, event: TranscriptEvent):
        if self.fail_on is not None and event.text == self.fail_on:
            raise RuntimeError("callback exploded")
        self.events.append(event)


def make_adapter(transport, **overrides):
    """Fast, bounded adapter wired to an injected transport."""
    kwargs = dict(
        transport=transport,
        keepalive_interval_s=9.9,      # documented window; never fires in fast tests
        connect_timeout_s=0.2,
        send_timeout_s=0.2,
        finalize_timeout_s=0.05,
        close_timeout_s=0.1,
    )
    kwargs.update(overrides)
    return DeepgramSTTAdapter(API_KEY, **kwargs)


def query_of(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


class TestListenUrlAndCredentials:
    def test_listen_url_default_query_and_header(self):
        async def scenario():
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), Recorder())
            await session.close()
            return transport

        transport = run(scenario())
        url, headers = transport.open_calls[0]
        assert url.startswith(DEEPGRAM_LISTEN_URL + "?")
        assert query_of(url) == {
            "model": "nova-3",
            "language": "en-US",
            "encoding": "linear16",
            "sample_rate": "16000",
            "channels": "1",
            "interim_results": "true",
            "mip_opt_out": "true",
        }
        assert headers == [("Authorization", f"Token {API_KEY}")]

    def test_mip_opt_out_is_true_by_default_and_configurable(self):
        async def scenario():
            transport = FakeTransport()
            adapter = make_adapter(transport, mip_opt_out=False)
            session = await adapter.start(AudioFormat(), Recorder())
            await session.close()
            return transport

        transport = run(scenario())
        # The Model Improvement Partnership Program opt-out is the default
        # safety choice for any future authorized live run.
        assert query_of(transport.open_calls[0][0])["mip_opt_out"] == "false"

    def test_interim_results_and_endpointing_are_query_options(self):
        async def scenario():
            transport = FakeTransport()
            adapter = make_adapter(transport, interim_results=False, endpointing_ms=300)
            session = await adapter.start(AudioFormat(), Recorder())
            await session.close()
            return transport

        transport = run(scenario())
        query = query_of(transport.open_calls[0][0])
        assert query["interim_results"] == "false"
        assert query["endpointing"] == "300"

    def test_endpointing_omitted_by_default(self):
        async def scenario():
            transport = FakeTransport()
            session = await make_adapter(transport).start(AudioFormat(), Recorder())
            await session.close()
            return transport

        transport = run(scenario())
        assert "endpointing" not in query_of(transport.open_calls[0][0])

    @pytest.mark.parametrize(
        "overrides",
        [
            dict(model="not-a-model"),
            dict(language="en US!"),
            dict(language="x" * 40),
            dict(endpoint="http://api.deepgram.com/v1/listen"),
            dict(interim_results="yes"),
            dict(mip_opt_out="true"),
            dict(endpointing_ms=0),
            dict(endpointing_ms=20_000),
            dict(keepalive_interval_s=0.0),
            dict(keepalive_interval_s=10.0),
            dict(connect_timeout_s=0),
            dict(send_timeout_s=-1),
            dict(finalize_timeout_s=None),
            dict(close_timeout_s=False),
            dict(max_frame_bytes=0),
            dict(max_total_bytes=100),
            dict(transport=object(), clock="nope"),
        ],
    )
    def test_constructor_rejects_unsupported_configuration(self, overrides):
        with pytest.raises(VoiceError):
            DeepgramSTTAdapter(API_KEY, **overrides)

    @pytest.mark.parametrize("bad_key", ["", None, 123])
    def test_constructor_requires_explicit_non_empty_key(self, bad_key):
        with pytest.raises(VoiceError):
            DeepgramSTTAdapter(bad_key)

    def test_default_transport_is_the_pinned_websockets_transport(self):
        adapter = DeepgramSTTAdapter(API_KEY)
        assert isinstance(adapter._transport, DeepgramWebSocketTransport)

    def test_websockets_transport_refuses_plain_ws_by_default(self):
        async def scenario():
            transport = DeepgramWebSocketTransport()
            await transport.open("ws://127.0.0.1:9000/v1/listen", [])

        with pytest.raises(VoiceError):
            run(scenario())

    def test_websockets_transport_rejects_non_ws_urls(self):
        async def scenario():
            transport = DeepgramWebSocketTransport()
            await transport.open("https://api.deepgram.com/v1/listen", [])

        with pytest.raises(VoiceError):
            run(scenario())

    def test_start_validates_format_and_callback_before_opening(self):
        async def scenario(fmt, callback):
            transport = FakeTransport()
            adapter = make_adapter(transport)
            await adapter.start(fmt, callback)
            return transport

        with pytest.raises(VoiceError):
            run(scenario(AudioFormat(sample_rate=44100), Recorder()))
        with pytest.raises(VoiceError):
            run(scenario(AudioFormat(), None))
        with pytest.raises(VoiceError):
            run(scenario(AudioFormat(), lambda event: None))

    def test_documented_models_are_the_only_accepted_set(self):
        assert "nova-3" in DEEPGRAM_MODELS
        assert len(DEEPGRAM_MODELS) == 30  # the documented listen.v1 model enum


class TestStreamingFlow:
    def test_feed_sends_binary_frames_and_delivers_interim(self):
        async def scenario():
            recorder = Recorder()
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            frame = b"\x00\x01" * 1600  # 3200 bytes = 100 ms of s16le mono
            await session.feed(frame)
            await session.feed(frame)
            await wait_until(lambda: len(recorder.events) >= 1)
            return recorder, transport, frame

        recorder, transport, frame = run(scenario())
        assert transport.connection.binary_frames == [frame, frame]
        event = recorder.events[0]
        assert isinstance(event, TranscriptEvent)
        assert event.text.startswith("interim ")
        assert event.final is False
        assert event.speech_final is False
        assert event.simulation is False

    def test_finish_sends_finalize_and_flushes_final_before_returning(self):
        async def scenario():
            recorder = Recorder()
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await wait_until(lambda: len(recorder.events) >= 1)
            started = monotonic()
            await session.finish()
            elapsed = monotonic() - started
            await session.close()
            return recorder, transport, session.metrics, elapsed

        recorder, transport, metrics, elapsed = run(scenario())
        # The flushed final was delivered before finish() returned.
        assert [(e.text, e.final, e.speech_final, e.simulation) for e in recorder.events] == [
            ("interim 1", False, False, False),
            ("final words", True, True, False),
        ]
        controls = [json.loads(m) for m in transport.connection.text_frames]
        assert {"type": "Finalize"} in controls
        assert elapsed < 1.0  # bounded; did not wait out the flush timeout
        assert metrics["finalize_ms"] >= 0
        assert "first_final_ms" in metrics

    def test_finish_returns_after_bounded_wait_when_no_ack_comes(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_finalize=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)  # finalize_timeout_s = 0.05
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            started = monotonic()
            await session.finish()
            elapsed = monotonic() - started
            await session.close()
            return elapsed, session.metrics

        elapsed, metrics = run(scenario())
        # The acknowledgement is documented as typical, not guaranteed: an
        # elapsed bound is not by itself a provider failure, but it is bounded.
        assert 0.0 <= elapsed < 1.0
        assert metrics["finalize_ms"] >= 0

    def test_provider_failure_during_flush_fails_closed(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_finalize=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            finish_task = asyncio.ensure_future(session.finish())
            await asyncio.sleep(0.01)
            connection.server_close(1011)  # provider drops the connection mid-flush
            try:
                await finish_task
            except VoiceError as exc:
                await session.close()
                return exc
            await session.close()
            return None

        exc = run(scenario())
        assert exc is not None
        assert str(exc) == "voice recognition is unavailable"
        assert "1011" not in str(exc)

    def test_no_transcript_events_after_finish_returns(self):
        async def scenario():
            recorder = Recorder()
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await wait_until(lambda: len(recorder.events) >= 1)
            await session.finish()
            count = len(recorder.events)
            transport.connection.push(results_message("late words", final=True))
            await asyncio.sleep(0.05)
            await session.close()
            return recorder, count

        recorder, count = run(scenario())
        assert len(recorder.events) == count
        assert all(e.text != "late words" for e in recorder.events)

    def test_close_sends_closestream_and_is_idempotent(self):
        async def scenario():
            recorder = Recorder()
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await session.close()
            first_close_sends = transport.connection.client_closes
            await session.close()
            return transport, session.metrics, first_close_sends

        transport, metrics, first_close_sends = run(scenario())
        controls = [json.loads(m) for m in transport.connection.text_frames]
        assert controls.count({"type": "CloseStream"}) == 1
        assert transport.connection.client_closes == first_close_sends
        assert metrics["close_ms"] >= 0
        assert metrics["total_ms"] >= 0

    def test_close_without_finish_is_allowed(self):
        async def scenario():
            recorder = Recorder()
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.close()
            return session

        session = run(scenario())
        assert session.metrics["close_ms"] >= 0
        with pytest.raises(VoiceError):
            run(session.feed(b"\x00\x00"))
        with pytest.raises(VoiceError):
            run(session.finish())

    def test_sessions_from_one_adapter_are_independent(self):
        async def scenario():
            first_recorder, second_recorder = Recorder(), Recorder()
            first_transport, second_transport = FakeTransport(), FakeTransport()
            adapter = make_adapter(first_transport)
            first = await adapter.start(AudioFormat(), first_recorder)
            second = await DeepgramSTTAdapter(
                API_KEY, transport=second_transport, finalize_timeout_s=0.05,
                close_timeout_s=0.1, keepalive_interval_s=9.9,
            ).start(AudioFormat(), second_recorder)
            await first.feed(b"\x00\x01" * 1600)
            await second.feed(b"\x00\x01" * 800)
            await wait_until(lambda: len(first_recorder.events) >= 1)
            await wait_until(lambda: len(second_recorder.events) >= 1)
            await first.close()
            await second.close()
            return first_recorder.events, second_recorder.events

        first_events, second_events = run(scenario())
        assert first_events[0].text == "interim 1"
        assert second_events[0].text == "interim 1"
        assert len(first_events) == len(second_events) == 1


class TestProviderFailuresAndSafety:
    def test_open_failure_raises_static_safe_error(self):
        async def scenario():
            transport = FakeTransport(
                fail_open=OSError("HTTP 401 dg-error=INVALID key=supersecret")
            )
            adapter = make_adapter(transport)
            await adapter.start(AudioFormat(), Recorder())

        with pytest.raises(VoiceError) as raised:
            run(scenario())
        assert str(raised.value) == "could not open the speech connection"
        assert raised.value.__cause__ is None
        assert "supersecret" not in str(raised.value)
        assert "401" not in str(raised.value)

    def test_open_failure_preserves_voice_error_reason(self):
        async def scenario():
            transport = FakeTransport(fail_open=VoiceError("endpoint refused"))
            return await make_adapter(transport).start(AudioFormat(), Recorder())

        with pytest.raises(VoiceError) as raised:
            run(scenario())
        assert str(raised.value) == "endpoint refused"

    def test_open_timeout_is_bounded(self):
        async def scenario():
            transport = FakeTransport(open_delay_s=5.0)
            adapter = make_adapter(transport, connect_timeout_s=0.05)
            started = monotonic()
            await adapter.start(AudioFormat(), Recorder())
            return monotonic() - started

        with pytest.raises(VoiceError) as raised:
            run(scenario())
        assert str(raised.value) == "could not open the speech connection"
        assert raised.value.__cause__ is None

    def test_send_failure_fails_session_and_never_leaks_detail(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(fail_sends_after=1)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)  # send #1 succeeds
            errors = []
            for operation in (lambda: session.feed(b"\x00\x01" * 1600),
                              lambda: session.feed(b"\x00\x01" * 1600),
                              lambda: session.finish()):
                try:
                    await operation()
                except VoiceError as exc:
                    errors.append(str(exc))
            started = monotonic()
            await session.close()
            close_elapsed = monotonic() - started
            return errors, close_elapsed, session.metrics

        errors, close_elapsed, metrics = run(scenario())
        assert errors[0] == "speech connection is not available"
        assert errors[1] == "voice recognition is unavailable"
        assert errors[2] == "voice recognition is unavailable"
        assert "LEAK" not in " ".join(errors)
        assert close_elapsed < 1.0  # cleanup stayed bounded
        assert metrics["close_ms"] >= 0

    def test_server_close_while_listening_fails_closed(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection()
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            connection.server_close(1011)
            await wait_until(lambda: session._failure is not None)
            errors = []
            for operation in (lambda: session.feed(b"\x00\x00"),
                              lambda: session.finish()):
                try:
                    await operation()
                except VoiceError as exc:
                    errors.append(str(exc))
            await session.close()
            return errors

        errors = run(scenario())
        assert errors == ["voice recognition is unavailable"] * 2
        assert "1011" not in " ".join(errors)

    def test_server_error_message_fails_without_provider_detail(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_interim=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            connection.push(json.dumps({
                "type": "Error", "variant": "SECRETVARIANT",
                "description": "quota gone for key=abc123",
            }))
            await wait_until(lambda: session._failure is not None)
            # No transcript event is emitted for or after the provider error.
            connection.push(results_message("after error", final=True))
            await asyncio.sleep(0.02)
            assert recorder.events == []
            try:
                await session.feed(b"\x00\x00")
            except VoiceError as exc:
                await session.close()
                return exc
            await session.close()
            return None

        exc = run(scenario())
        assert exc is not None
        assert str(exc) == "voice recognition is unavailable"
        assert "SECRETVARIANT" not in str(exc)
        assert "abc123" not in str(exc)

    def test_malformed_server_text_fails_closed(self):
        async def scenario(payload):
            recorder = Recorder()
            connection = FakeServerConnection(auto_interim=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            connection.push(payload)
            await wait_until(lambda: session._failure is not None)
            return session

        for payload in ("not json at all", '"a json string"', "123"):
            session = run(scenario(payload))
            with pytest.raises(VoiceError):
                run(session.feed(b"\x00\x00"))

    def test_malformed_results_frame_fails_closed(self):
        async def scenario(payload):
            recorder = Recorder()
            connection = FakeServerConnection(auto_interim=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            connection.push(json.dumps(payload))
            await wait_until(lambda: session._failure is not None)
            return session

        for payload in (
            {"type": "Results", "is_final": True},
            {"type": "Results", "channel": {}},
            {"type": "Results", "channel": {"alternatives": []}},
            {"type": "Results", "channel": {"alternatives": [{"transcript": 7}]}},
        ):
            session = run(scenario(payload))
            with pytest.raises(VoiceError):
                run(session.feed(b"\x00\x00"))

    def test_callback_exception_fails_closed(self):
        async def scenario():
            recorder = Recorder(fail_on="interim 1")
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await wait_until(lambda: session._failure is not None)
            try:
                await session.finish()
            except VoiceError as exc:
                await session.close()
                return exc
            await session.close()
            return None

        exc = run(scenario())
        assert exc is not None
        assert str(exc) == "voice recognition is unavailable"

    def test_binary_server_frames_are_ignored_safely(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_interim=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            connection.push(b"\x00\x01\x02")  # the protocol has no binary server frames
            await asyncio.sleep(0.02)
            await session.feed(b"\x00\x01" * 1600)  # still listening
            await session.close()
            return recorder.events

        events = run(scenario())
        assert events == []

    def test_empty_transcript_results_are_not_emitted(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(finalize_text="")
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await wait_until(lambda: len(recorder.events) >= 1)
            started = monotonic()
            await session.finish()  # empty from_finalize flush is still an ack
            elapsed = monotonic() - started
            await session.close()
            return recorder.events, elapsed

        events, elapsed = run(scenario())
        assert [(e.text, e.final) for e in events] == [("interim 1", False)]
        assert elapsed < 1.0  # the empty from_finalize ack unblocked the wait


class TestFeedValidationOnLiveSession:
    @pytest.mark.parametrize("bad", ["text", 5, None, bytearray(b"ab"), memoryview(b"ab")])
    def test_feed_rejects_non_bytes(self, bad):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_interim=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(bad)

        with pytest.raises(VoiceError):
            run(scenario())

    def test_rejected_frames_are_never_sent(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_interim=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            for bad in (b"", b"\x00" * 3, b"\x00" * (MAX_AUDIO_FRAME_BYTES + 2)):
                try:
                    await session.feed(bad)
                except VoiceError:
                    pass
            await session.close()
            return connection

        connection = run(scenario())
        assert connection.binary_frames == []

    def test_total_capture_bound_is_enforced_on_the_wire_side(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_interim=False)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            for _ in range(MAX_AUDIO_BYTES // MAX_AUDIO_FRAME_BYTES):
                await session.feed(b"\x00" * MAX_AUDIO_FRAME_BYTES)
            try:
                await session.feed(b"\x00\x00")
            except VoiceError:
                await session.close()
                return connection, False
            await session.close()
            return connection, True

        connection, accepted = run(scenario())
        assert not accepted
        assert len(connection.binary_frames) == MAX_AUDIO_BYTES // MAX_AUDIO_FRAME_BYTES


class TestKeepalive:
    def test_keepalive_text_frames_are_sent_while_listening(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection()
            transport = FakeTransport(connection)
            adapter = make_adapter(transport, keepalive_interval_s=0.05)
            session = await adapter.start(AudioFormat(), recorder)
            await wait_until(lambda: connection.keepalive_count() >= 2)
            frames = connection.text_frames
            await session.close()
            return frames

        frames = run(scenario())
        keepalives = [json.loads(m) for m in frames
                      if json.loads(m).get("type") == "KeepAlive"]
        assert len(keepalives) >= 2
        # KeepAlive must be a text frame (binary may be mishandled per docs).
        assert all(isinstance(m, str) for m in frames)

    def test_keepalive_stops_after_finish(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection()
            transport = FakeTransport(connection)
            adapter = make_adapter(transport, keepalive_interval_s=0.05)
            session = await adapter.start(AudioFormat(), recorder)
            await session.finish()
            count = connection.keepalive_count()
            await asyncio.sleep(0.1)
            await session.close()
            return connection.keepalive_count() - count

        assert run(scenario()) == 0

    def test_keepalive_failure_fails_session(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(fail_sends_after=0)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport, keepalive_interval_s=0.05)
            session = await adapter.start(AudioFormat(), recorder)
            await wait_until(lambda: session._failure is not None)
            try:
                await session.feed(b"\x00\x00")
            except VoiceError as exc:
                await session.close()
                return exc
            await session.close()
            return None

        exc = run(scenario())
        assert exc is not None
        assert str(exc) == "voice recognition is unavailable"


class TestMetrics:
    def test_metrics_are_numeric_stage_durations_only(self):
        async def scenario():
            recorder = Recorder()
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await wait_until(lambda: len(recorder.events) >= 1)
            await session.finish()
            await session.close()
            return session.metrics

        metrics = run(scenario())
        assert set(metrics) <= STAGE_METRICS
        assert set(metrics) == STAGE_METRICS  # the full flow measures every stage
        for name, value in metrics.items():
            assert isinstance(value, (int, float)), name
            assert not isinstance(value, bool), name
            assert value >= 0, name

    def test_connect_ms_is_measured_at_start(self):
        async def scenario():
            transport = FakeTransport()
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), Recorder())
            immediate = session.metrics
            await session.close()
            return immediate

        assert "connect_ms" in run(scenario())


class TestWhisperFallback:
    def test_whisper_refuses_and_never_substitutes(self):
        async def scenario():
            recorder = Recorder()
            whisper = WhisperSTTAdapter(transport=object(), config={"url": "x"})
            try:
                await whisper.start(AudioFormat(), recorder)
            except VoiceError as exc:
                return exc
            return None

        exc = run(scenario())
        assert exc is not None
        assert str(exc) == "whisper fallback is not available"

    def test_deepgram_failure_never_routes_to_a_fallback(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(fail_sends_after=0)
            transport = FakeTransport(connection)
            adapter = make_adapter(transport)
            session = await adapter.start(AudioFormat(), recorder)
            try:
                await session.feed(b"\x00\x00")
            except VoiceError as exc:
                await session.close()
                return exc
            await session.close()
            return None

        exc = run(scenario())
        assert exc is not None
        assert str(exc) == "speech connection is not available"
        assert "whisper" not in str(exc).lower()

    def test_whisper_validates_arguments_before_refusing(self):
        async def scenario(fmt, callback):
            await WhisperSTTAdapter().start(fmt, callback)

        with pytest.raises(VoiceError):
            run(scenario(AudioFormat(sample_rate=8000), Recorder()))
        with pytest.raises(VoiceError):
            run(scenario(AudioFormat(), lambda event: None))
