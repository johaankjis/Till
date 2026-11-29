"""Till voice STT adapters: deterministic offline simulation and a bounded
Deepgram streaming client.

Contract: docs/17-milestone-3-contracts.md (STT module section) and
docs/06-voice-pipeline.md. Handoff notes for the manager (reported; no shared
types were changed):

* :class:`OfflineSTTAdapter` performs NO recognition. It replays one explicit
  transcript: a deterministic partial on every valid ``feed`` and one final on
  ``finish`` (``simulation=True``), including when no audio was fed at all.
  The manager constructs it per voice interaction with the session's
  ``simulation_text`` (docs/17). Its timings are offline instrumentation only.
* :class:`DeepgramSTTAdapter` implements the documented ``/v1/listen``
  streaming protocol directly over the pinned ``websockets`` library (no SDK):
  binary audio frames, TEXT control frames ``KeepAlive``/``Finalize``/
  ``CloseStream``, ``Results``/``Metadata``/``Error`` handling and raw
  ``linear16`` query parameters derived only from the validated PCM format.
  No resampling, no retry/reconnect, no audio replay and no hidden model
  fallback. ``finish()`` sends ``Finalize`` and waits (bounded) for the flush
  before returning; ``close()`` sends ``CloseStream``, waits (bounded) for the
  server close, cancels all tasks and never starts new listening.
* Credentials: the API key is an explicit constructor argument only. It is
  never read from the environment, never logged, never included in any
  exception or metric, and reaches only the ``Authorization: Token`` header
  passed to the injected transport. No live call happens unless an authorized
  adapter is started; all tests inject mock transports or loopback servers.
  ``mip_opt_out=true`` is the default query parameter (Model Improvement
  Partnership Program opt-out; the service-side default is false).
* Bounds (docs/17): frames <= 64 000 bytes and even length, total
  <= 960 000 bytes (30 s of 16 kHz s16le mono), bounded connect/finalize/close
  and every single send, ``KeepAlive`` text frames every 3 s while listening.
  Provider failures, timeouts, malformed server messages and cancellations
  fail closed with safe ``VoiceError`` messages that carry no provider,
  credential or transcript detail.
* ``.metrics`` dicts contain numeric millisecond durations only (``connect_ms``,
  ``first_feed_ms``, ``first_partial_ms``, ``first_final_ms``, ``finalize_ms``,
  ``close_ms``, ``total_ms``); unmeasured stages are omitted. No text, keys or
  audio ever enters metrics.
* :class:`WhisperSTTAdapter` is an explicit refusal point: docs/06 allows a
  buffered Whisper fallback only after explicit configuration and dependency
  validation, neither of which exists in this repository. It reports
  unavailable and never substitutes for Deepgram.

Primary sources, retrieved 2026-11-22 (source-inspected; nothing here was
live-tested; the M1 probe in probes/stt remains unchanged and authoritative
for its own scope):

* listen.v1 AsyncAPI (endpoint ``wss://api.deepgram.com/v1/listen``, client
  messages Media/Finalize/CloseStream/KeepAlive, server messages
  Results/Metadata/UtteranceEnd/SpeechStarted/Error, query defaults, model
  enum): https://developers.deepgram.com/reference/speech-to-text/listen-streaming
* KeepAlive must be a text frame sent every 3-5 s; 10 s without audio or
  KeepAlive closes the connection: https://developers.deepgram.com/docs/audio-keep-alive
* Finalize flushes buffered audio; the acknowledgement may carry
  ``from_finalize: true`` (not guaranteed):
  https://developers.deepgram.com/docs/finalize
* CloseStream makes the server finish, answer final results plus a summary
  Metadata object and then terminate the connection:
  https://developers.deepgram.com/docs/close-stream
* ``mip_opt_out=true`` excludes a request from model improvement and
  opted-out data is retained only to process the request:
  https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import re
from time import monotonic
from urllib.parse import urlencode

import websockets

from app.voice_contracts import (
    MAX_AUDIO_BYTES,
    MAX_AUDIO_FRAME_BYTES,
    TranscriptEvent,
    VoiceError,
)

#: Documented live streaming endpoint (AsyncAPI listen.v1 server URL).
DEEPGRAM_LISTEN_URL = "wss://api.deepgram.com/v1/listen"

#: Documented /v1/listen model identifiers (AsyncAPI ListenV1Model enum,
#: retrieved 2026-11-22). Model selection is explicit; nothing else is sent.
DEEPGRAM_MODELS = frozenset(
    {
        "nova-3", "nova-3-general", "nova-3-medical",
        "nova-2", "nova-2-general", "nova-2-meeting", "nova-2-finance",
        "nova-2-conversationalai", "nova-2-voicemail", "nova-2-video",
        "nova-2-medical", "nova-2-drivethru", "nova-2-automotive",
        "nova", "nova-general", "nova-phonecall", "nova-medical",
        "enhanced", "enhanced-general", "enhanced-meeting",
        "enhanced-phonecall", "enhanced-finance",
        "base", "meeting", "phonecall", "finance", "conversationalai",
        "voicemail", "video", "custom",
    }
)

#: s16le 16 kHz mono is 32 000 bytes/second: the 960 000-byte total bound is
#: exactly the 30-second capture bound from docs/17.
_BYTES_PER_SAMPLE = 2

_LANGUAGE = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*")
_ENDPOINT = re.compile(r"wss?://[^\s]+$")

#: KeepAlive cadence window from the audio-keep-alive doc: every 3-5 s
#: prevents the 10-second NET-0001 idle close.
_MIN_KEEPALIVE_S = 0.05
_MAX_KEEPALIVE_S = 10.0

# Static, seller-safe error messages. Provider/credential detail never enters
# these strings (no status codes, headers, URLs, close reasons, transcripts).
_MSG_FORMAT_REQUIRED = "audio format is required"
_MSG_FORMAT_UNSUPPORTED = "audio format is not supported"
_MSG_CALLBACK_ASYNC = "event callback must be an async function"
_MSG_CLOSED = "voice session is closed"
_MSG_NOT_LISTENING = "voice session is not listening"
_MSG_UNAVAILABLE = "voice recognition is unavailable"
_MSG_CONNECT_FAILED = "could not open the speech connection"
_MSG_SEND_FAILED = "speech connection is not available"
_MSG_NOT_BYTES = "audio frame must be bytes"
_MSG_EMPTY = "audio frame must not be empty"
_MSG_UNALIGNED = "audio frame must contain whole samples"
_MSG_FRAME_TOO_BIG = "audio frame exceeds the per-frame limit"
_MSG_TOTAL_TOO_BIG = "audio exceeds the total capture limit"
_MSG_WHISPER_UNAVAILABLE = "whisper fallback is not available"


#: Keyterm prompting bounds (Nova-3 ``keyterm``; Deepgram caps keyterms at 500 tokens per
#: request). Conservative: plain lowercase ASCII words and spaces only, at most 50 terms of at
#: most 40 characters and at most 400 characters in total, so even one token per character
#: stays under the provider limit.
MAX_KEYTERMS = 50
MAX_KEYTERM_CHARS = 40
MAX_KEYTERM_TOTAL_CHARS = 400
_KEYTERM = re.compile(r"[a-z0-9]+(?: [a-z0-9]+)*")
ASSET_KEYTERMS = ("gram", "grams")


def validate_keyterms(keyterms) -> tuple[str, ...]:
    """Validate explicit keyterms; raise a fixed VoiceError (never echoing a term)."""
    if not isinstance(keyterms, (list, tuple)) or len(keyterms) > MAX_KEYTERMS:
        raise VoiceError("keyterms must be a bounded list")
    total = 0
    for term in keyterms:
        if not isinstance(term, str) or not 0 < len(term) <= MAX_KEYTERM_CHARS \
                or not _KEYTERM.fullmatch(term):
            raise VoiceError("keyterms must be plain lowercase words")
        total += len(term)
    if total > MAX_KEYTERM_TOTAL_CHARS or len(set(keyterms)) != len(keyterms):
        raise VoiceError("keyterms exceed the supported bound")
    return tuple(keyterms)


def roster_keyterms(usernames) -> tuple[str, ...]:
    """Recognition hints from a seller roster: ``gram``/``grams`` plus username parts.

    Usernames are split on ``_``; digit-only and one-character parts are skipped and
    duplicates removed. Terms beyond the bounds are dropped (never truncated mid-word).
    """
    terms: list[str] = list(ASSET_KEYTERMS)
    total = sum(len(t) for t in terms)
    for name in usernames if isinstance(usernames, (list, tuple)) else ():
        if not isinstance(name, str):
            continue
        for part in name.lower().split("_"):
            if len(part) < 2 or part.isdigit() or len(part) > MAX_KEYTERM_CHARS \
                    or not _KEYTERM.fullmatch(part) or part in terms:
                continue
            if len(terms) >= MAX_KEYTERMS or total + len(part) > MAX_KEYTERM_TOTAL_CHARS:
                return validate_keyterms(terms)
            terms.append(part)
            total += len(part)
    return validate_keyterms(terms)


class _MalformedResults(Exception):
    """Internal: a server Results frame deviates from the listen.v1 schema.

    Never crosses the API: the session fails closed with a safe static
    VoiceError on the next operation instead.
    """


def _validate_audio_format(audio_format) -> None:
    """Require the exact verified PCM format (s16le, 16 kHz, mono, 16-bit)."""
    validate = getattr(audio_format, "validate", None)
    if not callable(validate):
        raise VoiceError(_MSG_FORMAT_REQUIRED)
    try:
        validate()
    except VoiceError:
        raise
    except Exception:
        raise VoiceError(_MSG_FORMAT_UNSUPPORTED) from None


def _validate_on_event(on_event) -> None:
    """Require an async callback accepting one TranscriptEvent."""
    if not callable(on_event):
        raise VoiceError(_MSG_CALLBACK_ASYNC)
    target = on_event if asyncio.iscoroutinefunction(on_event) else getattr(on_event, "__call__", None)
    if not asyncio.iscoroutinefunction(target):
        raise VoiceError(_MSG_CALLBACK_ASYNC)


def _validate_pcm_frame(pcm, *, max_frame_bytes: int, max_total_bytes: int,
                        total_bytes: int) -> int:
    """Validate one PCM frame for the exact format; return its byte length."""
    if not isinstance(pcm, bytes):
        raise VoiceError(_MSG_NOT_BYTES)
    if not pcm:
        raise VoiceError(_MSG_EMPTY)
    if len(pcm) % _BYTES_PER_SAMPLE != 0:
        raise VoiceError(_MSG_UNALIGNED)
    if len(pcm) > max_frame_bytes:
        raise VoiceError(_MSG_FRAME_TOO_BIG)
    if total_bytes + len(pcm) > max_total_bytes:
        raise VoiceError(_MSG_TOTAL_TOO_BIG)
    return len(pcm)


def _positive_number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise VoiceError(f"{name} must be a positive number")
    return float(value)


def _positive_int(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise VoiceError(f"{name} must be a positive integer")
    return int(value)


class OfflineSTTAdapter:
    """Deterministic text-simulation adapter: no recognition, no I/O.

    Events are exact replays of the constructor transcript: one partial
    (``simulation=True``, ``final=False``) per valid :meth:`feed` and one
    final (``simulation=True``, ``speech_final=True``) on :meth:`finish`,
    even when no audio was fed. The transcript is explicit simulation text
    supplied by the manager; nothing here implies recognition of the fed
    audio, and timings are offline instrumentation only.
    """

    simulation = True

    def __init__(self, transcript: str = "Twelve gram to at Alex", *,
                 max_frame_bytes: int = MAX_AUDIO_FRAME_BYTES,
                 max_total_bytes: int = MAX_AUDIO_BYTES,
                 clock=None) -> None:
        if not isinstance(transcript, str):
            raise VoiceError("simulation transcript must be a string")
        if len(transcript) > 500:
            raise VoiceError("simulation transcript exceeds the transcript limit")
        self._transcript = transcript
        self._max_frame_bytes = _positive_int(max_frame_bytes, "max frame bytes")
        self._max_total_bytes = _positive_int(max_total_bytes, "total capture bytes")
        if self._max_total_bytes < self._max_frame_bytes:
            raise VoiceError("total capture bytes must allow one full frame")
        self._clock = monotonic if clock is None else clock
        if not callable(self._clock):
            raise VoiceError("clock must be callable")

    async def start(self, audio_format, on_event) -> "OfflineSTTSession":
        """Validate the PCM format and callback, then return a new session."""
        _validate_audio_format(audio_format)
        _validate_on_event(on_event)
        return OfflineSTTSession(
            self._transcript,
            on_event=on_event,
            max_frame_bytes=self._max_frame_bytes,
            max_total_bytes=self._max_total_bytes,
            clock=self._clock,
        )


class OfflineSTTSession:
    """Session state machine for the offline simulation adapter."""

    simulation = True

    def __init__(self, transcript, *, on_event, max_frame_bytes, max_total_bytes,
                 clock) -> None:
        self._transcript = transcript
        self._on_event = on_event
        self._max_frame_bytes = max_frame_bytes
        self._max_total_bytes = max_total_bytes
        self._clock = clock
        self._state = "listening"
        self._total_bytes = 0
        self._started_ms = clock()
        self._metrics: dict[str, float] = {}

    @property
    def metrics(self) -> dict:
        """Numeric millisecond stage durations only (instrumentation)."""
        return dict(self._metrics)

    async def feed(self, pcm: bytes) -> None:
        """Validate one PCM frame, then emit the deterministic partial."""
        self._require_listening()
        size = _validate_pcm_frame(
            pcm,
            max_frame_bytes=self._max_frame_bytes,
            max_total_bytes=self._max_total_bytes,
            total_bytes=self._total_bytes,
        )
        self._total_bytes += size
        self._metrics.setdefault("first_feed_ms", self._clock() - self._started_ms)
        await self._on_event(TranscriptEvent(self._transcript, False, False, True))
        self._metrics.setdefault("first_partial_ms", self._clock() - self._started_ms)

    async def finish(self) -> None:
        """Emit the final simulated transcript; works with zero audio fed."""
        self._require_listening()
        started = self._clock()
        await self._on_event(TranscriptEvent(self._transcript, True, True, True))
        self._metrics["first_final_ms"] = self._clock() - self._started_ms
        self._metrics["finalize_ms"] = self._clock() - started
        self._state = "finished"

    async def close(self) -> None:
        """Idempotent no-op cleanup; a closed session never listens again."""
        if self._state == "closed":
            return
        started = self._clock()
        self._state = "closed"
        self._metrics["close_ms"] = self._clock() - started
        self._metrics["total_ms"] = self._clock() - self._started_ms

    def _require_listening(self) -> None:
        if self._state == "closed":
            raise VoiceError(_MSG_CLOSED)
        if self._state != "listening":
            raise VoiceError(_MSG_NOT_LISTENING)


class DeepgramWebSocketTransport:
    """Real transport over the pinned ``websockets`` library.

    For future authorized live use only; no adapter constructed by this module
    contacts any service until an explicitly keyed adapter is started, and no
    credential passes through this class (the adapter supplies the
    ``Authorization`` header per ``open`` call). Refuses non-wss endpoints
    unless ``require_secure=False`` is passed explicitly, which exists for
    loopback mock tests against ``ws://127.0.0.1`` only.
    """

    simulation = False

    def __init__(self, *, require_secure: bool = True, open_timeout_s: float = 10.0,
                 close_timeout_s: float = 5.0, max_message_bytes: int = 1_048_576) -> None:
        if not isinstance(require_secure, bool):
            raise VoiceError("require_secure must be a boolean")
        self._require_secure = require_secure
        self._open_timeout = _positive_number(open_timeout_s, "open timeout")
        self._close_timeout = _positive_number(close_timeout_s, "close timeout")
        self._max_message_bytes = _positive_int(max_message_bytes, "max message bytes")

    async def open(self, url: str, headers) -> object:
        """Open one client connection; failures never leak details."""
        if not isinstance(url, str) or not _ENDPOINT.match(url):
            raise VoiceError("endpoint must be a ws(s) URL")
        if self._require_secure and not url.startswith("wss://"):
            raise VoiceError("endpoint must be wss for live speech connections")
        if isinstance(headers, dict):
            header_items = list(headers.items())
        else:
            header_items = list(headers)
        connection = await websockets.connect(
            url,
            additional_headers=header_items,
            open_timeout=self._open_timeout,
            close_timeout=self._close_timeout,
            ping_interval=20.0,
            ping_timeout=20.0,
            max_size=self._max_message_bytes,
        )
        return connection


class DeepgramSTTAdapter:
    """Bounded Deepgram ``/v1/listen`` streaming adapter (no SDK, no retries).

    The API key is an explicit constructor argument only: it is never read
    from the environment, never logged and never placed in an exception or
    metric. The query string is derived from the validated exact PCM format
    (s16le 16 kHz mono -> raw ``linear16``) plus explicit documented options;
    there is no resampling, no reconnect and no hidden fallback model.
    """

    simulation = False

    def __init__(self, api_key, *, model: str = "nova-3", language: str = "en-US",
                 endpoint: str = DEEPGRAM_LISTEN_URL, interim_results: bool = True,
                 endpointing_ms: int | None = None, mip_opt_out: bool = True,
                 keyterms=(), numerals: bool = False,
                 keepalive_interval_s: float = 3.0,
                 connect_timeout_s: float = 10.0, send_timeout_s: float = 5.0,
                 finalize_timeout_s: float = 3.0, close_timeout_s: float = 2.0,
                 max_frame_bytes: int = MAX_AUDIO_FRAME_BYTES,
                 max_total_bytes: int = MAX_AUDIO_BYTES,
                 transport=None, clock=None) -> None:
        if not isinstance(api_key, str) or not api_key:
            raise VoiceError("stt api key must be a non-empty string")
        if not isinstance(model, str) or model not in DEEPGRAM_MODELS:
            raise VoiceError("stt model is not supported")
        if not isinstance(language, str) or len(language) > 35 \
                or not _LANGUAGE.fullmatch(language):
            raise VoiceError("stt language is invalid")
        if not isinstance(endpoint, str) or not _ENDPOINT.match(endpoint):
            raise VoiceError("endpoint must be a ws(s) URL")
        if not isinstance(interim_results, bool):
            raise VoiceError("interim_results must be a boolean")
        if endpointing_ms is not None:
            endpointing_ms = _positive_int(endpointing_ms, "endpointing_ms")
            if endpointing_ms > 10_000:
                raise VoiceError("endpointing_ms exceeds the supported bound")
        if not isinstance(mip_opt_out, bool):
            raise VoiceError("mip_opt_out must be a boolean")
        keyterms = validate_keyterms(keyterms)
        if not isinstance(numerals, bool):
            raise VoiceError("numerals must be a boolean")
        keepalive_interval_s = _positive_number(keepalive_interval_s, "keepalive interval")
        if not (_MIN_KEEPALIVE_S <= keepalive_interval_s < _MAX_KEEPALIVE_S):
            raise VoiceError("keepalive interval must stay inside the 3-5 second guidance")
        max_frame_bytes = _positive_int(max_frame_bytes, "max frame bytes")
        max_total_bytes = _positive_int(max_total_bytes, "total capture bytes")
        if max_total_bytes < max_frame_bytes:
            raise VoiceError("total capture bytes must allow one full frame")
        self._api_key = api_key
        self._model = model
        self._language = language
        self._endpoint = endpoint
        self._interim_results = interim_results
        self._endpointing_ms = endpointing_ms
        self._mip_opt_out = mip_opt_out
        self._keyterms = keyterms
        self._numerals = numerals
        self._keepalive_interval_s = keepalive_interval_s
        self._connect_timeout_s = _positive_number(connect_timeout_s, "connect timeout")
        self._send_timeout_s = _positive_number(send_timeout_s, "send timeout")
        self._finalize_timeout_s = _positive_number(finalize_timeout_s, "finalize timeout")
        self._close_timeout_s = _positive_number(close_timeout_s, "close timeout")
        self._max_frame_bytes = max_frame_bytes
        self._max_total_bytes = max_total_bytes
        self._clock = monotonic if clock is None else clock
        if not callable(self._clock):
            raise VoiceError("clock must be callable")
        if transport is None:
            transport = DeepgramWebSocketTransport()
        self._transport = transport

    async def start(self, audio_format, on_event) -> "DeepgramSTTSession":
        """Open a bounded connection and return a listening session."""
        _validate_audio_format(audio_format)
        _validate_on_event(on_event)
        url = self._listen_url(audio_format)
        headers = [("Authorization", f"Token {self._api_key}")]
        started = self._clock()
        try:
            connection = await asyncio.wait_for(
                self._transport.open(url, headers), self._connect_timeout_s
            )
        except asyncio.CancelledError:
            raise
        except VoiceError:
            raise
        except Exception:
            # No status code, header, URL or credential detail is chained out.
            raise VoiceError(_MSG_CONNECT_FAILED) from None
        session = DeepgramSTTSession(
            connection,
            on_event=on_event,
            keepalive_interval_s=self._keepalive_interval_s,
            send_timeout_s=self._send_timeout_s,
            finalize_timeout_s=self._finalize_timeout_s,
            close_timeout_s=self._close_timeout_s,
            max_frame_bytes=self._max_frame_bytes,
            max_total_bytes=self._max_total_bytes,
            started_ms=started,
            clock=self._clock,
        )
        session._metrics["connect_ms"] = self._clock() - started
        return session

    def _listen_url(self, audio_format) -> str:
        """Build the raw-audio query from the validated format only.

        Raw (headerless) audio requires ``encoding`` and ``sample_rate``
        together (M1 probe finding F2/AsyncAPI); every parameter is
        documented in listen.v1 and nothing user-supplied can extend it.
        """
        query = {
            "model": self._model,
            "language": self._language,
            "encoding": "linear16",
            "sample_rate": str(audio_format.sample_rate),
            "channels": str(audio_format.channels),
            "interim_results": "true" if self._interim_results else "false",
            "mip_opt_out": "true" if self._mip_opt_out else "false",
        }
        if self._endpointing_ms is not None:
            query["endpointing"] = str(self._endpointing_ms)
        if self._numerals:
            query["numerals"] = "true"
        # Repeated ``keyterm`` parameters (validated, bounded, seller-roster derived).
        pairs = list(query.items()) + [("keyterm", term) for term in self._keyterms]
        return f"{self._endpoint}?{urlencode(pairs)}"


class DeepgramSTTSession:
    """One bounded live transcription session.

    Lifecycle: ``listening`` -> (``finish``) ``finished`` -> (``close``)
    ``closed``; ``close`` is allowed from any state, is idempotent and never
    starts new listening. Every provider/transport failure marks the session
    failed: later ``feed``/``finish`` raise a safe :class:`VoiceError` and no
    transcript is implied (silent or unknown audio cannot authorize a
    charge). Cancellation is never swallowed.
    """

    simulation = False

    def __init__(self, connection, *, on_event, keepalive_interval_s, send_timeout_s,
                 finalize_timeout_s, close_timeout_s, max_frame_bytes,
                 max_total_bytes, started_ms, clock) -> None:
        self._conn = connection
        self._on_event = on_event
        self._keepalive_interval_s = keepalive_interval_s
        self._send_timeout_s = send_timeout_s
        self._finalize_timeout_s = finalize_timeout_s
        self._close_timeout_s = close_timeout_s
        self._max_frame_bytes = max_frame_bytes
        self._max_total_bytes = max_total_bytes
        self._started_ms = started_ms
        self._clock = clock
        self._state = "listening"
        self._total_bytes = 0
        self._metrics: dict[str, float] = {}
        self._failure: str | None = None
        self._server_closed = False
        self._finalize_sent = False
        self._flushed = asyncio.Event()
        self._reader_done = asyncio.Event()
        self._keepalive_task = asyncio.create_task(self._keepalive_loop())
        self._reader_task = asyncio.create_task(self._read_loop())

    @property
    def metrics(self) -> dict:
        """Numeric millisecond stage durations only (unmeasured stages omitted)."""
        return dict(self._metrics)

    # -- Session API ---------------------------------------------------------

    async def feed(self, pcm: bytes) -> None:
        """Validate and send one PCM frame as a binary WebSocket message."""
        self._require_active()
        size = _validate_pcm_frame(
            pcm,
            max_frame_bytes=self._max_frame_bytes,
            max_total_bytes=self._max_total_bytes,
            total_bytes=self._total_bytes,
        )
        self._total_bytes += size
        if not await self._send(pcm):
            raise VoiceError(_MSG_SEND_FAILED)
        self._metrics.setdefault("first_feed_ms", self._clock() - self._started_ms)

    async def finish(self) -> None:
        """Flush final transcript events before returning (bounded wait)."""
        self._require_active()
        self._state = "finalizing"
        started = self._clock()
        self._finalize_sent = True
        self._cancel_task(self._keepalive_task)
        if not await self._send('{"type": "Finalize"}'):
            raise VoiceError(_MSG_SEND_FAILED)
        # A normal final result may predate a trailing spoken correction. Only
        # an explicit finalize acknowledgement confirms the captured tail was
        # processed. If the provider omits it, fail closed rather than proposing
        # a potentially truncated charge. Real acknowledgement behavior is a gate.
        try:
            await asyncio.wait_for(self._flushed.wait(), self._finalize_timeout_s)
        except asyncio.TimeoutError:
            self._fail("unconfirmed-flush")
        # The event stream is complete now: stop reading so no transcript
        # event is emitted after finish returns.
        await self._cancel_reader()
        self._state = "finished"
        self._metrics["finalize_ms"] = self._clock() - started
        if self._failure is not None:
            # Provider interruption during the flush: the transcript tail
            # may be lost, so nothing here may authorize a charge.
            raise VoiceError(_MSG_UNAVAILABLE)

    async def close(self) -> None:
        """Release resources: CloseStream, bounded server close, task cancel."""
        if self._state == "closed":
            return
        started = self._clock()
        self._state = "closing"
        self._cancel_task(self._keepalive_task)
        if not self._server_closed and self._failure is None:
            # Best-effort graceful shutdown; a dead transport is not an error.
            await self._send('{"type": "CloseStream"}')
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._reader_done.wait(), self._close_timeout_s)
        await self._cancel_reader()
        with suppress(Exception):
            await asyncio.wait_for(self._conn.close(), self._close_timeout_s)
        self._state = "closed"
        self._metrics["close_ms"] = self._clock() - started
        self._metrics["total_ms"] = self._clock() - self._started_ms

    # -- Internals -----------------------------------------------------------

    def _require_active(self) -> None:
        if self._state == "closed":
            raise VoiceError(_MSG_CLOSED)
        if self._failure is not None or self._server_closed:
            raise VoiceError(_MSG_UNAVAILABLE)
        if self._state != "listening":
            raise VoiceError(_MSG_NOT_LISTENING)

    async def _send(self, message) -> bool:
        """One bounded send; marks the session failed on transport errors."""
        try:
            await asyncio.wait_for(self._conn.send(message), self._send_timeout_s)
        except asyncio.CancelledError:
            raise
        except Exception:
            self._fail("send")
            return False
        return True

    def _fail(self, reason: str) -> None:
        """Mark the session failed with an internal-only reason token."""
        if self._failure is None:
            self._failure = reason
        self._settle()

    def _settle(self) -> None:
        """Wake any bounded waits after a terminal condition."""
        self._flushed.set()
        self._reader_done.set()

    def _cancel_task(self, task) -> None:
        if task is not None and not task.done():
            task.cancel()

    async def _cancel_reader(self) -> None:
        self._cancel_task(self._reader_task)
        task = self._reader_task
        if task is not None and not task.done():
            with suppress(asyncio.CancelledError, Exception):
                await task

    async def _keepalive_loop(self) -> None:
        """Send documented KeepAlive text frames on a fixed cadence."""
        try:
            while True:
                await asyncio.sleep(self._keepalive_interval_s)
                if self._state != "listening":
                    return
                try:
                    await asyncio.wait_for(
                        self._conn.send('{"type": "KeepAlive"}'), self._send_timeout_s
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self._fail("keepalive")
                    return
        except asyncio.CancelledError:
            raise

    async def _read_loop(self) -> None:
        """Deliver server messages until the transport closes or is cancelled."""
        try:
            while True:
                try:
                    message = await self._conn.recv()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # Any close or failure while we are still expecting events
                    # is terminal (we never initiate it except in close()).
                    if self._state not in ("closing", "closed"):
                        self._fail("closed")
                    else:
                        self._server_closed = True
                        self._settle()
                    return
                if not isinstance(message, str):
                    continue  # the /v1/listen protocol sends text frames only
                try:
                    parsed = json.loads(message)
                except ValueError:
                    self._fail("malformed")
                    return
                if not isinstance(parsed, dict):
                    self._fail("malformed")
                    return
                try:
                    await self._handle_message(parsed)
                except asyncio.CancelledError:
                    raise
                except _MalformedResults:
                    self._fail("malformed")
                    return
                except Exception:
                    self._fail("callback")
                    return
                if self._failure is not None:
                    # A failed session stops emitting transcript events at once.
                    return
        finally:
            self._reader_done.set()

    async def _handle_message(self, message: dict) -> None:
        kind = message.get("type")
        if kind == "Results":
            await self._handle_results(message)
        elif kind == "Error":
            # The stream reports it stays open after SchemaError, but this
            # client never sends malformed control frames; fail closed
            # without echoing any provider detail.
            self._fail("provider-error")
        # Metadata, UtteranceEnd, SpeechStarted and Configure replies are
        # not part of this adapter's feature set and are ignored safely.

    async def _handle_results(self, message: dict) -> None:
        transcript = self._extract_transcript(message)
        final = message.get("is_final") is True
        speech_final = message.get("speech_final") is True
        if transcript:
            await self._on_event(
                TranscriptEvent(transcript, final, speech_final, False)
            )
            stage = "first_final_ms" if final else "first_partial_ms"
            self._metrics.setdefault(stage, self._clock() - self._started_ms)
        # Signal AFTER the awaited callback so finish cannot cancel delivery of
        # the very final event that acknowledges the flush. Empty finals can ack.
        if self._finalize_sent and final and message.get("from_finalize") is True:
            self._flushed.set()

    @staticmethod
    def _extract_transcript(message: dict) -> str:
        """Return the first alternative's transcript or raise _MalformedResults."""
        channel = message.get("channel")
        if not isinstance(channel, dict):
            raise _MalformedResults("no channel")
        alternatives = channel.get("alternatives")
        if not isinstance(alternatives, list) or not alternatives:
            raise _MalformedResults("no alternatives")
        first = alternatives[0]
        if not isinstance(first, dict):
            raise _MalformedResults("alternative is not an object")
        transcript = first.get("transcript")
        if not isinstance(transcript, str):
            raise _MalformedResults("transcript is not a string")
        return transcript


class WhisperSTTAdapter:
    """Explicitly unavailable buffered Whisper fallback (docs/06, docs/17).

    A buffered Whisper fallback requires explicit configuration and
    dependency validation that do not exist in this repository, and no
    supported Whisper transport/config type has been verified. This adapter
    therefore always reports unavailable: it never transcribes, never
    substitutes for a failed Deepgram session and never touches credentials.
    """

    simulation = False

    def __init__(self, *, transport=None, config=None) -> None:
        # The arguments exist to make the required future explicit-injection
        # surface visible; nothing is validated as "supported" because no
        # supported implementation exists yet.
        self._transport = transport
        self._config = config

    async def start(self, audio_format, on_event) -> None:
        _validate_audio_format(audio_format)
        _validate_on_event(on_event)
        raise VoiceError(_MSG_WHISPER_UNAVAILABLE)
