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
import re
import struct
import time
from decimal import Decimal
from typing import Any, Awaitable, Callable

from .charge_parser import MSG_INTENT, USERNAME_RE, normalize_customers, refusal, validate_transcript
from .stt import (_MSG_CLOSED, _MSG_NOT_LISTENING, _validate_audio_format, _validate_on_event,
                  _validate_pcm_frame, validate_keyterms)
from .voice_contracts import MAX_AUDIO_BYTES, MAX_AUDIO_FRAME_BYTES, MAX_TRANSCRIPT_CHARS, TranscriptEvent, VoiceError
from .voice_intent import (DiagnosedError, AUDIO_INTENT_PROPERTIES, AUDIO_INTENT_SCHEMA, AUDIO_SYSTEM_PROMPT, INTENT_FIELDS,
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
GEMINI_FLASH = GEMINI_AUDIO  # docs/66: the same model as a text-only intent parser for A/B
GEMINI_38_FLASH = "google/gemini-3.8-flash"
GPT_OSS_120B = "openai/gpt-oss-120b"
GPT_OSS_20B = "openai/gpt-oss-20b"
MISTRAL_SMALL = "mistralai/mistral-small-2603"
QWEN3_30B = "qwen/qwen3-30b-a3b-instruct-2507"
STT_MODELS = (NOVA3, PARAKEET)
#: Text intent models for stacks A/B (docs/66). Every one supports strict json_schema structured
#: outputs on the providers listed in PROVIDERS_ONLY (OpenRouter endpoints API, 2026-11-27).
INTENT_MODELS = (GEMINI_FLASH, HAIKU, FLASH_LITE, GEMINI_38_FLASH, GPT_OSS_120B, GPT_OSS_20B, MISTRAL_SMALL, QWEN3_30B)
#: docs/66: Haiku 5.5 returned HTTP 400 on every intent request in the second paid run; Gemini 3.6
#: Flash (stack C's model) is the default text intent parser until Haiku's rejection is explained.
DEFAULT_INTENT_MODEL = GEMINI_FLASH

#: Catalog prices (docs/61 §1, OpenRouter ``GET /api/v1/models``), as of this date. Reservations only.
PRICES_AS_OF = "2026-11-27"
#: nano-USD per audio second. Parakeet uses its most expensive provider (Together, $0.000025/s).
STT_NANO_PER_SECOND = {NOVA3: Decimal("71666.7"), PARAKEET: Decimal("25000")}
#: nano-USD per token (input, output); $X per M tokens == X * 1000 nano-USD per token.
#: Worst listed price among the providers this request may use (PROVIDERS_ONLY), standard tier.
CHAT_NANO_PER_TOKEN = {HAIKU: (Decimal(110), Decimal(550)), FLASH_LITE: (Decimal(300), Decimal(2500)),
                       GEMINI_AUDIO: (Decimal(750), Decimal(3750)), GEMINI_38_FLASH: (Decimal(750), Decimal(3750)),
                       GPT_OSS_120B: (Decimal(350), Decimal(750)), GPT_OSS_20B: (Decimal(75), Decimal(300)),
                       MISTRAL_SMALL: (Decimal(165), Decimal(660)), QWEN3_30B: (Decimal(100), Decimal(300))}
#: docs/66: requests are limited to providers whose endpoint lists ``structured_outputs``
#: (``response_format`` alone is only a soft routing preference on OpenRouter). Base slugs never opt
#: into flex/priority tiers. Haiku 5.5's Claude Platform on AWS and Amazon Bedrock endpoints lack
#: structured outputs and are excluded.
PROVIDERS_ONLY = {HAIKU: ("anthropic", "google-vertex", "azure"),
                  FLASH_LITE: ("google-ai-studio", "google-vertex"),
                  GEMINI_AUDIO: ("google-ai-studio", "google-vertex"),
                  GEMINI_38_FLASH: ("google-ai-studio", "google-vertex"),
                  GPT_OSS_120B: ("groq", "cerebras", "deepinfra", "together", "fireworks"),
                  GPT_OSS_20B: ("groq", "deepinfra"),
                  MISTRAL_SMALL: ("mistral",),
                  QWEN3_30B: ("nebius", "siliconflow")}
#: Gemini documents 32 audio tokens per second; reserve twice that (unverified for 3.6 Flash).
AUDIO_TOKENS_PER_SECOND_WORST = 64
#: Server-side additions (schema, chat template) on top of the request bytes (bytes >= tokens).
INPUT_OVERHEAD_TOKENS = 512
#: Lowest reasoning setting per model, from OpenRouter's catalog (``GET /api/v1/models``, 2026-11-27):
#: Gemini 3 reasoning is mandatory with ``minimal`` its lowest effort. Claude Haiku 5.5 reasons by
#: DEFAULT (``default_effort: medium``) and accepts ``none``: without an explicit ``none`` its
#: thinking consumed the small output budget and every M8B intent request failed (docs/65).
#: Catalog minimums: gemini-3.8-flash and gpt-oss allow "low" at the lowest (mandatory); Mistral Small
#: allows "none"; the Qwen instruct model has no reasoning control (None: no field sent).
REASONING = {HAIKU: {"effort": "none"}, FLASH_LITE: {"effort": "minimal"}, GEMINI_AUDIO: {"effort": "minimal"},
             GEMINI_38_FLASH: {"effort": "low"}, GPT_OSS_120B: {"effort": "low"}, GPT_OSS_20B: {"effort": "low"},
             MISTRAL_SMALL: {"effort": "none"}, QWEN3_30B: None}
MAX_TOKENS = {HAIKU: 256, FLASH_LITE: 512, GEMINI_AUDIO: 1024, GEMINI_38_FLASH: 2048, GPT_OSS_120B: 1024,
              GPT_OSS_20B: 1024, MISTRAL_SMALL: 256, QWEN3_30B: 256}
#: Reasoning tokens are billed as output; most providers count them against max_tokens. Margin for
#: providers that do not.
REASONING_MARGIN_TOKENS = 1024

DEFAULT_TIMEOUT_S = 7.0  # fixed; below VoiceConnection's 8 s stage bounds, no retries
MAX_RESPONSE_BYTES = 262_144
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


_SAFE_CHARS = re.compile(r"[^A-Za-z0-9 .,:;_()/'\"=+-]")
#: Key-like runs: 24+ letters/digits/hyphens (OpenRouter keys are sk-or-v1-<64 hex>), or 40+ with
#: underscores. Our own fixed reasons such as ``target_with_intent_charge`` stay readable.
_LONG_TOKEN = re.compile(r"[A-Za-z0-9\-]{24,}|[A-Za-z0-9_\-]{40,}")
_SECRETISH = re.compile(r"(?i)(sk-|bearer|authorization|api[_ -]?key)\S*")
MAX_DIAGNOSTICS = 2000


def safe_text(value: Any, limit: int = 160) -> str | None:
    """Operator-only diagnostics text: whitelisted characters, long tokens and key-like words
    redacted, bounded. Never used for anything shown on the glasses."""
    if type(value) is not str or not value.strip():
        return None
    text = _SAFE_CHARS.sub(" ", value)
    text = _SECRETISH.sub("<redacted>", text)
    text = _LONG_TOKEN.sub("<redacted>", text)
    return " ".join(text.split())[:limit] or None


def _num(value: Any) -> int | float | None:
    if type(value) in (int, float) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
        return value
    return None


def response_diag(data: Any) -> dict:
    """Shape facts of a 200 response (no content, no transcript): provider, finish reasons, tokens."""
    out: dict[str, Any] = {}
    if type(data) is not dict:
        return out
    provider = safe_text(data.get("provider"), 40)
    if provider:
        out["provider"] = provider
    choices = data.get("choices")
    if type(choices) is list and choices and type(choices[0]) is dict:
        choice = choices[0]
        for key in ("finish_reason", "native_finish_reason"):
            value = safe_text(choice.get(key), 40)
            if value:
                out[key] = value
        message = choice.get("message")
        if type(message) is dict:
            content = message.get("content")
            out["content_chars"] = len(content) if type(content) is str else None
            out["refusal"] = bool(message.get("refusal"))
    usage = data.get("usage")
    if type(usage) is dict:
        for key in ("prompt_tokens", "completion_tokens", "seconds", "cost"):
            value = _num(usage.get(key))
            if value is not None:
                out[key] = value
        details = usage.get("completion_tokens_details")
        if type(details) is dict and _num(details.get("reasoning_tokens")) is not None:
            out["reasoning_tokens"] = details["reasoning_tokens"]
    if "text" in data:
        out["text_chars"] = len(data["text"]) if type(data["text"]) is str else None
    return out


def error_diag(raw: bytes) -> dict:
    """Facts of a non-200 body: OpenRouter error code, provider name, sanitized message."""
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return {"body": "not json"}
    err = data.get("error") if type(data) is dict else None
    if type(err) is not dict:
        return {"body": "no error object"}
    out: dict[str, Any] = {}
    if type(err.get("code")) in (int, str):
        out["or_code"] = safe_text(str(err["code"]), 20)
    message = safe_text(err.get("message"))
    if message:
        out["or_message"] = message
    meta = err.get("metadata")
    if type(meta) is dict:
        name = safe_text(meta.get("provider_name"), 40)
        if name:
            out["provider"] = name
        raw_meta = meta.get("raw")
        if type(raw_meta) is str:
            out["provider_message"] = safe_text(raw_meta)
    return out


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
        #: Operator-only per-request facts (kind, model, HTTP status, finish reasons, tokens, sanitized
        #: provider error). Never contains the key, a request body, audio or model content.
        self.diagnostics: list[dict] = []

    def _diag(self, entry: dict) -> dict:
        self.diagnostics.append(entry)
        del self.diagnostics[:-MAX_DIAGNOSTICS]
        return entry

    def note(self, reason: str) -> None:
        """Attach a validation reason to the latest request's diagnostics."""
        if self.diagnostics:
            self.diagnostics[-1]["reason"] = safe_text(reason, 80)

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
        diag = self._diag({"kind": kind, "model": model, "status": None})

        def settle(cost, usage=None) -> int:
            if token is None:
                return worst_nano if cost is None else cost
            return self.spend.settle(token, cost, usage, cost_source="missing" if cost is None else "usage.cost")
        try:
            data = await self._send(url, body, diag)
        except VoiceError as exc:
            diag["ms"] = round((time.perf_counter() - started) * 1000, 1)
            diag.setdefault("reason", "transport" if diag["status"] is None else f"http_{diag['status']}")
            raise _CostedError(str(exc), settle(None)) from None
        except BaseException:
            settle(None)  # cancelled mid-request: the provider may still bill; keep the worst case
            raise
        usage = data.get("usage")
        cost = usd_to_nano(usage.get("cost")) if type(usage) is dict else None
        if cost is None:
            self.missing_cost_responses += 1
        charged = settle(cost, _usage_summary(data))
        elapsed = (time.perf_counter() - started) * 1000
        diag.update(response_diag(data), ms=round(elapsed, 1), charged_nano=charged)
        return data, charged, elapsed

    async def _send(self, url: str, body: bytes, diag: dict | None = None) -> dict:
        diag = {} if diag is None else diag
        try:
            status, raw = await asyncio.wait_for(self._transport(url, self.headers(), body, self.timeout),
                                                 timeout=self.timeout)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            diag["reason"] = "timeout"
            raise VoiceError(MSG_TIMEOUT) from None
        except VoiceError as exc:
            diag["reason"] = "transport_refused"
            raise VoiceError(MSG_INVALID if str(exc) == MSG_INVALID else MSG_UNAVAILABLE) from None
        except Exception as exc:
            diag["reason"] = "transport:" + type(exc).__name__  # class name only, never the message
            raise VoiceError(MSG_UNAVAILABLE) from None
        if type(status) is not int or type(raw) is not bytes or len(raw) > self.max_response_bytes:
            diag["reason"] = "response_too_large_or_malformed"
            raise VoiceError(MSG_UNAVAILABLE)
        diag["status"] = status
        if status != 200:
            diag.update(error_diag(raw))
            raise VoiceError(status_message(status))
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            diag["reason"] = "body_not_json"
            raise VoiceError(MSG_INVALID) from None
        if type(data) is not dict:
            diag["reason"] = "body_not_object"
            raise VoiceError(MSG_INVALID)
        if "error" in data:
            diag.update(error_diag(raw), reason="error_in_200")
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
    reasoning = REASONING.get(model)
    reasons = reasoning is not None and reasoning.get("effort") != "none"
    tokens_out = max_tokens + (REASONING_MARGIN_TOKENS if reasons else 0)
    return int((price_in * tokens_in + price_out * tokens_out).to_integral_value(rounding="ROUND_CEILING"))


# --------------------------------------------------------------------------- chat helpers

def _response_format(name: str, schema: dict) -> dict:
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}


def anthropic_schema(schema: Any) -> Any:
    """docs/66: an equivalent schema without JSON-Schema type arrays: ``{"type": [T, "null"]}`` (with
    an optional enum) becomes ``anyOf`` of the non-null branch and ``{"type": "null"}``. Anthropic's
    structured outputs document ``anyOf`` support; type arrays are not listed. Same instances valid."""
    if type(schema) is list:
        return [anthropic_schema(item) for item in schema]
    if type(schema) is not dict:
        return schema
    out = {key: anthropic_schema(value) for key, value in schema.items()}
    kinds = out.get("type")
    if type(kinds) is list and "null" in kinds and len(kinds) == 2:
        kind = next(k for k in kinds if k != "null")
        branch = {"type": kind}
        if "enum" in out:
            branch["enum"] = [v for v in out.pop("enum") if v is not None]
        del out["type"]
        out["anyOf"] = [branch, {"type": "null"}]
    return out


def chat_provider(model: str) -> dict:
    return {"require_parameters": True, "data_collection": "deny", "only": list(PROVIDERS_ONLY[model])}


def _chat_payload(model: str, messages: list, schema_name: str, schema: dict) -> dict:
    if model.startswith("anthropic/"):
        schema = anthropic_schema(schema)
    payload = {"model": model, "messages": messages, "response_format": _response_format(schema_name, schema),
               "max_tokens": MAX_TOKENS[model], "provider": chat_provider(model)}
    if REASONING.get(model):
        payload["reasoning"] = dict(REASONING[model])
    return payload


def chat_json(data: dict) -> Any:
    """Extract the single JSON object from a chat completion. Raises safe VoiceError."""
    choices = data.get("choices")
    if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
        raise DiagnosedError(MSG_INVALID, "no_single_choice")
    choice = choices[0]
    finish = choice.get("finish_reason")
    if finish == "length":
        raise DiagnosedError(MSG_BUDGET, "finish_length")
    if finish == "content_filter":
        raise DiagnosedError(MSG_FORBIDDEN, "finish_content_filter")
    if finish != "stop":
        raise DiagnosedError(MSG_INVALID, f"finish_{safe_text(str(finish), 20)}")
    message = choice.get("message")
    content = message.get("content") if type(message) is dict else None
    if type(content) is not str or not content.strip():
        raise DiagnosedError(MSG_INVALID, "empty_content")
    if len(content) > 16_384:
        raise DiagnosedError(MSG_INVALID, "content_too_long")
    try:
        return json.loads(content)
    except ValueError:
        raise DiagnosedError(MSG_INVALID, "content_not_json") from None


def _roster(customers) -> list[str]:
    return sorted(normalize_customers(customers))


def assistant_roster_data(customers, aliases: dict | None = None) -> dict:
    """``known_customers`` plus ``aliases`` ({username: [alias, ...]}) for the v3 prompts."""
    by_name = normalize_customers(customers)
    by_id = {c["customer_id"]: name for name, c in by_name.items()}
    alias_map = {by_id[cid]: list(names) for cid, names in sorted((aliases or {}).items()) if cid in by_id and names}
    return {"known_customers": sorted(by_name), "aliases": alias_map}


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
            self.client.note(getattr(exc, "reason", "validation"))
            raise _CostedError(str(exc), charged) from None

    def assistant_request_body(self, transcript: str, customers: list, aliases: dict | None = None,
                               context: dict | None = None) -> dict:
        """M8C v3 request (docs/67 §4): roster usernames, their aliases and the conversation context
        (kinds and usernames only) as data; the strict v3 schema."""
        from .assistant import ASSISTANT_SCHEMA, ASSISTANT_SYSTEM_PROMPT
        text = validate_transcript(transcript)
        data = {"transcript": text, **assistant_roster_data(customers, aliases), **(context or {})}
        messages = [{"role": "system", "content": ASSISTANT_SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
        return _chat_payload(self.model, messages, "till_assistant_intent", ASSISTANT_SCHEMA)

    async def parse_assistant(self, transcript: str, customers: list, aliases: dict | None = None,
                              context: dict | None = None) -> tuple[dict, int, bool]:
        """One v3 classification: ``(shape-checked output, charged_nano, request_sent)``. Local
        refusals (currency, cancel/refund/...) are decided without a request."""
        from .assistant import check_assistant_shape, empty_output
        text = validate_transcript(transcript)
        normalize_customers(customers)
        if local_precheck(text) is not None:
            return empty_output(intent="refuse"), 0, False
        payload = self.assistant_request_body(text, customers, aliases, context)
        data, charged, _ = await self.client.post(
            CHAT_URL, payload, model=self.model, kind="intent",
            worst_nano=chat_worst_nano(self.model, len(json.dumps(payload, ensure_ascii=False).encode()),
                                       MAX_TOKENS[self.model]))
        try:
            return check_assistant_shape(chat_json(data)), charged, True
        except VoiceError as exc:
            self.client.note(getattr(exc, "reason", "validation"))
            raise _CostedError(str(exc), charged) from None

    async def parse(self, transcript: str, customers: list) -> dict:
        """M8-compatible proposal (a navigate result is not a proposal: refused here)."""
        result = await self.parse_intent(transcript, customers)
        return result.proposal if result.kind != "navigate" else refusal(MSG_INTENT)


# --------------------------------------------------------------------------- buffered sessions

class _BufferedSession:
    """Buffers PCM; uploads once at ``finish``.

    M8C (docs/67 §3.5): no fixed peak threshold decides the upload any more (E-2). The connection
    sets :attr:`upload_audio` from its endpointer before ``finish`` (any speech heard, or a manual
    stop with at least 300 ms of audio). Left ``None`` (the benchmark, direct use), any non-empty
    audio is uploaded."""

    simulation = False

    def __init__(self, on_event):
        self._on_event = on_event
        self._pcm = bytearray()
        self._state = "listening"
        self._metrics: dict[str, float] = {}
        self.charged_nano = 0
        self.upload_audio: bool | None = None
        self.uploaded = False

    @property
    def metrics(self) -> dict:
        return dict(self._metrics)

    async def feed(self, pcm: bytes) -> None:
        self._require_listening()
        _validate_pcm_frame(pcm, max_frame_bytes=MAX_AUDIO_FRAME_BYTES, max_total_bytes=MAX_AUDIO_BYTES,
                            total_bytes=len(self._pcm))
        self._pcm += pcm

    async def finish(self) -> None:
        self._require_listening()
        self._state = "finishing"
        pcm = bytes(self._pcm)
        self._metrics["audio_ms"] = audio_ms(len(pcm))
        text = ""
        upload = bool(pcm) and (self.upload_audio is not False)
        if upload:  # nothing is uploaded or paid for an empty capture or a no-speech endpoint
            started = time.perf_counter()
            self.uploaded = True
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
            self.client.note("stt_no_text")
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

    def __init__(self, client: OpenRouterClient, *, roster=(), assistant: dict | None = None):
        if not isinstance(client, OpenRouterClient):
            raise VoiceError("Voice provider is not configured")
        self.client = client
        if not isinstance(roster, (list, tuple)) or len(roster) > 1000 \
                or any(type(u) is not str or not USERNAME_RE.fullmatch(u) for u in roster):
            raise VoiceError("Customer list unavailable")
        self.roster = sorted(set(roster))
        #: M8C: ``{"aliases": {username: [...]}, "context": {...}}`` switches to the v3 assistant schema.
        if assistant is not None and (type(assistant) is not dict or set(assistant) != {"aliases", "context"}):
            raise VoiceError("Voice provider is not configured")
        self.assistant = assistant

    def __repr__(self) -> str:
        return f"GeminiAudioIntent(model={self.model!r})"

    def request_body(self, pcm: bytes) -> dict:
        audio = base64.b64encode(wav_wrap(pcm)).decode("ascii")
        if self.assistant is not None:
            from .assistant import AUDIO_ASSISTANT_SCHEMA, AUDIO_ASSISTANT_SYSTEM_PROMPT
            data = {"known_customers": self.roster, "aliases": self.assistant["aliases"], **self.assistant["context"]}
            prompt, name, schema = AUDIO_ASSISTANT_SYSTEM_PROMPT, "till_assistant_audio_intent", AUDIO_ASSISTANT_SCHEMA
        else:
            data = {"known_customers": self.roster}
            prompt, name, schema = AUDIO_SYSTEM_PROMPT, "till_voice_audio_intent", AUDIO_INTENT_SCHEMA
        user = [{"type": "text", "text": json.dumps(data, ensure_ascii=False)},
                {"type": "input_audio", "input_audio": {"data": audio, "format": "wav"}}]
        messages = [{"role": "system", "content": prompt}, {"role": "user", "content": user}]
        return _chat_payload(self.model, messages, name, schema)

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
            if self.assistant is not None:
                from .assistant import check_assistant_shape
                output = check_assistant_shape(chat_json(data), audio=True)
            else:
                output = check_intent_shape(chat_json(data), fields=tuple(AUDIO_INTENT_PROPERTIES))
        except VoiceError as exc:
            self.client.note(getattr(exc, "reason", "validation"))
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
        self.intent_output = {k: v for k, v in output.items() if k != "transcript"}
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
    """Per-session C adapters, given the seller's roster usernames for the prompt. M8C: an Ask Till
    run passes ``assistant`` (aliases and context) and gets the v3 schema."""

    wants_roster = True
    supports_assistant = True

    def __init__(self, client: OpenRouterClient):
        self.client = client

    def __repr__(self) -> str:
        return "GeminiAudioFactory()"

    def __call__(self, _text, *, roster=(), assistant=None):
        return GeminiAudioIntent(self.client, roster=roster, assistant=assistant)


__all__ = ["OpenRouterClient", "HttpxTransport", "OpenRouterTranscriptionAdapter", "OpenRouterIntentParser",
           "GeminiAudioIntent", "AudioIntentOnlyParser", "OpenRouterSTTFactory", "GeminiAudioFactory",
           "wav_wrap", "read_wav_strict", "proposal_result"]
