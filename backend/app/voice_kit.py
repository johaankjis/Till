"""M8 Mac voice kit: ``python -m app.voice_kit serve --database <mock.db>`` (docs/57).

Mock payments and mock Telegram only, with OPTIONAL live Deepgram + Claude voice.

* The database must be an existing, provisioned *mock* database (``python -m app.cli
  provision``). Anything else -- a testnet-demo database, an unprovisioned file, a missing path,
  or ``TILL_MODE`` set to anything but ``mock`` -- is refused before any write, exactly like
  ``app.demo_fixtures`` (``provision._readonly_mock_precheck``).
* The kit roster (``provision.DEMO_CUSTOMERS`` plus ``KIT_CUSTOMERS``) is registered
  idempotently to the mock seller: synthetic ids, no order or payment.
* Without the live flags, voice is offline simulation only (snapshot
  ``voice.live_configured`` is false). Live voice needs every one of
  ``--enable-live-voice --authorize-paid-api --verified-audio-format --claude-model <id>
  --deepgram-key-file <path> --claude-key-file <path>``; ``--parser-effort`` defaults to
  ``low``. Allowed models: ``claude-opus-5-5`` and ``claude-haiku-5-5``.
* Key files must be regular files (not symlinks) owned by the current user with mode 0600.
  They are read once and never logged, echoed or placed in an error.
* Every live Claude parse is reserved (worst case) and settled against the persistent spend
  ledger ``~/.till/voice-bench-ledger.json`` with the same US$5.00 total cap as
  ``app.voice_bench``; a parse that would exceed it is refused with a safe voice error.
* M8B (docs/61, docs/62): ``--voice-stack {direct,or-nova3,or-parakeet,or-gemini-audio}`` (default
  ``direct``, the M8 behaviour). The three gate flags stay mandatory for every live stack. Each stack
  needs only its own keys: ``direct`` needs ``--claude-model --deepgram-key-file --claude-key-file``;
  the OpenRouter stacks need only ``--openrouter-key-file`` (same file rules) and refuse the others.
  ``--intent-model`` (A/B), ``--stt-keyterms on|off`` (A/B, default off) and ``--dg-speech-final
  on|off`` (direct, default off) tune a stack; ``--endpoint-ms`` (400-1500, default 700) sets the
  silence window for every stack, offline included. Every OpenRouter request reserves its worst
  case in the same ledger and settles from ``usage.cost``.
* M8C (docs/67, docs/68): the backend endpointer is the only automatic stop (``--endpoint-ms`` is
  its silence window). ``--capture-debug DIR`` writes one capture-stats JSON per voice session (no
  audio, no words) and ``--capture-wav`` additionally the session WAV: mode-0600 files in the
  operator's own folder, off by default, never sent anywhere. Ask Till aliases are read from
  ``--aliases-file`` (default ``~/.till/aliases.json``; manage with ``python -m app.voice_aliases``).
* The server binds 127.0.0.1 only. Voice only pre-fills the New Charge form; every order still
  needs Prepare -> confirm card -> explicit Send.

This entrypoint never touches the testnet runtime (``app.live``), which stays voice-off.
"""
from __future__ import annotations

import argparse
import os
import stat
import sys
from pathlib import Path

from .charge_parser import DEFAULT_EFFORT, EFFORTS

ALLOWED_MODELS = ("claude-opus-5-5", "claude-haiku-5-5")
STACKS = ("direct", "or-nova3", "or-parakeet", "or-gemini-audio")
OPENROUTER_STACKS = STACKS[1:]
from .openrouter import DEFAULT_INTENT_MODEL, INTENT_MODELS  # noqa: E402  (docs/66 registry)
DEFAULT_ENDPOINT_MS = 700
#: Extra synthetic mock customers for the voice acceptance (V-2 johaan, V-6 ambiguity with
#: maria_coffee_roasters). Ids are synthetic; these customers can never receive a payment.
KIT_CUSTOMERS = ((1005, "johaan_jis"), (1006, "maria_santos"))
HOST = "127.0.0.1"
MAX_KEY_BYTES = 4096


class KitRefused(Exception):
    """A fixed, operator-safe refusal (never contains a path, key or provider text)."""


def read_private_key_file(path, label: str) -> str:
    """Read an explicit private key file once: regular, not a symlink, owned by us, mode 0600."""
    refusal = KitRefused(f"{label} file refused: it must be a regular file (not a symlink) owned by "
                         "you with mode 0600 (chmod 600), containing only the key")
    if not isinstance(path, str) or not path:
        raise refusal
    descriptor = None
    try:
        before = os.lstat(path)
        if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
            raise refusal
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
        info = os.fstat(descriptor)
        if (info.st_dev, info.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(info.st_mode) \
                or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 \
                or not 0 < info.st_size <= MAX_KEY_BYTES:
            raise refusal
        raw = os.read(descriptor, MAX_KEY_BYTES + 1)
        value = raw.decode("utf-8").strip()
        if not value or len(raw) > MAX_KEY_BYTES or any(c.isspace() or not c.isprintable() for c in value):
            raise refusal
        return value
    except KitRefused:
        raise
    except (OSError, UnicodeError, ValueError):
        raise refusal from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def check_live_flags(args) -> bool:
    """Return True for an explicitly, completely authorized live voice configuration."""
    stack = args.voice_stack or "direct"
    live_inputs = (args.authorize_paid_api, args.verified_audio_format, args.claude_model,
                   args.deepgram_key_file, args.claude_key_file, args.openrouter_key_file, args.voice_stack,
                   args.intent_model, args.stt_keyterms, args.dg_speech_final)
    if not 400 <= args.endpoint_ms <= 1500:
        raise KitRefused("--endpoint-ms must be 400-1500; nothing was read")
    if not args.enable_live_voice:
        if any(live_inputs):
            raise KitRefused("Live voice options were given without --enable-live-voice; nothing was read")
        return False
    if not (args.authorize_paid_api and args.verified_audio_format):
        if stack == "direct":
            raise KitRefused("Live voice needs --authorize-paid-api --verified-audio-format --claude-model "
                             "--deepgram-key-file and --claude-key-file; nothing was read")
        raise KitRefused("Live voice needs --authorize-paid-api --verified-audio-format and "
                         "--openrouter-key-file; nothing was read")
    if stack == "direct":
        if args.openrouter_key_file or args.intent_model or args.stt_keyterms:
            raise KitRefused("--openrouter-key-file, --intent-model and --stt-keyterms apply only to "
                             "OpenRouter stacks; nothing was read")
        if not (args.claude_model and args.deepgram_key_file and args.claude_key_file):
            raise KitRefused("Live voice needs --authorize-paid-api --verified-audio-format --claude-model "
                             "--deepgram-key-file and --claude-key-file; nothing was read")
        if args.claude_model not in ALLOWED_MODELS:
            raise KitRefused("--claude-model must be claude-opus-5-5 or claude-haiku-5-5")
        return True
    if args.claude_model or args.deepgram_key_file or args.claude_key_file or args.dg_speech_final:
        raise KitRefused("OpenRouter stacks need only --openrouter-key-file; --claude-model, "
                         "--deepgram-key-file, --claude-key-file and --dg-speech-final are refused; nothing was read")
    if not args.openrouter_key_file:
        raise KitRefused("Live voice needs --authorize-paid-api --verified-audio-format and "
                         "--openrouter-key-file; nothing was read")
    if stack == "or-gemini-audio" and (args.intent_model or args.stt_keyterms):
        raise KitRefused("or-gemini-audio has a fixed model and no keyterms: --intent-model and "
                         "--stt-keyterms are refused; nothing was read")
    if args.intent_model is not None and args.intent_model not in INTENT_MODELS:
        raise KitRefused("--intent-model must be one of: " + ", ".join(INTENT_MODELS))
    return True


def check_capture_flags(args) -> None:
    if args.capture_wav and not args.capture_debug:
        raise KitRefused("--capture-wav needs --capture-debug DIR; nothing was read")


def register_kit_roster(database) -> list[dict]:
    """Mock-only (refuses before any write otherwise): demo roster plus the kit customers."""
    from .orders import OrderEngine
    from .provision import _readonly_mock_precheck, add_demo_customers, require_mock_seller
    _readonly_mock_precheck(database)
    add_demo_customers(database)
    with OrderEngine(database) as engine:
        require_mock_seller(engine)
        for telegram_id, username in KIT_CUSTOMERS:
            engine.upsert_customer(1, telegram_id, telegram_id, username)
        return engine.customer_roster(1)


class KeytermDeepgramFactory:
    """Per-session Deepgram adapters with roster keyterms (``VoiceConnection`` opt-in)."""

    wants_keyterms = True

    def __init__(self, api_key: str, *, adapter_cls=None, endpointing_ms=None):
        from .stt import DeepgramSTTAdapter
        self._api_key = api_key
        self._adapter_cls = adapter_cls or DeepgramSTTAdapter
        # M8B ``--dg-speech-final on``: Deepgram's endpointing equals the kit silence window, so its
        # ``speech_final`` fires after the same pause. ``None`` keeps the M8 URL unchanged.
        self._endpointing_ms = endpointing_ms

    def __repr__(self) -> str:  # never expose the key
        return "KeytermDeepgramFactory()"

    def __call__(self, _text, *, keyterms=()):
        extra = {} if self._endpointing_ms is None else {"endpointing_ms": self._endpointing_ms}
        return self._adapter_cls(self._api_key, model="nova-3", language="en", interim_results=True,
                                 mip_opt_out=True, keyterms=tuple(keyterms), numerals=True, **extra)


def build_app(args, *, environ=None):
    """Validate everything, then compose the mock-payment app. No network is contacted here."""
    environ = os.environ if environ is None else environ
    mode = environ.get("TILL_MODE")
    if mode not in (None, "", "mock"):
        raise KitRefused("The voice kit runs mock payments only; unset TILL_MODE or set it to mock")
    live = check_live_flags(args)
    check_capture_flags(args)
    from .provision import _readonly_mock_precheck
    try:
        _readonly_mock_precheck(args.database)  # read-only: refuse before reading keys or writing
    except RuntimeError as exc:
        raise KitRefused(str(exc)) from None
    from .voice_aliases import AliasStore
    voice = {"voice_endpoint_ms": args.endpoint_ms, "voice_aliases": AliasStore(args.aliases_file),
             "voice_capture_debug_dir": args.capture_debug, "voice_capture_wav": args.capture_wav}
    stack = args.voice_stack or "direct"
    if live and stack == "direct":
        from .charge_parser import ClaudeChargeParser
        from .voice_bench import LedgeredChargeParser
        deepgram_key = read_private_key_file(args.deepgram_key_file, "Deepgram key")
        claude_key = read_private_key_file(args.claude_key_file, "Anthropic key")
        # Every live parse spends against the persistent US$5.00 ledger shared with app.voice_bench.
        parser = LedgeredChargeParser(ClaudeChargeParser(claude_key, args.claude_model, effort=args.parser_effort))
        speech_final = args.dg_speech_final == "on"
        factory = KeytermDeepgramFactory(deepgram_key, endpointing_ms=args.endpoint_ms if speech_final else None)
        voice.update({"voice_parser": parser, "voice_stt_factory": factory, "verified_live_voice": True,
                      "voice_stack": "direct", "voice_stop_on_speech_final": speech_final})
        del deepgram_key, claude_key
    elif live:
        voice.update(openrouter_voice(args, read_private_key_file(args.openrouter_key_file, "OpenRouter key")))
    try:
        register_kit_roster(args.database)
    except RuntimeError as exc:
        raise KitRefused(str(exc)) from None
    from .config import AppConfig
    from .main import create_app
    origins = args.allowed_origin or ["http://127.0.0.1:5173", "http://localhost:5173"]
    config = AppConfig.from_env({"TILL_MODE": "mock", "DATABASE_PATH": str(args.database),
                                 "PUBLIC_BASE_URL": f"http://{HOST}:{args.port}",
                                 "ALLOWED_ORIGINS": ",".join(origins)})
    if not config.simulation:  # defence in depth: AppConfig must agree that this is mock
        raise KitRefused("The voice kit runs mock payments only")
    return create_app(config=config, **voice), live


def openrouter_voice(args, key: str, *, ledger_path=None, transport=None) -> dict:
    """Compose an OpenRouter stack (A, B or C). Every request spends against the shared ledger."""
    from . import openrouter as orr
    from .voice_spend import SpendGuard
    client = orr.OpenRouterClient(key, transport=transport, spend=SpendGuard(ledger_path))
    stack = args.voice_stack
    if stack == "or-gemini-audio":
        parser, factory = orr.AudioIntentOnlyParser(), orr.GeminiAudioFactory(client)
    else:
        model = orr.NOVA3 if stack == "or-nova3" else orr.PARAKEET
        parser = orr.OpenRouterIntentParser(client, args.intent_model or orr.DEFAULT_INTENT_MODEL)
        factory = orr.OpenRouterSTTFactory(client, model, keyterms=args.stt_keyterms == "on")
    return {"voice_parser": parser, "voice_stt_factory": factory, "verified_live_voice": True,
            "voice_stack": stack}


def describe_voice(args, live: bool) -> str:
    if not live:
        return "offline simulation only"
    stack = args.voice_stack or "direct"
    if stack == "direct":
        return (f"LIVE Deepgram + {args.claude_model} (effort {args.parser_effort}); paid API calls per utterance")
    if stack == "or-gemini-audio":
        models = "google/gemini-3.6-flash (audio)"
    else:
        stt = "deepgram/nova-3" if stack == "or-nova3" else "nvidia/parakeet-tdt-0.6b-v3"
        models = f"{stt} + {args.intent_model or DEFAULT_INTENT_MODEL}"
    return f"LIVE OpenRouter {stack}: {models}; paid API calls per utterance"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.voice_kit", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("serve",))
    parser.add_argument("--database", required=True, help="Existing provisioned MOCK database")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--allowed-origin", action="append", help="Browser origin (repeatable)")
    parser.add_argument("--enable-live-voice", action="store_true")
    parser.add_argument("--authorize-paid-api", action="store_true")
    parser.add_argument("--verified-audio-format", action="store_true")
    parser.add_argument("--claude-model")
    parser.add_argument("--deepgram-key-file")
    parser.add_argument("--claude-key-file")
    parser.add_argument("--parser-effort", choices=EFFORTS, default=DEFAULT_EFFORT)
    parser.add_argument("--voice-stack", choices=STACKS, help="Live stack (default direct, the M8 behaviour)")
    parser.add_argument("--openrouter-key-file")
    parser.add_argument("--intent-model", help="OpenRouter text intent model for or-nova3/or-parakeet")
    parser.add_argument("--endpoint-ms", type=int, default=DEFAULT_ENDPOINT_MS,
                        help="Silence window that ends listening, 400-1500 ms (default 700)")
    parser.add_argument("--stt-keyterms", choices=("on", "off"), help="Roster keyterms for OpenRouter STT")
    parser.add_argument("--dg-speech-final", choices=("on", "off"),
                        help="direct only: Deepgram endpointing equal to the window (M8C: no longer stops capture)")
    parser.add_argument("--capture-debug", metavar="DIR",
                        help="Write one capture-stats JSON per voice session to DIR (mode 0600; no audio)")
    parser.add_argument("--capture-wav", action="store_true",
                        help="With --capture-debug: also write each session's WAV (mode 0600)")
    parser.add_argument("--aliases-file", help="Ask Till aliases (default ~/.till/aliases.json)")
    return parser.parse_args(argv)


def main(argv=None, *, runner=None, environ=None) -> int:
    args = parse_args(argv)
    if not 1 <= args.port <= 65535:
        print("BLOCKED: --port must be 1-65535", file=sys.stderr)
        return 2
    try:
        app, live = build_app(args, environ=environ)
    except KitRefused as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception:
        # No traceback, provider text, path or key echo from kit startup.
        print("BLOCKED: voice kit setup failed; check the mock database and docs/57.", file=sys.stderr)
        return 2
    debug = ""
    if args.capture_debug:
        debug = "; capture stats" + (" and WAV" if args.capture_wav else "") + " written locally (mode 0600)"
    print("SIMULATION payments (mock chain, mock Telegram). Voice: " + describe_voice(args, live)
          + f"; silence window {args.endpoint_ms} ms{debug}. Listening on http://{HOST}:{args.port}")
    if runner is None:
        import uvicorn
        runner = uvicorn.run
    runner(app, host=HOST, port=args.port, workers=1, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
