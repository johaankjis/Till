"""Loopback live-socket tests for the Deepgram adapter (M3, OpenCode).

These are the only tests that run the real ``DeepgramWebSocketTransport``
over the pinned ``websockets`` library: a local mock server on 127.0.0.1
speaks the documented ``/v1/listen`` protocol. No external service is
contacted, no real credential exists, and the test key never leaves the
loopback Authorization header. Loopback use requires the transport's
explicit ``require_secure=False`` (live endpoints must stay wss://).
"""

from __future__ import annotations

import asyncio
import json
from time import monotonic
from urllib.parse import parse_qs, urlsplit

import websockets
from websockets.datastructures import Headers
from websockets.http11 import Response

from app.stt import DeepgramSTTAdapter, DeepgramWebSocketTransport
from app.voice_contracts import AudioFormat, TranscriptEvent, VoiceError

API_KEY = "k-test-never-a-live-credential"
SILENCE = b"\x00\x00" * 1600  # 3200 bytes = 100 ms of s16le 16 kHz mono


def run(coro):
    """Run a coroutine to completion (no pytest-asyncio in the lock file)."""
    return asyncio.run(coro)


async def wait_until(predicate, timeout: float = 3.0, step: float = 0.002):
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
        "channel": {"alternatives": [{"transcript": text, "confidence": 1.0, "words": []}]},
    }
    if from_finalize:
        message["from_finalize"] = True
    return json.dumps(message)


METADATA_MESSAGE = json.dumps({
    "type": "Metadata", "transaction_key": "deprecated", "request_id": "r",
    "sha256": "s", "created": "c", "duration": 0.0, "channels": 1,
})


class LoopbackDeepgram:
    """Minimal local /v1/listen mock: handshake checks, scripted results."""

    def __init__(self, *, reject_auth=False, terminate_after_frames=None):
        self.reject_auth = reject_auth
        self.terminate_after_frames = terminate_after_frames
        self.handshakes: list[dict] = []
        self.connections: list[dict] = []
        self._server = None
        self.port = None

    def process_request(self, connection, request):
        parts = urlsplit(request.path)
        auth = request.headers.get("Authorization", "")
        self.handshakes.append({
            "path": parts.path,
            "query": {key: values[0] for key, values in parse_qs(parts.query).items()},
            "authorization": auth,
        })
        if parts.path != "/v1/listen":
            return Response(404, "Not Found", Headers(), b"")
        if self.reject_auth:
            # Mirrors the documented 401 rejection shape; the client must
            # never echo the status or these headers back to a seller.
            return Response(
                401, "Unauthorized",
                Headers([("dg-error", "INVALID_AUTH: bad token")]),
                b"denied",
            )
        return None

    async def handler(self, conn):
        record = {"binary": 0, "bytes": 0, "controls": [], "closed_code": None}
        self.connections.append(record)
        try:
            async for message in conn:
                if isinstance(message, bytes):
                    record["binary"] += 1
                    record["bytes"] += len(message)
                    if self.terminate_after_frames is not None \
                            and record["binary"] >= self.terminate_after_frames:
                        await conn.close(1011, "NET-0001 (mock)")
                        return
                    if record["binary"] == 1:
                        await conn.send(results_message("interim words", final=False))
                else:
                    control = json.loads(message)
                    record["controls"].append(control)
                    kind = control.get("type")
                    if kind == "Finalize":
                        await conn.send(results_message(
                            "final words", final=True, speech_final=True, from_finalize=True
                        ))
                    elif kind == "CloseStream":
                        await conn.send(METADATA_MESSAGE)
                        await conn.close(1000, "CloseStream")
        except websockets.ConnectionClosed as exc:
            record["closed_code"] = exc.code

    async def __aenter__(self):
        self._server = await websockets.serve(
            self.handler, "127.0.0.1", 0, process_request=self.process_request
        )
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exception):
        self._server.close()
        await self._server.wait_closed()

    def endpoint(self):
        return f"ws://127.0.0.1:{self.port}/v1/listen"

    def make_adapter(self, **overrides):
        kwargs = dict(
            endpoint=self.endpoint(),
            transport=DeepgramWebSocketTransport(require_secure=False),
            keepalive_interval_s=9.9,
            connect_timeout_s=2.0,
            send_timeout_s=2.0,
            finalize_timeout_s=1.0,
            close_timeout_s=1.0,
        )
        kwargs.update(overrides)
        return DeepgramSTTAdapter(API_KEY, **kwargs)


class Recorder:
    def __init__(self):
        self.events: list[TranscriptEvent] = []

    async def __call__(self, event: TranscriptEvent):
        self.events.append(event)


class TestLoopbackStreaming:
    def test_full_documented_flow_over_real_websockets(self):
        async def scenario():
            recorder = Recorder()
            async with LoopbackDeepgram() as server:
                adapter = server.make_adapter()
                session = await adapter.start(AudioFormat(), recorder)
                await session.feed(SILENCE)
                await session.feed(SILENCE)
                await wait_until(lambda: len(recorder.events) >= 1)
                await session.finish()
                await wait_until(lambda: len(recorder.events) >= 2)
                await session.close()
                return recorder, server, session.metrics

        recorder, server, metrics = run(scenario())
        # Events: interim partial then the Finalize flush, live (not simulated).
        assert [(e.text, e.final, e.speech_final, e.simulation) for e in recorder.events] == [
            ("interim words", False, False, False),
            ("final words", True, True, False),
        ]
        # The handshake carried the documented raw-audio query and the
        # constructor-injected key only in the Authorization header.
        handshake = server.handshakes[0]
        assert handshake["path"] == "/v1/listen"
        assert handshake["query"] == {
            "model": "nova-3",
            "language": "en-US",
            "encoding": "linear16",
            "sample_rate": "16000",
            "channels": "1",
            "interim_results": "true",
            "mip_opt_out": "true",
        }
        assert handshake["authorization"] == f"Token {API_KEY}"
        # The server observed the documented binary + control frames.
        connection = server.connections[0]
        assert connection["binary"] == 2
        assert connection["bytes"] == 2 * len(SILENCE)
        assert {"type": "Finalize"} in connection["controls"]
        assert {"type": "CloseStream"} in connection["controls"]
        assert set(metrics) <= {
            "connect_ms", "first_feed_ms", "first_partial_ms", "first_final_ms",
            "finalize_ms", "close_ms", "total_ms",
        }
        assert all(isinstance(value, float) and value >= 0 for value in metrics.values())

    def test_handshake_rejection_is_a_static_safe_error(self):
        async def scenario():
            recorder = Recorder()
            async with LoopbackDeepgram(reject_auth=True) as server:
                adapter = server.make_adapter()
                try:
                    await adapter.start(AudioFormat(), recorder)
                except VoiceError as exc:
                    return exc, server
                return None, server

        exc, server = run(scenario())
        assert exc is not None
        assert str(exc) == "could not open the speech connection"
        assert exc.__cause__ is None
        # No HTTP status, provider header or key fragment is echoed.
        assert "401" not in str(exc)
        assert "INVALID_AUTH" not in str(exc)
        assert API_KEY not in str(exc)
        assert len(server.handshakes) == 1

    def test_server_termination_while_listening_fails_closed(self):
        async def scenario():
            recorder = Recorder()
            async with LoopbackDeepgram(terminate_after_frames=1) as server:
                adapter = server.make_adapter()
                session = await adapter.start(AudioFormat(), recorder)
                await session.feed(SILENCE)
                await wait_until(lambda: session._failure is not None)
                errors = []
                try:
                    await session.feed(SILENCE)
                except VoiceError as exc:
                    errors.append(str(exc))
                try:
                    await session.finish()
                except VoiceError as exc:
                    errors.append(str(exc))
                await session.close()
                return errors

        errors = run(scenario())
        assert errors == ["voice recognition is unavailable"] * 2
        # The close code/reason (1011, NET-0001) never reaches the seller.
        assert "1011" not in " ".join(errors)
        assert "NET" not in " ".join(errors)

    def test_keepalive_text_frames_reach_the_server(self):
        async def scenario():
            recorder = Recorder()
            async with LoopbackDeepgram() as server:
                adapter = server.make_adapter(keepalive_interval_s=0.05)
                session = await adapter.start(AudioFormat(), recorder)
                await wait_until(lambda: server.connections
                                 and sum(1 for c in server.connections[0]["controls"]
                                         if c.get("type") == "KeepAlive") >= 2)
                controls = list(server.connections[0]["controls"])
                await session.close()
                return controls

        controls = run(scenario())
        keepalives = [c for c in controls if c.get("type") == "KeepAlive"]
        assert len(keepalives) >= 2

    def test_close_without_finish_still_releases_the_socket(self):
        async def scenario():
            recorder = Recorder()
            async with LoopbackDeepgram() as server:
                adapter = server.make_adapter()
                session = await adapter.start(AudioFormat(), recorder)
                await session.feed(SILENCE)
                await session.close()
                controls = list(server.connections[0]["controls"])
                # A second close is a no-op.
                await session.close()
                return controls, session.metrics

        controls, metrics = run(scenario())
        assert {"type": "CloseStream"} in controls
        assert metrics["close_ms"] >= 0
        assert metrics["total_ms"] >= 0
