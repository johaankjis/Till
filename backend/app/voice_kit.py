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
    live_inputs = (args.authorize_paid_api, args.verified_audio_format, args.claude_model,
                   args.deepgram_key_file, args.claude_key_file)
    if not args.enable_live_voice:
        if any(live_inputs):
            raise KitRefused("Live voice options were given without --enable-live-voice; nothing was read")
        return False
    if not (args.authorize_paid_api and args.verified_audio_format and args.claude_model
            and args.deepgram_key_file and args.claude_key_file):
        raise KitRefused("Live voice needs --authorize-paid-api --verified-audio-format --claude-model "
                         "--deepgram-key-file and --claude-key-file; nothing was read")
    if args.claude_model not in ALLOWED_MODELS:
        raise KitRefused("--claude-model must be claude-opus-5-5 or claude-haiku-5-5")
    return True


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

    def __init__(self, api_key: str, *, adapter_cls=None):
        from .stt import DeepgramSTTAdapter
        self._api_key = api_key
        self._adapter_cls = adapter_cls or DeepgramSTTAdapter

    def __repr__(self) -> str:  # never expose the key
        return "KeytermDeepgramFactory()"

    def __call__(self, _text, *, keyterms=()):
        return self._adapter_cls(self._api_key, model="nova-3", language="en", interim_results=True,
                                 mip_opt_out=True, keyterms=tuple(keyterms), numerals=True)


def build_app(args, *, environ=None):
    """Validate everything, then compose the mock-payment app. No network is contacted here."""
    environ = os.environ if environ is None else environ
    mode = environ.get("TILL_MODE")
    if mode not in (None, "", "mock"):
        raise KitRefused("The voice kit runs mock payments only; unset TILL_MODE or set it to mock")
    live = check_live_flags(args)
    from .provision import _readonly_mock_precheck
    try:
        _readonly_mock_precheck(args.database)  # read-only: refuse before reading keys or writing
    except RuntimeError as exc:
        raise KitRefused(str(exc)) from None
    voice = {}
    if live:
        from .charge_parser import ClaudeChargeParser
        from .voice_bench import LedgeredChargeParser
        deepgram_key = read_private_key_file(args.deepgram_key_file, "Deepgram key")
        claude_key = read_private_key_file(args.claude_key_file, "Anthropic key")
        # Every live parse spends against the persistent US$5.00 ledger shared with app.voice_bench.
        parser = LedgeredChargeParser(ClaudeChargeParser(claude_key, args.claude_model, effort=args.parser_effort))
        voice = {"voice_parser": parser,
                 "voice_stt_factory": KeytermDeepgramFactory(deepgram_key), "verified_live_voice": True}
        del deepgram_key, claude_key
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
    print("SIMULATION payments (mock chain, mock Telegram). Voice: "
          + (f"LIVE Deepgram + {args.claude_model} (effort {args.parser_effort}); paid API calls per utterance"
             if live else "offline simulation only")
          + f". Listening on http://{HOST}:{args.port}")
    if runner is None:
        import uvicorn
        runner = uvicorn.run
    runner(app, host=HOST, port=args.port, workers=1, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
