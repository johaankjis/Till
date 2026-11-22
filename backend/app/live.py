"""Explicit operator-only testnet setup. No network/secret access without authorization.

Run `python -m app.live --help`. Credentials are supplied as protected files,
never command-line values or discovered environment variables. Default ASGI app
and offline fallback remain credential-free. This module does not sign or send
wallet transfers, create tunnels, configure Telegram webhooks or install tools.
"""
import argparse
import json
from pathlib import Path
import re
import sys

from .config import AppConfig, TESTNET_DEMO
from .contracts import Checkpoint
from .readiness import check_database_alignment, readiness_report


def load_config(path):
    try:
        raw = Path(path).read_bytes()
        if len(raw) > 16384:
            raise ValueError()
        mapping = json.loads(raw)
        if not isinstance(mapping, dict):
            raise ValueError()
        config = AppConfig.from_env(mapping)
    except (OSError, ValueError, TypeError):
        raise ValueError("Supply a valid public configuration JSON file; check docs/21-live-demo-setup.md") from None
    if config.mode != TESTNET_DEMO:
        raise ValueError("This entrypoint requires testnet-demo; use app.main:app for offline fallback")
    return config


def secret_file(path, label):
    """Read only an explicitly provided private regular file; return no input in errors."""
    import os
    import stat
    descriptor = None
    try:
        if not path:
            raise ValueError()
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 4096:
            raise ValueError()
        with os.fdopen(descriptor, 'r', encoding='utf-8') as handle:
            descriptor = None
            value = handle.read(4097).strip()
        if not value or len(value) > 4096 or any(c.isspace() or not c.isprintable() for c in value):
            raise ValueError()
        return value
    except (OSError, UnicodeError, ValueError):
        raise ValueError(f"Provide {label} in an explicit private regular file (chmod 600); never in a URL or command argument") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def capture_checkpoint(client, receiver):
    """Capture only a verified account head; an empty response is an explicit empty boundary."""
    from .watcher import row_identity, inspect_history_window
    from .payments import canonical_address
    rows = client.fetch_page(receiver, limit=1)
    if not isinstance(rows, list) or len(rows) > 1:
        raise ValueError("Testnet head response is invalid; no checkpoint was provisioned")
    if not rows:
        return Checkpoint(None, None)
    try:
        row = rows[0]
        if canonical_address(row.get('account')) != receiver:
            raise ValueError()
        if inspect_history_window(rows, receiver):
            raise ValueError()
        tx_hash, tx_lt = row_identity(row)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Testnet head identity is invalid; no checkpoint was provisioned") from None
    return Checkpoint(tx_hash, tx_lt)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('diagnose', 'provision', 'pair', 'revoke', 'serve'))
    parser.add_argument('--config', required=True, help='Public settings JSON; no secrets')
    parser.add_argument('--authorize-live-services', action='store_true', help='Operator approval for testnet reads and Telegram delivery')
    parser.add_argument('--telegram-token-file')
    parser.add_argument('--webhook-secret-file')
    parser.add_argument('--toncenter-key-file')
    parser.add_argument('--enable-live-voice', action='store_true')
    parser.add_argument('--authorize-paid-api', action='store_true')
    parser.add_argument('--verified-audio-format', action='store_true')
    parser.add_argument('--deepgram-key-file')
    parser.add_argument('--claude-key-file')
    parser.add_argument('--claude-model')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args(argv)
    # Gate before reading any file, including public config. Diagnose has no I/O beyond that file.
    if args.command in ('serve', 'provision') and not args.authorize_live_services:
        print('BLOCKED: obtain operator approval, then pass --authorize-live-services. No files or services accessed.', file=sys.stderr)
        return 2
    if args.enable_live_voice and not (args.authorize_paid_api and args.verified_audio_format and args.claude_model):
        print('BLOCKED: live voice needs paid-API approval, measured audio-format acknowledgement and an explicit API model.', file=sys.stderr)
        return 2
    try:
        config = load_config(args.config)
        if args.command == 'diagnose':
            print(json.dumps(readiness_report(config), indent=2))
            return 0
        from .orders import OrderEngine
        from .auth import Auth
        if args.command in ('pair', 'revoke'):
            if not Path(config.database_path).is_file():
                raise ValueError('Provision this testnet database first')
            with OrderEngine(config.database_path) as engine:
                check_database_alignment(config, engine)
                if args.command == 'pair':
                    print('TESTNET DEMO — one-use pairing code (5 minutes):', Auth(engine).issue_pairing_code())
                else:
                    Auth(engine).revoke_all()
                    print('Seller sessions revoked.')
            return 0
        # Ensure existing database cannot be mistaken for a fresh live receiver.
        if args.command == 'serve':
            if not Path(config.database_path).is_file():
                raise ValueError('Provision this testnet database first')
            with OrderEngine(config.database_path) as engine:
                check_database_alignment(config, engine)
        else:
            # Check provisioning state before contacting a service or reading credentials.
            if Path(config.database_path).exists():
                raise ValueError('Provisioning requires a new database path; preserve existing databases and checkpoints')
        from .watcher import ToncenterClient
        key = secret_file(args.toncenter_key_file, 'Toncenter key') if args.toncenter_key_file else None
        chain = ToncenterClient(api_key=key)
        if args.command == 'provision':
            from .provision import provision_testnet
            checkpoint = capture_checkpoint(chain, config.canonical_receiver)
            Path(config.database_path).parent.mkdir(parents=True, exist_ok=True)
            with OrderEngine(config.database_path) as engine:
                provision_testnet(engine, config, checkpoint)
            print('Testnet receiver and captured history boundary provisioned. Keep this database permanently; run pair next.')
            return 0
        from .telegram import TelegramHTTPTransport
        if not args.telegram_token_file or not args.webhook_secret_file:
            raise ValueError('Provide both Telegram bot token and webhook secret file arguments')
        token = secret_file(args.telegram_token_file, 'Telegram bot token')
        hook = secret_file(args.webhook_secret_file, 'Telegram webhook secret')
        if not re.fullmatch(r'[A-Za-z0-9_-]{32,256}', hook):
            raise ValueError('Webhook secret must be 32-256 URL-safe alphanumeric, underscore or hyphen characters')
        voice = {}
        if args.enable_live_voice:
            from .stt import DeepgramSTTAdapter
            from .charge_parser import ClaudeChargeParser
            dg = secret_file(args.deepgram_key_file, 'Deepgram key')
            claude = secret_file(args.claude_key_file, 'Anthropic key')
            voice = {'voice_parser': ClaudeChargeParser(claude, args.claude_model),
                     'voice_stt_factory': lambda text: DeepgramSTTAdapter(dg), 'verified_live_voice': True}
        from .main import create_app
        app = create_app(config=config, chain_client=chain, telegram_transport=TelegramHTTPTransport(token),
                         webhook_secret=hook, live_services_authorized=True, **voice)
        import uvicorn
        uvicorn.run(app, host='127.0.0.1', port=args.port, workers=1, access_log=False)
        return 0
    except Exception:
        # No traceback/provider text/path/token echo from operator startup.
        print('BLOCKED: configuration, database or provider setup failed. Check public config with diagnose, private file permissions and docs/21-live-demo-setup.md; no checkpoint is reset.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
