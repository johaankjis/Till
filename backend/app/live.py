"""Explicit operator-only testnet setup. No network/secret access without authorization.

Run `python -m app.live --help`. Credentials are supplied as protected files,
never command-line values or discovered environment variables. Default ASGI app
and offline fallback remain credential-free. This module does not sign or send
wallet transfers, create tunnels or install tools. Webhook registration is a separate explicitly authorized command.

Provisioning is two-phase (docs/39 §3.3): ``provision-plan`` is read-only, creates no
file and prints the disclosure and the exact ``--confirm-boundary <head_lt>:<plan_digest>``
value; ``provision --confirm-boundary ...`` recaptures, refuses any difference and
publishes a new database atomically (``app.provision.provision_testnet_database``).

M11 (docs/84): additional merchants on an existing verified testnet database, operator only:
``merchant-plan --name N --wallet W --timezone Z`` is read-only (database opened read-only,
one paced capture of the new receiver) and prints ``--confirm-merchant <head_lt>:<approval_digest>``;
``merchant-provision ... --confirm-merchant ...`` recaptures, refuses any difference and commits the
merchant, its audited boundary, checkpoint and console key in one transaction. ``merchants``,
``merchant-key``, ``suspend``, ``activate`` and ``pair``/``revoke --merchant ID`` are local only.

M12 (docs/88 §3.A/B): ``provision``, ``merchant-provision``, ``merchant-key``, ``suspend`` and ``activate``
append a persistent provisioning audit row (schema v7) in the same transaction as the change, with the
configuration provenance (config file SHA-256, network, app commit if known, operator flag names; never
a secret, key or key hash). ``audit`` lists those rows (local only). ``diagnose`` and ``serve`` also print
a per-merchant readiness table on stderr (audit state, watcher eligibility, checkpoint present).
"""
import argparse
import json
from pathlib import Path
import re
import sys

from .config import AppConfig, TESTNET_DEMO
from .readiness import (check_database_alignment, database_readiness_text, format_merchant_readiness,
                        merchant_readiness_rows, readiness_report)


def load_config(path):
    return load_config_with_digest(path)[0]


def load_config_with_digest(path):
    """The validated testnet configuration and the SHA-256 of the exact bytes it was parsed from."""
    from .provisioning_audit import config_sha256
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
    return config, config_sha256(raw)


def operator_context(action, config, digest, argv):
    """M12: the provisioning audit context of one operator command (flag NAMES only, never values)."""
    from .provisioning_audit import OperatorContext, flags_from_argv, resolve_app_commit
    return OperatorContext(action=action, config_sha256=digest, config_network=config.network,
                           app_commit=resolve_app_commit(), operator_flags=flags_from_argv(argv))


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


def format_merchant_plan(plan):
    """Operator-facing additional-merchant plan: boundary facts, merchant details, approval value."""
    approval = plan['approval']
    lines = ['TESTNET ADDITIONAL MERCHANT PLAN (read-only; nothing was written)',
             f'merchant: {approval["display_name"]} ({approval["timezone"]})']
    boundary_text = format_plan(plan['capture']).splitlines()[1:-1]  # facts, without the bootstrap value
    lines += [line for line in boundary_text if not line.startswith('All rows above')]
    lines.append(f'database state: {approval["database_state"]}')
    lines.append(f'approval digest: {plan["approval_digest"]}')
    lines.append('All pre-Till rows above are excluded from Till forever: no payment, disposition or allocation.')
    lines.append('Till never receives a seed phrase or private key; only this receiving address is watched.')
    lines.append(f'To provision exactly this merchant: --confirm-merchant {plan["confirmation"]}')
    return '\n'.join(lines)


def _merchant_command(args, config, chain, audit=None):
    from datetime import datetime, timezone
    from .boundary import CaptureRefused
    from .merchants import MerchantError, onboarding_payload, wallet_short
    from .provision import plan_merchant, provision_merchant
    clock = lambda: datetime.now(timezone.utc)  # noqa: E731
    try:
        if args.command == 'merchant-plan':
            print(format_merchant_plan(plan_merchant(config, chain, args.name, args.wallet, args.timezone,
                                                     clock=clock)))
            return 0
        result = provision_merchant(config, chain, args.name, args.wallet, args.timezone, args.confirm_merchant,
                                    clock=clock, key_file=args.key_file, audit=audit)
    except MerchantError as exc:
        print(f'BLOCKED ({exc.code}): {exc.message} Nothing was provisioned.', file=sys.stderr)
        return 2
    except CaptureRefused as exc:
        print(f'BLOCKED ({exc.reason_code}): {exc} Nothing was provisioned; no row was changed.', file=sys.stderr)
        return 2
    m = result['merchant']
    print(f'TESTNET merchant {m["id"]} provisioned: {m["display_name"]} · {wallet_short(m["wallet_address"])} · '
          f'{m["timezone"]} · {onboarding_payload(m["onboarding_slug"])}; {result["boundary"]["summary"]}; '
          f'boundary {result["boundary"]["kind"]}, digest {result["boundary"]["boundary_digest"]}.')
    if result['key_file']:
        print(f'Merchant console key written once to {result["key_file"]} (mode 0600). Till stores only its hash.')
    else:
        print('Merchant console key (shown ONCE; Till stores only its hash):', result['merchant_key'])
    if audit is not None:
        print('Provisioning audit recorded in the same transaction (merchant-provision); list it with audit.')
    print(f'Next: pair --merchant {m["id"]}. The running server starts watching it at its next poll.')
    return 0


def format_audit(records):
    """``audit``: one line per provisioning audit row (no secrets exist in them)."""
    lines = ['id\trecorded_at\taction\tmerchant\tverification\tboundary\thead_lt\tplan/approval\tconfig_sha256\t'
             'app_commit\tflags']
    for r in records:
        bound = r['approval_digest'] or r['plan_digest'] or '-'
        lines.append(f'{r["id"]}\t{r["recorded_at"]}\t{r["action"]}\t{r["seller_id"]}\t{r["verification"]}\t'
                     f'{r["boundary_kind"] or "-"}\t{r["head_tx_lt"] or "-"}\t{bound[:16]}\t'
                     f'{(r["config_sha256"] or "-")[:16]}\t{(r["app_commit"] or "-")[:12]}\t'
                     f'{",".join(r["operator_flags"]) or "-"}')
    if not records:
        lines.append('(no provisioning audit records)')
    return '\n'.join(lines)


def _local_merchant_command(args, config, operator=None):
    """Local operator commands on the provisioned testnet database (no service, no credential)."""
    from .merchants import (MerchantError, STATUS_ACTIVE, STATUS_SUSPENDED, key_hash, new_key, onboarding_payload,
                            wallet_short)
    from .orders import OrderEngine
    from .auth import Auth
    if not Path(config.database_path).is_file():
        raise ValueError('Provision this testnet database first')
    with OrderEngine(config.database_path) as engine:
        check_database_alignment(config, engine)
        sid = args.merchant
        audit = None
        if operator is not None and args.command in ('merchant-key', 'suspend', 'activate'):
            audit = operator(args.command)
        if args.command == 'audit':
            print(format_audit(engine.provisioning_audit(None if args.merchant_given is False else sid)))
            return 0
        if args.command != 'merchants':
            engine.merchant(sid)
            # Review F-1: one rule for every merchant, seller 1 included. Credentials are never issued
            # for an unverified receiver; revoke, suspend and activate stay available as safety actions.
            if args.command in ('pair', 'merchant-key') and engine.receiver_audit_state(sid) == engine.UNVERIFIED:
                if audit is not None:  # M12: a refused key rotation is recorded (documented in provisioning_audit)
                    engine.record_provisioning_refusal(sid, audit, 'receiver_unverified')
                raise ValueError('That merchant has no audited testnet boundary')
        if args.command == 'merchants':
            for m in engine.merchants():
                audited = {'audited': 'audited', 'legacy_unattested': 'legacy-unattested'}.get(
                    engine.receiver_audit_state(m['id']), 'UNVERIFIED')
                print(f'{m["id"]}\t{m["display_name"]}\t{wallet_short(m["wallet_address"])}\t{m["timezone"]}\t'
                      f'{m["status"]}\t{audited}\t{onboarding_payload(m["onboarding_slug"])}')
        elif args.command == 'pair':
            print(f'TESTNET DEMO — one-use pairing code for merchant {sid} (5 minutes):',
                  Auth(engine).issue_pairing_code(sid))
        elif args.command == 'revoke':
            Auth(engine).revoke_all(sid)
            print(f'Sessions of merchant {sid} revoked.')
        elif args.command == 'merchant-key':
            if args.key_file and Path(args.key_file).exists():
                raise ValueError('The key file already exists; choose a new path')
            from .provision import commit_with_key_file
            key = new_key()
            # The key file is durable BEFORE the rotation commits; a failed write rotates nothing.
            commit_with_key_file(args.key_file or None, key,
                                 lambda: engine.set_merchant_key(sid, key_hash(key), audit=audit))
            print(f'Merchant {sid}: a new console key replaces any previous one (the old key stops working).')
            if args.key_file:
                print(f'Merchant key written once to {args.key_file} (mode 0600). Till stores only its hash.')
            else:
                print('Merchant key (shown ONCE; Till stores only its hash):', key)
        else:
            status = STATUS_SUSPENDED if args.command == 'suspend' else STATUS_ACTIVE
            try:
                merchant = engine.set_merchant_status(sid, status, audit=audit)
            except MerchantError as exc:
                raise ValueError(exc.message) from None
            print(f'Merchant {merchant["id"]}: {merchant["status"]} (orders, payments and history are kept).')
    return 0


def _provision_command(args, config, chain, audit=None):
    from datetime import datetime, timezone
    from .boundary import CaptureRefused
    from .provision import plan_testnet, provision_testnet_database
    clock = lambda: datetime.now(timezone.utc)  # noqa: E731
    try:
        if args.command == 'provision-plan':
            print(format_plan(plan_testnet(config, chain, clock=clock)))
            return 0
        Path(config.database_path).parent.mkdir(parents=True, exist_ok=True)
        summary = provision_testnet_database(config, chain, args.confirm_boundary, clock=clock, audit=audit)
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
                                            'set-webhook', 'webhook-info', 'merchant-plan', 'merchant-provision',
                                            'merchants', 'merchant-key', 'suspend', 'activate', 'backup-check',
                                            'audit'))
    parser.add_argument('--config', required=True, help='Public settings JSON; no secrets')
    parser.add_argument('--authorize-live-services', action='store_true', help='Operator approval for testnet reads and Telegram delivery')
    parser.add_argument('--authorize-webhook-write', action='store_true')
    parser.add_argument('--confirm-boundary', help='provision: <head_lt>:<plan_digest> exactly as printed by provision-plan')
    parser.add_argument('--merchant', type=int, default=None,
                        help='pair, revoke, merchant-key, suspend, activate (default 1); audit: only this merchant')
    parser.add_argument('--name', help='merchant-plan/-provision: display name')
    parser.add_argument('--wallet', help='merchant-plan/-provision: testnet RECEIVING address only (never a seed phrase or key)')
    parser.add_argument('--timezone', help='merchant-plan/-provision: IANA time zone, e.g. Europe/London')
    parser.add_argument('--confirm-merchant', help='merchant-provision: <head_lt>:<approval_digest> exactly as printed by merchant-plan')
    parser.add_argument('--key-file', help='merchant-provision, merchant-key: write the console key to this NEW file (0600)')
    parser.add_argument('--backup', help='backup-check: the verified backup file to compare with the live database')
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
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    args.merchant_given = args.merchant is not None
    if args.merchant is None:
        args.merchant = 1
    # Gate before reading any file, including public config. Diagnose has no I/O beyond that file.
    if args.command in ('serve', 'provision-plan', 'provision', 'set-webhook', 'webhook-info', 'merchant-plan',
                        'merchant-provision') \
            and not args.authorize_live_services:
        print('BLOCKED: obtain operator approval, then pass --authorize-live-services. No files or services accessed.', file=sys.stderr)
        return 2
    if args.command == 'provision' and not args.confirm_boundary:
        print('BLOCKED: provision requires --confirm-boundary <head_lt>:<plan_digest> from a reviewed '
              'provision-plan; no files or services accessed.', file=sys.stderr)
        return 2
    if args.command == 'merchant-provision' and not args.confirm_merchant:
        print('BLOCKED: merchant-provision requires --confirm-merchant <head_lt>:<approval_digest> from a reviewed '
              'merchant-plan; no files or services accessed.', file=sys.stderr)
        return 2
    if args.command in ('merchant-plan', 'merchant-provision'):
        # Inputs first: key material, invalid wallets, names or zones never reach a file or service.
        from .merchants import MerchantError
        from .provision import _merchant_inputs
        try:
            _merchant_inputs(args.name, args.wallet, args.timezone)
        except MerchantError as exc:
            print(f'BLOCKED ({exc.code}): {exc.message} No files or services accessed.', file=sys.stderr)
            return 2
    if args.command == 'set-webhook' and not args.authorize_webhook_write:
        print('BLOCKED: webhook registration requires separate --authorize-webhook-write approval; no files accessed.', file=sys.stderr)
        return 2
    if args.enable_live_voice and not (args.authorize_paid_api and args.verified_audio_format and args.claude_model):
        print('BLOCKED: live voice needs paid-API approval, measured audio-format acknowledgement and an explicit API model.', file=sys.stderr)
        return 2
    try:
        config, config_digest = load_config_with_digest(args.config)

        def operator(action):
            return operator_context(action, config, config_digest, raw_argv)
        if args.command == 'diagnose':
            print(json.dumps(readiness_report(config), indent=2))
            # M12: per-merchant table on stderr (stdout stays the unchanged JSON report).
            print(database_readiness_text(config), file=sys.stderr)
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
        if args.command == 'backup-check':
            from .provision import compare_backup
            try:
                result = compare_backup(config.database_path, args.backup, expected_receiver=config.canonical_receiver)
            except ValueError as exc:
                print(f'BLOCKED (backup_refused): {exc}. Do not restore it.', file=sys.stderr)
                return 2
            print(json.dumps(result, indent=2))
            if not result['safe_to_restore_without_loss']:
                print('WARNING: restoring this backup would discard or roll back the live data counted above. Restore '
                      'only while Till is stopped, with the matching binary, after an explicit operator decision.',
                      file=sys.stderr)
                return 3
            return 0
        from .orders import OrderEngine
        from .auth import Auth
        if args.command in ('pair', 'revoke') and args.merchant == 1:
            if not Path(config.database_path).is_file():
                raise ValueError('Provision this testnet database first')
            with OrderEngine(config.database_path) as engine:
                check_database_alignment(config, engine)
                if args.command == 'pair':
                    if engine.receiver_audit_state(1) == engine.UNVERIFIED:  # review F-1
                        raise ValueError('That merchant has no audited testnet boundary')
                    print('TESTNET DEMO — one-use pairing code (5 minutes):', Auth(engine).issue_pairing_code())
                else:
                    Auth(engine).revoke_all()
                    print('Seller sessions revoked.')
            return 0
        if args.command in ('pair', 'revoke', 'merchants', 'merchant-key', 'suspend', 'activate', 'audit'):
            return _local_merchant_command(args, config, operator)
        if args.command in ('merchant-plan', 'merchant-provision'):
            # Local preflight (read-only) before any credential is read or service contacted.
            from .boundary import CaptureRefused
            from .merchants import MerchantError
            from .provision import merchant_preflight, parse_merchant_confirmation
            try:
                if args.command == 'merchant-provision':
                    parse_merchant_confirmation(args.confirm_merchant)
                    if args.key_file and Path(args.key_file).exists():
                        raise CaptureRefused('key_file_exists', 'the key file already exists; choose a new path')
                merchant_preflight(config, args.name, args.wallet, args.timezone)
            except MerchantError as exc:
                print(f'BLOCKED ({exc.code}): {exc.message} No services accessed.', file=sys.stderr)
                return 2
            except CaptureRefused as exc:
                print(f'BLOCKED ({exc.reason_code}): {exc} No services accessed; no row was changed.', file=sys.stderr)
                return 2
        # Ensure existing database cannot be mistaken for a fresh live receiver.
        if args.command in ('merchant-plan', 'merchant-provision'):
            pass  # the existing verified database was checked read-only above
        elif args.command == 'serve':
            if not Path(config.database_path).is_file():
                raise ValueError('Provision this testnet database first')
            with OrderEngine(config.database_path) as engine:
                check_database_alignment(config, engine)
                with engine.transaction() as conn:  # M12: startup readiness table (stderr)
                    rows = merchant_readiness_rows(conn, testnet=True)
            print(format_merchant_readiness(rows, heading='MERCHANT READINESS at startup (local state; the watcher '
                                                          'polls only eligible merchants)'), file=sys.stderr)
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
            return _provision_command(args, config, chain,
                                      operator('provision') if args.command == 'provision' else None)
        if args.command in ('merchant-plan', 'merchant-provision'):
            return _merchant_command(args, config, chain,
                                     operator('merchant-provision') if args.command == 'merchant-provision' else None)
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
