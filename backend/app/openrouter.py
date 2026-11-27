"""M8B OpenRouter voice providers (docs/61 §1-§4): batch STT, text intent and audio intent.

Stacks (chosen once at kit start, never by the client):

* A/B -- :class:`OpenRouterTranscriptionAdapter` (``deepgram/nova-3`` or
  ``nvidia/parakeet-tdt-0.6b-v3``) buffers PCM and, at stop, uploads one 16 kHz mono 16-bit WAV to
  ``/api/v1/audio/transcriptions``; then :class:`OpenRouterIntentParser` classifies the transcript
  on ``/api/v1/chat/completions`` with a strict ``json_schema`` response format.
* C -- :class:`GeminiAudioIntent` (``google/gemini-3.6-flash``) uploads the WAV as an
  ``input_audio`` content part and returns a transcript *and* the intent fields in one strict JSON
  object. It is an STT adapter whose session, after ``finish``, carries ``intent_output``: the
  untrusted model object that :class:`app.voice.VoiceSession` re-validates exactly like a text
  intent (see docs/62 §2 for why this design).

Every request goes through one :class:`OpenRouterClient`:

* the key is an explicit constructor argument, sent only as ``Authorization: Bearer`` (plus
  ``Content-Type`` and an optional generic ``X-Title: Till voice kit``); it never appears in a body,
  ``repr``, exception, log or metric;
* one fixed client timeout, no retries, no redirects, no proxy/env discovery;
* HTTP 401/402/403/404/429/5xx, timeouts, transport failures and malformed bodies map to fixed
  seller-safe :class:`VoiceError` texts (no provider text is ever echoed);
* the worst case is reserved in the persistent spend ledger (:class:`app.voice_spend.SpendGuard`)
  *before* each request and settled from ``usage.cost`` afterwards; a response without
  ``usage.cost`` stays charged at its worst case.

Catalog prices are constants dated :data:`PRICES_AS_OF` (docs/61 §1); they bound reservations
only. Nothing here reads the environment or discovers credentials.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import struct
import time
from decimal import Decimal
from typing import Any, Awaitable, Callable

from .charge_parser import MSG_INTENT, USERNAME_RE, normalize_customers, refusal, validate_transcript
from .stt import (_MSG_CLOSED, _MSG_NOT_LISTENING, _validate_audio_format, _validate_on_event,
                  _validate_pcm_frame, validate_keyterms)
from .voice_contracts import MAX_AUDIO_BYTES, MAX_AUDIO_FRAME_BYTES, MAX_TRANSCRIPT_CHARS, TranscriptEvent, VoiceError
from .voice_intent import (AUDIO_INTENT_PROPERTIES, AUDIO_INTENT_SCHEMA, AUDIO_SYSTEM_PROMPT, INTENT_FIELDS,
                           INTENT_SCHEMA, INTENT_SYSTEM_PROMPT, MSG_INVALID, PATH_AUDIO_LLM, PATH_LLM, IntentResult,
                           check_intent_shape, local_precheck, proposal_result, validate_intent_output)
from .voice_spend import usd_to_nano

API_BASE = "https://openrouter.ai/api/v1"
TRANSCRIPTIONS_URL = API_BASE + "/audio/transcriptions"
CHAT_URL = API_BASE + "/chat/completions"

NOVA3 = "deepgram/nova-3"
PARAKEET = "nvidia/parakeet-tdt-0.6b-v3"
HAIKU = "anthropic/claude-haiku-5.5"
FLASH_LITE = "google/gemini-3.5-flash-lite"
GEMINI_AUDIO = "google/gemini-3.6-flash"
STT_MODELS = (NOVA3, PARAKEET)
INTENT_MODELS = (HAIKU, FLASH_LITE)
DEFAULT_INTENT_MODEL = HAIKU

#: Catalog prices (docs/61 §1, OpenRouter ``GET /api/v1/models``), as of this date. Reservations only.
PRICES_AS_OF = "2026-11-27"
#: nano-USD per audio second. Parakeet uses its most expensive provider (Together, $0.000025/s).
STT_NANO_PER_SECOND = {NOVA3: Decimal("71666.7"), PARAKEET: Decimal("25000")}
#: nano-USD per token (input, output); $X per M tokens == X * 1000 nano-USD per token.
CHAT_NANO_PER_TOKEN = {HAIKU: (Decimal(100), Decimal(500)), FLASH_LITE: (Decimal(300), Decimal(2500)),
                       GEMINI_AUDIO: (Decimal(750), Decimal(3750))}
#: Gemini documents 32 audio tokens per second; reserve twice that (unverified for 3.6 Flash).
AUDIO_TOKENS_PER_SECOND_WORST = 64
#: Server-side additions (schema, chat template) on top of the request bytes (bytes >= tokens).
INPUT_OVERHEAD_TOKENS = 512
#: Lowest documented reasoning setting per model (docs/62): Gemini 3 maps ``reasoning.effort`` to
#: ``thinkingLevel`` and has no "off"; ``minimal`` is its lowest level. Haiku gets no reasoning field.
REASONING = {HAIKU: None, FLASH_LITE: {"effort": "minimal"}, GEMINI_AUDIO: {"effort": "minimal"}}
MAX_TOKENS = {HAIKU: 256, FLASH_LITE: 512, GEMINI_AUDIO: 1024}
#: Reasoning tokens are billed as output; most providers count them against max_tokens. Margin for
#: providers that do not.
REASONING_MARGIN_TOKENS = 1024

DEFAULT_TIMEOUT_S = 7.0  # fixed; below VoiceConnection's 8 s stage bounds, no retries
MAX_RESPONSE_BYTES = 262_144
SPEECH_THRESHOLD = 300  # same as VoiceConnection's silence detector
SAMPLE_RATE = 16000
BYTES_PER_SECOND = SAMPLE_RATE * 2
TITLE = "Till voice kit"

MSG_UNAVAILABLE = "Voice provider unavailable"
MSG_TIMEOUT = "Voice provider timed out"
MSG_BUSY = "Voice provider is busy; try again"
MSG_KEY = "Voice provider rejected the key"
MSG_CREDIT = "Voice provider credit exhausted"
MSG_FORBIDDEN = "Voice provider refused the request"
MSG_MODEL = "Voice model unavailable"
MSG_REJECTED = "Voice provider rejected the request"
MSG_BUDGET = "Voice provider ran out of output budget"
STATUS_MESSAGES = {400: MSG_REJECTED, 401: MSG_KEY, 402: MSG_CREDIT, 403: MSG_FORBIDDEN, 404: MSG_MODEL,
                   408: MSG_TIMEOUT, 413: MSG_REJECTED, 422: MSG_REJECTED, 429: MSG_BUSY}

# transport(url, headers, body, timeout_seconds) -> (status_code, response_body_bytes)
Transport = Callable[[str, dict, bytes, float], Awaitable[tuple[int, bytes]]]


def status_message(status: int) -> str:
    return STATUS_MESSAGES.get(status, MSG_UNAVAILABLE)


# --------------------------------------------------------------------------- transport

class HttpxTransport:
    """One shared async HTTPS client (keep-alive across a run); httpx is a locked dependency.

    ``trust_env=False`` (no proxy/netrc discovery), no redirects, no retries, bounded response.
    A client is bound to the event loop that created it.
    """

    def __init__(self, max_response_bytes: int = MAX_RESPONSE_BYTES):
        self.max_response_bytes = max_response_bytes
        self._client = None
        self._loop = None

    def __repr__(self) -> str:
        return "HttpxTransport()"

    async def __call__(self, url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
        import httpx
        if not url.startswith("https://"):
            raise VoiceError(MSG_UNAVAILABLE)
        loop = asyncio.get_running_loop()
        if self._client is None or self._loop is not loop:
            self._client = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=timeout)
            self._loop = loop
        async with self._client.stream("POST", url, headers=headers, content=body, timeout=timeout) as response:
            chunks, size = [], 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > self.max_response_bytes:
                    raise VoiceError(MSG_INVALID)
                chunks.append(chunk)
            return response.status_code, b"".join(chunks)

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()


def _usage_summary(data: Any) -> dict | None:
    usage = data.get("usage") if type(data) is dict else None
    if type(usage) is not dict:
        return None
    keep = {}
    for key in ("seconds", "input_tokens", "output_tokens", "prompt_tokens", "completion_tokens", "total_tokens"):
        value = usage.get(key)
        if type(value) in (int, float) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
            keep[key] = value
    return keep


class _CostedError(VoiceError):
    """A VoiceError raised after a paid request; carries the charged nano-USD for metrics."""

    def __init__(self, message: str, cost_nano: int):
        super().__init__(message)
        self.cost_nano = cost_nano


class OpenRouterClient:
    """Holds the key; one place for headers, error mapping, timeouts and spend."""

    def __init__(self, api_key: str, *, transport: Transport | None = None, spend=None,
                 timeout: float = DEFAULT_TIMEOUT_S, send_title: bool = True,
                 max_response_bytes: int = MAX_RESPONSE_BYTES):
        if type(api_key) is not str or not api_key or any(c.isspace() or not c.isprintable() for c in api_key):
            raise VoiceError("Voice provider is not configured")
        if spend is None and transport is None:
            raise VoiceError("Voice spend ledger is required for paid requests")
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise VoiceError("Invalid voice provider timeout")
        self._api_key = api_key
        self._transport = transport if transport is not None else HttpxTransport(max_response_bytes)
        self.spend = spend
        self.timeout = float(timeout)
        self.send_title = bool(send_title)
        self.max_response_bytes = max_response_bytes
        self.missing_cost_responses = 0  # successful responses without ``usage.cost`` (kept at worst case)

    def __repr__(self) -> str:  # never expose the key
        return f"OpenRouterClient(timeout={self.timeout})"

    def headers(self) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        if self.send_title:
            headers["X-Title"] = TITLE
        return headers

    async def post(self, url: str, payload: dict, *, model: str, worst_nano: int, kind: str,
                   audio_ms: int = 0) -> tuple[dict, int, float]:
        """POST JSON; returns ``(response_json, charged_nano, request_ms)``. Raises safe VoiceError."""
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        token = None
        if self.spend is not None:
            token = self.spend.reserve(model, worst_nano, provider="openrouter", kind=kind, audio_ms=audio_ms)
        started = time.perf_counter()

        def settle(cost, usage=None) -> int:
            if token is None:
                return worst_nano if cost is None else cost
            return self.spend.settle(token, cost, usage, cost_source="missing" if cost is None else "usage.cost")
        try:
            data = await self._send(url, body)
        except VoiceError as exc:
            raise _CostedError(str(exc), settle(None)) from None
        except BaseException:
            settle(None)  # cancelled mid-request: the provider may still bill; keep the worst case
            raise
        usage = data.get("usage")
        cost = usd_to_nano(usage.get("cost")) if type(usage) is dict else None
        if cost is None:
            self.missing_cost_responses += 1
        charged = settle(cost, _usage_summary(data))
        return data, charged, (time.perf_counter() - started) * 1000

    async def _send(self, url: str, body: bytes) -> dict:
        try:
            status, raw = await asyncio.wait_for(self._transport(url, self.headers(), body, self.timeout),
                                                 timeout=self.timeout)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            raise VoiceError(MSG_TIMEOUT) from None
        except VoiceError as exc:
            raise VoiceError(MSG_INVALID if str(exc) == MSG_INVALID else MSG_UNAVAILABLE) from None
        except Exception:
            raise VoiceError(MSG_UNAVAILABLE) from None
        if type(status) is not int or type(raw) is not bytes or len(raw) > self.max_response_bytes:
            raise VoiceError(MSG_UNAVAILABLE)
        if status != 200:
            raise VoiceError(status_message(status))
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise VoiceError(MSG_INVALID) from None
        if type(data) is not dict:
            raise VoiceError(MSG_INVALID)
        if "error" in data:
            raise VoiceError(MSG_UNAVAILABLE)
        return data


# --------------------------------------------------------------------------- WAV

def wav_wrap(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Canonical 44-byte RIFF/WAVE header for PCM s16le mono."""
    if type(pcm) is not bytes or len(pcm) % 2:
        raise VoiceError("Invalid PCM audio")
    header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, sample_rate,
                         sample_rate * 2, 2, 16, b"data", len(pcm))
    return header + pcm


_PCM_GUID = bytes.fromhex("0100000000001000800000aa00389b71")


def read_wav_strict(data: bytes, *, max_pcm_bytes: int = MAX_AUDIO_BYTES) -> bytes:
    """Validate a 16 kHz mono s16le WAV strictly and return its PCM. Raises ValueError."""
    if type(data) is not bytes or len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    riff_size = struct.unpack_from("<I", data, 4)[0]
    if riff_size + 8 != len(data):
        raise ValueError("RIFF size does not match the file size")
    offset, fmt, pcm = 12, None, None
    while offset + 8 <= len(data):
        cid, size = struct.unpack_from("<4sI", data, offset)
        body = data[offset + 8: offset + 8 + size]
        if len(body) != size:
            raise ValueError("truncated chunk")
        if cid == b"fmt ":
            if fmt is not None or size not in (16, 18, 40):
                raise ValueError("bad fmt chunk")
            fmt = body
        elif cid == b"data":
            if pcm is not None or fmt is None:
                raise ValueError("bad data chunk order")
            pcm = body
        offset += 8 + size + (size & 1)
    if offset != len(data) or fmt is None or pcm is None:
        raise ValueError("missing fmt or data chunk")
    tag, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", fmt)
    if tag == 0xFFFE:
        if len(fmt) != 40 or fmt[24:40] != _PCM_GUID:
            raise ValueError("extensible format is not PCM")
    elif tag != 1:
        raise ValueError("not PCM")
    if (channels, rate, bits, align, byte_rate) != (1, SAMPLE_RATE, 16, 2, BYTES_PER_SECOND):
        raise ValueError("audio must be 16 kHz mono 16-bit PCM")
    if not pcm or len(pcm) % 2 or len(pcm) > max_pcm_bytes:
        raise ValueError("PCM length is empty, odd or too long")
    return pcm


def audio_ms(pcm_bytes: int) -> int:
    return math.ceil(pcm_bytes * 1000 / BYTES_PER_SECOND)


def stt_worst_nano(model: str, pcm_bytes: int) -> int:
    seconds = max(1, math.ceil(pcm_bytes / BYTES_PER_SECOND))  # whole seconds, at least one
    return int((STT_NANO_PER_SECOND[model] * seconds).to_integral_value(rounding="ROUND_CEILING"))


def chat_worst_nano(model: str, text_bytes: int, max_tokens: int, pcm_bytes: int = 0) -> int:
    price_in, price_out = CHAT_NANO_PER_TOKEN[model]
    tokens_in = text_bytes + INPUT_OVERHEAD_TOKENS
    if pcm_bytes:
        tokens_in += math.ceil(pcm_bytes / BYTES_PER_SECOND) * AUDIO_TOKENS_PER_SECOND_WORST
    tokens_out = max_tokens + (REASONING_MARGIN_TOKENS if REASONING.get(model) else 0)
    return int((price_in * tokens_in + price_out * tokens_out).to_integral_value(rounding="ROUND_CEILING"))


# --------------------------------------------------------------------------- chat helpers

def _response_format(name: str, schema: dict) -> dict:
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}


def _chat_payload(model: str, messages: list, schema_name: str, schema: dict) -> dict:
    payload = {"model": model, "messages": messages, "response_format": _response_format(schema_name, schema),
               "max_tokens": MAX_TOKENS[model],
               "provider": {"require_parameters": True, "data_collection": "deny"}}
    if REASONING.get(model):
        payload["reasoning"] = dict(REASONING[model])
    return payload


def chat_json(data: dict) -> Any:
    """Extract the single JSON object from a chat completion. Raises safe VoiceError."""
    choices = data.get("choices")
    if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
        raise VoiceError(MSG_INVALID)
    choice = choices[0]
    finish = choice.get("finish_reason")
    if finish == "length":
        raise VoiceError(MSG_BUDGET)
    if finish == "content_filter":
        raise VoiceError(MSG_FORBIDDEN)
    if finish != "stop":
        raise VoiceError(MSG_INVALID)
    message = choice.get("message")
    content = message.get("content") if type(message) is dict else None
    if type(content) is not str or not content.strip() or len(content) > 16_384:
        raise VoiceError(MSG_INVALID)
    try:
        return json.loads(content)
    except ValueError:
        raise VoiceError(MSG_INVALID) from None


def _roster(customers) -> list[str]:
    return sorted(normalize_customers(customers))


# --------------------------------------------------------------------------- text intent (A/B)

class OpenRouterIntentParser:
    """Strict-schema intent classification of a final transcript (stacks A and B)."""

    simulation = False

    def __init__(self, client: OpenRouterClient, model: str = DEFAULT_INTENT_MODEL):
        if not isinstance(client, OpenRouterClient):
            raise VoiceError("Voice provider is not configured")
        if model not in INTENT_MODELS:
            raise VoiceError("Intent model must be one of the benchmarked OpenRouter models")
        self.client = client
        self.model = model

    def __repr__(self) -> str:
        return f"OpenRouterIntentParser(model={self.model!r})"

    def request_body(self, transcript: str, customers: list) -> dict:
        text = validate_transcript(transcript)
        data = {"transcript": text, "known_customers": _roster(customers)}
        messages = [{"role": "system", "content": INTENT_SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
        return _chat_payload(self.model, messages, "till_voice_intent", INTENT_SCHEMA)

    def worst_nano(self, transcript: str, customers: list) -> int:
        body = json.dumps(self.request_body(transcript, customers), ensure_ascii=False).encode()
        return chat_worst_nano(self.model, len(body), MAX_TOKENS[self.model])

    async def parse_intent(self, transcript: str, customers: list) -> IntentResult:
        text = validate_transcript(transcript)
        normalize_customers(customers)
        precheck = local_precheck(text)
        if precheck is not None:  # deterministic; nothing is sent or reserved
            return IntentResult("refusal", proposal=precheck)
        payload = self.request_body(text, customers)
        data, charged, _ = await self.client.post(
            CHAT_URL, payload, model=self.model, kind="intent",
            worst_nano=chat_worst_nano(self.model, len(json.dumps(payload, ensure_ascii=False).encode()),
                                       MAX_TOKENS[self.model]))
        try:
            output = chat_json(data)
            return validate_intent_output(output, text, customers, request_sent=True, cost_nano=charged,
                                          path=PATH_LLM)
        except VoiceError as exc:
            raise _CostedError(str(exc), charged) from None

    async def parse(self, transcript: str, customers: list) -> dict:
        """M8-compatible proposal (a navigate result is not a proposal: refused here)."""
        result = await self.parse_intent(transcript, customers)
        return result.proposal if result.kind != "navigate" else refusal(MSG_INTENT)


# --------------------------------------------------------------------------- buffered sessions

class _BufferedSession:
    simulation = False

    def __init__(self, on_event):
        self._on_event = on_event
        self._pcm = bytearray()
        self._speech = False
        self._state = "listening"
        self._metrics: dict[str, float] = {}
        self.charged_nano = 0

    @property
    def metrics(self) -> dict:
        return dict(self._metrics)

    async def feed(self, pcm: bytes) -> None:
        self._require_listening()
        _validate_pcm_frame(pcm, max_frame_bytes=MAX_AUDIO_FRAME_BYTES, max_total_bytes=MAX_AUDIO_BYTES,
                            total_bytes=len(self._pcm))
        self._pcm += pcm
        if not self._speech:
            self._speech = any(abs(s[0]) > SPEECH_THRESHOLD for s in struct.iter_unpack("<h", pcm))

    async def finish(self) -> None:
        self._require_listening()
        self._state = "finishing"
        pcm = bytes(self._pcm)
        self._metrics["audio_ms"] = audio_ms(len(pcm))
        text = ""
        if pcm and self._speech:  # silent or empty capture: nothing is uploaded or paid
            started = time.perf_counter()
            text = await self._recognize(pcm)
            self._metrics["request_ms"] = (time.perf_counter() - started) * 1000
        if type(text) is not str or len(" ".join(text.split())) > MAX_TRANSCRIPT_CHARS:
            raise VoiceError("Transcript is too long")
        self._state = "finished"
        await self._on_event(TranscriptEvent(" ".join(text.split()), True, True, False))

    async def close(self) -> None:
        self._state = "closed"
        self._pcm = bytearray()

    async def _recognize(self, pcm: bytes) -> str:  # pragma: no cover - abstract
        raise NotImplementedError

    def _require_listening(self) -> None:
        if self._state == "closed":
            raise VoiceError(_MSG_CLOSED)
        if self._state != "listening":
            raise VoiceError(_MSG_NOT_LISTENING)


class OpenRouterTranscriptionAdapter:
    """Batch OpenRouter STT (stacks A/B): one WAV upload after the stop trigger."""

    simulation = False

    def __init__(self, client: OpenRouterClient, model: str, *, keyterms=(), language: str = "en"):
        if not isinstance(client, OpenRouterClient):
            raise VoiceError("Voice provider is not configured")
        if model not in STT_MODELS:
            raise VoiceError("stt model is not supported")
        if language != "en":
            raise VoiceError("stt language is invalid")
        self.client = client
        self.model = model
        self.language = language
        self.keyterms = validate_keyterms(tuple(keyterms))

    def __repr__(self) -> str:
        return f"OpenRouterTranscriptionAdapter(model={self.model!r}, keyterms={len(self.keyterms)})"

    def request_body(self, pcm: bytes) -> dict:
        body = {"model": self.model,
                "input_audio": {"data": base64.b64encode(wav_wrap(pcm)).decode("ascii"), "format": "wav"},
                "language": self.language}
        if self.keyterms:
            body["keyterms"] = list(self.keyterms)
        body["provider"] = {"data_collection": "deny"}
        return body

    async def start(self, audio_format, on_event) -> "_TranscriptionSession":
        _validate_audio_format(audio_format)
        _validate_on_event(on_event)
        return _TranscriptionSession(self, on_event)

    async def transcribe(self, pcm: bytes) -> tuple[str, int, float]:
        """One upload: returns ``(text, charged_nano, request_ms)``."""
        data, charged, request_ms = await self.client.post(
            TRANSCRIPTIONS_URL, self.request_body(pcm), model=self.model, kind="stt",
            worst_nano=stt_worst_nano(self.model, len(pcm)), audio_ms=audio_ms(len(pcm)))
        text = data.get("text")
        if type(text) is not str:
            raise _CostedError(MSG_INVALID, charged)
        return text, charged, request_ms


class _TranscriptionSession(_BufferedSession):
    def __init__(self, adapter: OpenRouterTranscriptionAdapter, on_event):
        super().__init__(on_event)
        self._adapter = adapter

    async def _recognize(self, pcm: bytes) -> str:
        try:
            text, self.charged_nano, _ = await self._adapter.transcribe(pcm)
        except _CostedError as exc:
            self.charged_nano = exc.cost_nano
            raise VoiceError(str(exc)) from None
        return text


# --------------------------------------------------------------------------- audio intent (C)

class GeminiAudioIntent:
    """Stack C: transcript and intent in one audio chat completion (``google/gemini-3.6-flash``)."""

    simulation = False
    model = GEMINI_AUDIO

    def __init__(self, client: OpenRouterClient, *, roster=()):
        if not isinstance(client, OpenRouterClient):
            raise VoiceError("Voice provider is not configured")
        self.client = client
        if not isinstance(roster, (list, tuple)) or len(roster) > 1000 \
                or any(type(u) is not str or not USERNAME_RE.fullmatch(u) for u in roster):
            raise VoiceError("Customer list unavailable")
        self.roster = sorted(set(roster))

    def __repr__(self) -> str:
        return f"GeminiAudioIntent(model={self.model!r})"

    def request_body(self, pcm: bytes) -> dict:
        audio = base64.b64encode(wav_wrap(pcm)).decode("ascii")
        user = [{"type": "text", "text": json.dumps({"known_customers": self.roster}, ensure_ascii=False)},
                {"type": "input_audio", "input_audio": {"data": audio, "format": "wav"}}]
        messages = [{"role": "system", "content": AUDIO_SYSTEM_PROMPT}, {"role": "user", "content": user}]
        return _chat_payload(self.model, messages, "till_voice_audio_intent", AUDIO_INTENT_SCHEMA)

    def worst_nano(self, pcm: bytes) -> int:
        body = self.request_body(pcm)
        audio_chars = len(body["messages"][1]["content"][1]["input_audio"]["data"])
        text_bytes = len(json.dumps(body, ensure_ascii=False).encode()) - audio_chars
        return chat_worst_nano(self.model, text_bytes, MAX_TOKENS[self.model], len(pcm))

    async def start(self, audio_format, on_event) -> "_AudioIntentSession":
        _validate_audio_format(audio_format)
        _validate_on_event(on_event)
        return _AudioIntentSession(self, on_event)

    async def understand(self, pcm: bytes) -> tuple[dict, int, float]:
        """One call: returns ``(shape-checked model object, charged_nano, request_ms)``."""
        data, charged, request_ms = await self.client.post(
            CHAT_URL, self.request_body(pcm), model=self.model, kind="audio_intent",
            worst_nano=self.worst_nano(pcm), audio_ms=audio_ms(len(pcm)))
        try:
            output = check_intent_shape(chat_json(data), fields=tuple(AUDIO_INTENT_PROPERTIES))
        except VoiceError as exc:
            raise _CostedError(str(exc), charged) from None
        return output, charged, request_ms


class _AudioIntentSession(_BufferedSession):
    """After ``finish``: ``intent_output`` holds the untrusted intent fields (re-validated by
    ``VoiceSession``), and the final transcript event carries the model's transcript."""

    path = PATH_AUDIO_LLM

    def __init__(self, adapter: GeminiAudioIntent, on_event):
        super().__init__(on_event)
        self._adapter = adapter
        self.intent_output: dict | None = None

    async def _recognize(self, pcm: bytes) -> str:
        try:
            output, self.charged_nano, _ = await self._adapter.understand(pcm)
        except _CostedError as exc:
            self.charged_nano = exc.cost_nano
            raise VoiceError(str(exc)) from None
        self.intent_output = {k: output[k] for k in INTENT_FIELDS}
        return output["transcript"]


class AudioIntentOnlyParser:
    """Stack C's parser slot: intents come from the audio session, never from a text call."""

    simulation = False
    audio_intent = True
    model = GEMINI_AUDIO

    def __repr__(self) -> str:
        return "AudioIntentOnlyParser()"

    async def parse(self, transcript: str, customers: list) -> dict:
        raise VoiceError(MSG_INVALID)


# --------------------------------------------------------------------------- VoiceConnection factories

class OpenRouterSTTFactory:
    """Per-session A/B adapters; roster keyterms only when ``--stt-keyterms on``."""

    def __init__(self, client: OpenRouterClient, model: str, *, keyterms: bool = False):
        if model not in STT_MODELS:
            raise VoiceError("stt model is not supported")
        self.client = client
        self.model = model
        self.wants_keyterms = bool(keyterms)

    def __repr__(self) -> str:
        return f"OpenRouterSTTFactory(model={self.model!r}, keyterms={self.wants_keyterms})"

    def __call__(self, _text, *, keyterms=()):
        return OpenRouterTranscriptionAdapter(self.client, self.model,
                                              keyterms=keyterms if self.wants_keyterms else ())


class GeminiAudioFactory:
    """Per-session C adapters, given the seller's roster usernames for the prompt."""

    wants_roster = True

    def __init__(self, client: OpenRouterClient):
        self.client = client

    def __repr__(self) -> str:
        return "GeminiAudioFactory()"

    def __call__(self, _text, *, roster=()):
        return GeminiAudioIntent(self.client, roster=roster)


__all__ = ["OpenRouterClient", "HttpxTransport", "OpenRouterTranscriptionAdapter", "OpenRouterIntentParser",
           "GeminiAudioIntent", "AudioIntentOnlyParser", "OpenRouterSTTFactory", "GeminiAudioFactory",
           "wav_wrap", "read_wav_strict", "proposal_result"]
