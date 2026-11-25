"""Explicit operator-only testnet setup. No network/secret access without authorization.

Run `python -m app.live --help`. Credentials are supplied as protected files,
never command-line values or discovered environment variables. Default ASGI app
and offline fallback remain credential-free. This module does not sign or send
wallet transfers, create tunnels or install tools. Webhook registration is a separate explicitly authorized command.

Provisioning is two-phase (docs/39 §3.3): ``provision-plan`` is read-only, creates no
file and prints the disclosure and the exact ``--confirm-boundary <head_lt>:<plan_digest>``
value; ``provision --confirm-boundary ...`` recaptures, refuses any difference and
publishes a new database atomically (``app.provision.provision_testnet_database``).
"""
import argparse
import json
from pathlib import Path
import re
import sys

from .config import AppConfig, TESTNET_DEMO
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


def format_plan(capture):
    """Operator-facing plan text: observed facts and the exact acknowledgement value.

    Prints identities, counts and per-row observed categories only; never raw
    evidence JSON, credentials or customer data.
    """
    d = capture.disclosure
    lines = ['TESTNET PROVISIONING PLAN (read-only; no database was created)',
             f'receiver: {capture.receiver}',
             f'boundary kind: {capture.kind}']
    if capture.head is None:
        lines.append('head: none (empty account; no pre-Till history)')
    else:
        lines.append(f'head LT: {capture.head[1]}')
        lines.append(f'head hash: {capture.head[0]}')
    lines.append(f'pre-Till rows retained and excluded: {d["row_count"]} (complete chain to the zero predecessor)')
    for name, value in d['categories'].items():
        if value:
            lines.append(f'  observed {name}: {value}')
    lines.append(f'observed positive incoming credit: {d["positive_credit_rows"]} row(s), '
                 f'{d["positive_credit_nano"]} nano (disclosed only; never a payment, allocation or sale)')
    for row in d['rows']:
        credit = row['incoming_credit_nano'] if row['incoming_credit_nano'] is not None else 'not reported'
        lines.append(f'  LT {row["tx_lt"]}: credit {credit}; {", ".join(row["categories"]) or "-"}')
    lines.append(f'plan digest: {capture.plan_digest}')
    lines.append('All rows above are excluded from Till forever: no payment, disposition or allocation.')
    lines.append(f'To provision exactly this boundary: --confirm-boundary {capture.confirmation}')
    return '\n'.join(lines)


def webhook_admin(config, token, *, secret=None):
    """Fixed-host, redirect/proxy-refusing operator check/setup; safe summary only."""
    import urllib.request
    from .telegram import _telegram_urlopen
    method = 'getWebhookInfo' if secret is None else 'setWebhook'
    url = config.public_base_url.rstrip('/') + '/telegram/webhook'
    payload = {} if secret is None else {'url': url, 'secret_token': secret, 'allowed_updates': ['message']}
    request = urllib.request.Request('https://api.telegram.org/bot' + token + '/' + method,
                                     data=json.dumps(payload).encode(), method='POST',
                                     headers={'Content-Type': 'application/json'})
    with _telegram_urlopen(request, timeout=10) as response:
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError('Telegram response exceeds size bound')
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get('ok') is not True:
        raise ValueError('Telegram setup request was rejected')
    if secret is not None:
        if data.get('result') is not True:
            raise ValueError('Telegram webhook registration was not accepted')
        return {'status': 'configured', 'scope': 'Webhook registration accepted; actual delivery remains unverified'}
    info = data.get('result')
    if not isinstance(info, dict):
        raise ValueError('Telegram webhook diagnostic is malformed')
    pending = info.get('pending_update_count')
    return {'status': 'checked', 'url_matches_config': info.get('url') == url,
            'pending_update_count': pending if type(pending) is int else None,
            'has_delivery_error': bool(info.get('last_error_message')),
            'scope': 'Webhook configuration only; no customer or credential details returned'}


def _provision_command(args, config, chain):
    from datetime import datetime, timezone
    from .boundary import CaptureRefused
    from .provision import plan_testnet, provision_testnet_database
    clock = lambda: datetime.now(timezone.utc)  # noqa: E731
    try:
        if args.command == 'provision-plan':
            print(format_plan(plan_testnet(config, chain, clock=clock)))
            return 0
        Path(config.database_path).parent.mkdir(parents=True, exist_ok=True)
        summary = provision_testnet_database(config, chain, args.confirm_boundary, clock=clock)
    except CaptureRefused as exc:
        # Stable reason code and safe text only (no provider body, credential or path).
        print(f'BLOCKED ({exc.reason_code}): {exc} No database was provisioned; no checkpoint was set or reset.',
              file=sys.stderr)
        return 2
    print(f'Testnet receiver provisioned: {summary["summary"]}; boundary {summary["kind"]}, '
          f'digest {summary["boundary_digest"]}. Keep this database permanently; run pair next.')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('diagnose', 'provision-plan', 'provision', 'pair', 'revoke', 'serve',
                                            'set-webhook', 'webhook-info'))
    parser.add_argument('--config', required=True, help='Public settings JSON; no secrets')
    parser.add_argument('--authorize-live-services', action='store_true', help='Operator approval for testnet reads and Telegram delivery')
    parser.add_argument('--authorize-webhook-write', action='store_true')
    parser.add_argument('--confirm-boundary', help='provision: <head_lt>:<plan_digest> exactly as printed by provision-plan')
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
    if args.command in ('serve', 'provision-plan', 'provision', 'set-webhook', 'webhook-info') \
            and not args.authorize_live_services:
        print('BLOCKED: obtain operator approval, then pass --authorize-live-services. No files or services accessed.', file=sys.stderr)
        return 2
    if args.command == 'provision' and not args.confirm_boundary:
        print('BLOCKED: provision requires --confirm-boundary <head_lt>:<plan_digest> from a reviewed '
              'provision-plan; no files or services accessed.', file=sys.stderr)
        return 2
    if args.command == 'set-webhook' and not args.authorize_webhook_write:
        print('BLOCKED: webhook registration requires separate --authorize-webhook-write approval; no files accessed.', file=sys.stderr)
        return 2
    if args.enable_live_voice and not (args.authorize_paid_api and args.verified_audio_format and args.claude_model):
        print('BLOCKED: live voice needs paid-API approval, measured audio-format acknowledgement and an explicit API model.', file=sys.stderr)
        return 2
    try:
        config = load_config(args.config)
        if args.command == 'diagnose':
            print(json.dumps(readiness_report(config), indent=2))
            return 0
        if args.command in ('set-webhook', 'webhook-info'):
            token = secret_file(args.telegram_token_file, 'Telegram bot token')
            secret = None
            if args.command == 'set-webhook':
                secret = secret_file(args.webhook_secret_file, 'Telegram webhook secret')
                if not re.fullmatch(r'[A-Za-z0-9_-]{32,256}', secret):
                    raise ValueError('Webhook secret must be 32-256 URL-safe characters')
            print(json.dumps(webhook_admin(config, token, secret=secret)))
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
            from .provision import existing_paths
            if existing_paths(Path(config.database_path)):
                raise ValueError('Provisioning requires a new database path; preserve existing databases and checkpoints')
            if args.command == 'provision':
                from .boundary import parse_confirmation
                parse_confirmation(args.confirm_boundary)
        from .watcher import ToncenterClient
        key = secret_file(args.toncenter_key_file, 'Toncenter key') if args.toncenter_key_file else None
        chain = ToncenterClient(api_key=key)
        if args.command in ('provision-plan', 'provision'):
            return _provision_command(args, config, chain)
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
