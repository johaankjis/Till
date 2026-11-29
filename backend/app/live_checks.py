"""Explicitly authorized, bounded live adapter checks (Milestone 4).

Contract: docs/19-milestone-4-contracts.md ("Adapter and composition
interfaces") and docs/20-live-adapter-checks.md (operator procedures and
status definitions). Ownership: OpenCode M4 (adapters/live_checks).

Safety model, enforced before any file/credential/network access:

* Every check that would read a secret or touch the network is BLOCKED
  until the operator passes the explicit authorization flags. The default
  command blocks every such check and reads no file, reads no environment
  variable and performs no network access. This module never reads the
  environment at all: every input is an explicit argument.
* Secrets are never accepted as command arguments and never discovered;
  the Telegram token is read from an operator-supplied file, and only
  after network authorization. Tokens/keys never appear in any report,
  reason or exception surfaced here.
* The Telegram read-only account check (``getMe``) is distinct from the
  send/edit check: sending or editing one test message requires a separate
  explicit send authorization (``--authorize-send``). A read-only account
  diagnostic never establishes delivery acceptance.
* The TON check reads only through the fixed testnet Toncenter client
  (:class:`watcher.ToncenterClient`: pinned testnet v3 endpoint, redirects
  refused, bounded time/response size). It is anonymous: an access refusal
  (401/403) is reported as failed and authenticated use is never attempted.
  The check has no engine, database or checkpoint access at all -- it cannot
  reset, advance or provision a checkpoint, cannot allocate payments and
  cannot accept a transaction. Unsupported records are reported as findings
  and never silently accepted.
* The Deepgram check performs NO network call and reads NO key: live STT
  verification requires separately approved paid API calls and stays
  blocked in this command. It validates static adapter configuration only.

Result statuses (precise definitions in docs/20):

* ``blocked``: not executed; an authorization or prerequisite is missing.
  Nothing was read or contacted for this check.
* ``passed``: executed within its declared scope and succeeded. The
  ``scope`` field states exactly what this proves -- never more.
* ``failed``: executed (or validated) and received a definitive negative
  result: access refused, configuration rejected, or findings that would
  block live operation.
* ``error``: could not complete (transport failure, malformed response);
  no readiness claim either way.

Exit codes: 0 all requested checks passed; 1 at least one failed/errored;
2 at least one requested check was blocked (authorization missing), which
takes precedence over failures.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import payments, stt, telegram, watcher
from .voice_contracts import VoiceError

BLOCKED = "blocked"
PASSED = "passed"
FAILED = "failed"
ERROR = "error"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_BLOCKED = 2

REPORT_VERSION = 1
TOOL_NAME = "till-live-checks"

CHECK_TELEGRAM_ACCOUNT = "telegram-account"
CHECK_TELEGRAM_SEND = "telegram-send"
CHECK_TON_ACCOUNT = "ton-account"
CHECK_DEEPGRAM = "deepgram"
ALL_CHECKS = (CHECK_TELEGRAM_ACCOUNT, CHECK_TELEGRAM_SEND, CHECK_TON_ACCOUNT, CHECK_DEEPGRAM)

_SAFE_TEXT = re.compile(r"https?://\S+")

SCOPE_TELEGRAM_ACCOUNT = (
    "read-only Telegram getMe account diagnostic: proves the token is accepted "
    "for one read-only Bot API call and identifies the bot account; no message "
    "is sent or edited and delivery acceptance, webhook configuration or chat "
    "permission are not established"
)
SCOPE_TELEGRAM_SEND = (
    "sends one explicit test message to the operator chat and edits that one "
    "message once: proves send and edit are accepted for that chat only; "
    "creates no order and proves nothing about other chats or redelivery"
)
SCOPE_TON_ACCOUNT = (
    "anonymous read-only Toncenter testnet v3 head fetch for the receiver plus "
    "a watcher-view continuity and normalization dry run: proves endpoint "
    "reachability and reports how the watcher would classify the fetched "
    "window; writes nothing, allocates nothing and accepts nothing"
)
SCOPE_DEEPGRAM = (
    "static Deepgram adapter configuration validation only: no STT call, no "
    "key read, no network; live speech verification remains blocked pending "
    "separately approved paid API calls"
)


def _redact(message: str) -> str:
    """Bound and sanitize a reason string: strip URLs, collapse, truncate."""
    text = _SAFE_TEXT.sub("[url-redacted]", str(message))
    text = "".join(character if character.isprintable() else " " for character in text)
    return re.sub(r"\s+", " ", text).strip()[:200] or "check failed"


def _result(check: str, status: str, scope: str, *, reason: str | None = None,
            **details) -> dict:
    result: dict = {"check": check, "status": status, "scope": scope}
    if reason is not None:
        result["reason"] = reason
    if details:
        result["details"] = details
    return result


# -- Telegram checks -------------------------------------------------------


async def check_telegram_account(transport) -> dict:
    """Read-only ``getMe`` diagnostic over an explicitly injected transport."""
    get_me = getattr(transport, "get_me", None)
    if not callable(get_me):
        return _result(CHECK_TELEGRAM_ACCOUNT, ERROR, SCOPE_TELEGRAM_ACCOUNT,
                       reason="transport does not provide a read-only get_me method")
    try:
        identity = await get_me()
    except telegram.TelegramError as exc:
        return _result(CHECK_TELEGRAM_ACCOUNT, FAILED, SCOPE_TELEGRAM_ACCOUNT,
                       reason=_redact(str(exc)))
    except Exception:
        return _result(CHECK_TELEGRAM_ACCOUNT, ERROR, SCOPE_TELEGRAM_ACCOUNT,
                       reason="telegram account request failed")
    if not isinstance(identity, dict):
        return _result(CHECK_TELEGRAM_ACCOUNT, ERROR, SCOPE_TELEGRAM_ACCOUNT,
                       reason="account response is malformed")
    bot_id = identity.get("id")
    if isinstance(bot_id, bool) or not isinstance(bot_id, int):
        return _result(CHECK_TELEGRAM_ACCOUNT, ERROR, SCOPE_TELEGRAM_ACCOUNT,
                       reason="account response is malformed")
    if identity.get("is_bot") is not True:
        return _result(CHECK_TELEGRAM_ACCOUNT, FAILED, SCOPE_TELEGRAM_ACCOUNT,
                       reason="the accepted account is not a bot")
    username = identity.get("username")
    return _result(CHECK_TELEGRAM_ACCOUNT, PASSED, SCOPE_TELEGRAM_ACCOUNT,
                   bot_id=bot_id, bot_username=username if isinstance(username, str) else None)


async def check_telegram_send(transport, chat_id, *, authorize_send: bool) -> dict:
    """Send and edit one explicit test message; separate send authorization.

    ``authorize_send`` must be passed as ``True`` explicitly by the caller
    (CLI: ``--authorize-send``). Without it the check is blocked and the
    transport is never touched. This is deliberately distinct from the
    read-only account check.
    """
    if authorize_send is not True:
        return _result(CHECK_TELEGRAM_SEND, BLOCKED, SCOPE_TELEGRAM_SEND,
                       reason="telegram send/edit authorization is required: pass --authorize-send")
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        return _result(CHECK_TELEGRAM_SEND, FAILED, SCOPE_TELEGRAM_SEND,
                       reason="chat id must be numeric")
    send = getattr(transport, "send_message", None)
    edit = getattr(transport, "edit_message", None)
    if not callable(send) or not callable(edit):
        return _result(CHECK_TELEGRAM_SEND, ERROR, SCOPE_TELEGRAM_SEND,
                       reason="transport does not provide send_message/edit_message")
    text = "Till live check: send/edit diagnostic. No order was created."
    try:
        sent = await send(chat_id, text, None)
    except telegram.TelegramError as exc:
        return _result(CHECK_TELEGRAM_SEND, FAILED, SCOPE_TELEGRAM_SEND,
                       reason=_redact(str(exc)), chat_id=chat_id)
    except Exception:
        return _result(CHECK_TELEGRAM_SEND, ERROR, SCOPE_TELEGRAM_SEND,
                       reason="telegram send request failed", chat_id=chat_id)
    if not isinstance(sent, dict):
        return _result(CHECK_TELEGRAM_SEND, ERROR, SCOPE_TELEGRAM_SEND,
                       reason="send response is malformed", chat_id=chat_id)
    message_id = sent.get("message_id")
    if isinstance(message_id, bool) or not isinstance(message_id, int):
        return _result(CHECK_TELEGRAM_SEND, FAILED, SCOPE_TELEGRAM_SEND,
                       reason="send was accepted but returned no message identity",
                       chat_id=chat_id)
    try:
        await edit(chat_id, message_id, text + " (edited once; check complete)", None)
    except telegram.TelegramError as exc:
        return _result(CHECK_TELEGRAM_SEND, FAILED, SCOPE_TELEGRAM_SEND,
                       reason="send was accepted but the edit was rejected: " + _redact(str(exc)),
                       chat_id=chat_id, message_id=message_id)
    except Exception:
        return _result(CHECK_TELEGRAM_SEND, ERROR, SCOPE_TELEGRAM_SEND,
                       reason="telegram edit request failed", chat_id=chat_id, message_id=message_id)
    return _result(CHECK_TELEGRAM_SEND, PASSED, SCOPE_TELEGRAM_SEND,
                   chat_id=chat_id, message_id=message_id, edited=True)


# -- TON testnet check -----------------------------------------------------


def check_ton_account(client, receiver, *, limit: int = 20,
                      observed_at: str | None = None) -> dict:
    """Anonymous, read-only testnet head fetch plus a watcher-view dry run.

    ``client`` is an explicitly injected chain client exposing
    ``fetch_page(account, limit)`` (the fixed-endpoint
    :class:`watcher.ToncenterClient` in live use). No engine, database or
    checkpoint is touched: this function structurally cannot write, allocate,
    accept or reset anything. Unsupported records and continuity problems
    are reported as findings; the check fails rather than silently accepting
    a window the watcher would reject.
    """
    try:
        canonical = payments.canonical_address(receiver)
    except payments.DomainError:
        return _result(CHECK_TON_ACCOUNT, FAILED, SCOPE_TON_ACCOUNT,
                       reason="receiver address is invalid")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        return _result(CHECK_TON_ACCOUNT, FAILED, SCOPE_TON_ACCOUNT,
                       reason="limit must be an integer between 1 and 20")
    when = observed_at if observed_at is not None else \
        datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        rows = client.fetch_page(canonical, limit)
    except watcher.WatcherAccessRefused as exc:
        return _result(CHECK_TON_ACCOUNT, FAILED, SCOPE_TON_ACCOUNT,
                       reason=_redact(str(exc)), receiver=canonical,
                       endpoint=getattr(client, "ENDPOINT", None))
    except watcher.WatcherNetworkError as exc:
        return _result(CHECK_TON_ACCOUNT, ERROR, SCOPE_TON_ACCOUNT,
                       reason=_redact(str(exc)), receiver=canonical,
                       endpoint=getattr(client, "ENDPOINT", None))
    except Exception:
        return _result(CHECK_TON_ACCOUNT, ERROR, SCOPE_TON_ACCOUNT,
                       reason="testnet request failed", receiver=canonical,
                       endpoint=getattr(client, "ENDPOINT", None))
    if not isinstance(rows, list):
        return _result(CHECK_TON_ACCOUNT, ERROR, SCOPE_TON_ACCOUNT,
                       reason="chain client returned a malformed page",
                       receiver=canonical, endpoint=getattr(client, "ENDPOINT", None))

    findings: list[str] = []
    details: dict = {"receiver": canonical, "rows_examined": 0, "head": None,
                     "normalization": {"accepted": 0, "skip": 0, "unsupported": 0},
                     "findings": findings}
    endpoint = getattr(client, "ENDPOINT", None)
    if endpoint is not None:
        details["endpoint"] = endpoint
    if not rows:
        findings.append(
            "head window is empty: expected for a fresh receiver; provisioning "
            "must record an explicit empty-history checkpoint or the captured head"
        )
        return _result(CHECK_TON_ACCOUNT, PASSED, SCOPE_TON_ACCOUNT, **details)

    continuity = watcher.inspect_history_window(rows, canonical)
    findings.extend(continuity)
    accepted = skipped = unsupported = 0
    examples: list[dict] = []
    for row in rows:
        normalized = payments.normalize_transaction(row, canonical, when)
        if normalized.disposition == "accepted":
            accepted += 1
        elif normalized.disposition == "skip":
            skipped += 1
        else:
            unsupported += 1
            if len(examples) < 3:
                try:
                    tx_hash, tx_lt = watcher.row_identity(row)
                except ValueError:
                    tx_hash, tx_lt = None, None
                examples.append({"tx_hash": tx_hash, "tx_lt": tx_lt,
                                 "reason": normalized.reason})
    if unsupported:
        findings.append(
            f"{unsupported} unsupported record(s) in the fetched window would "
            "block watcher checkpoint advancement until reviewed"
        )
    if skipped:
        # M6B (docs/34-35): no production non-credit profile is approved, so these
        # former "skip" records block the audited history commit like unsupported ones.
        findings.append(
            f"{skipped} zero/null-value record(s) have no approved non-credit history "
            "profile and would block watcher checkpoint advancement"
        )
    head: dict | None
    try:
        head_hash, head_lt = watcher.row_identity(rows[0])
        head = {"tx_hash": head_hash, "tx_lt": head_lt}
    except ValueError:
        head = None
        findings.append("head record identity is malformed")
    status = FAILED if (continuity or unsupported or skipped or head is None) else PASSED
    details.update(rows_examined=len(rows), head=head,
                   normalization={"accepted": accepted, "skip": skipped,
                                 "unsupported": unsupported, "examples": examples})
    if status == FAILED:
        return _result(
            CHECK_TON_ACCOUNT, FAILED, SCOPE_TON_ACCOUNT,
            reason="the fetched window contains findings the watcher would reject; "
                   "review details.findings before live use",
            **details,
        )
    return _result(CHECK_TON_ACCOUNT, PASSED, SCOPE_TON_ACCOUNT, **details)


# -- Deepgram static check ---------------------------------------------------


def check_deepgram_config(*, model: str = "nova-3", language: str = "en-US",
                          endpoint: str = stt.DEEPGRAM_LISTEN_URL,
                          keepalive_interval_s: float = 3.0,
                          max_frame_bytes: int = stt.MAX_AUDIO_FRAME_BYTES,
                          max_total_bytes: int = stt.MAX_AUDIO_BYTES) -> dict:
    """Validate static Deepgram adapter configuration; never call the API.

    Live speech verification requires separately approved paid API calls and
    is not authorized by this command: the result is blocked even for a valid
    configuration. The constructor validation runs with a placeholder string
    that is never a credential, is never used for any network call (the
    adapter only connects on ``start()``) and is never reported.
    """
    try:
        stt.DeepgramSTTAdapter(
            "live-check-placeholder-never-a-credential",
            model=model,
            language=language,
            endpoint=endpoint,
            keepalive_interval_s=keepalive_interval_s,
            max_frame_bytes=max_frame_bytes,
            max_total_bytes=max_total_bytes,
        )
    except VoiceError as exc:
        return _result(CHECK_DEEPGRAM, FAILED, SCOPE_DEEPGRAM, reason=str(exc))
    return _result(
        CHECK_DEEPGRAM, BLOCKED, SCOPE_DEEPGRAM,
        reason="live speech-to-text verification requires separately approved "
               "paid API calls; this command performs no STT call and reads no key",
        model=model, language=language, endpoint=endpoint,
    )


# -- CLI ---------------------------------------------------------------------


def _read_token_file(path_text: str) -> tuple[str | None, str | None]:
    """Read the operator token file. Returns ``(token, reason)``.

    Only called after network authorization and only when a path argument was
    provided. Never echoes file contents into the reason; the token is
    returned to the caller and never placed in a report, log or exception.
    """
    from .live import secret_file
    try:
        return secret_file(path_text, "Telegram bot token"), None
    except ValueError:
        return None, "telegram token file could not be read safely; require a private regular file containing exactly one token (chmod 600)"


def _cli_telegram_account(args) -> dict:
    if not args.authorize_network:
        return _result(CHECK_TELEGRAM_ACCOUNT, BLOCKED, SCOPE_TELEGRAM_ACCOUNT,
                       reason="network authorization is required: pass --authorize-network")
    if args.telegram_token_file is None:
        return _result(CHECK_TELEGRAM_ACCOUNT, BLOCKED, SCOPE_TELEGRAM_ACCOUNT,
                       reason="telegram token file is required: pass --telegram-token-file PATH")
    token, reason = _read_token_file(args.telegram_token_file)
    if token is None:
        return _result(CHECK_TELEGRAM_ACCOUNT, FAILED, SCOPE_TELEGRAM_ACCOUNT, reason=reason)
    transport = telegram.TelegramHTTPTransport(token, timeout=args.timeout)
    return asyncio.run(check_telegram_account(transport))


def _cli_telegram_send(args) -> dict:
    if not args.authorize_network:
        return _result(CHECK_TELEGRAM_SEND, BLOCKED, SCOPE_TELEGRAM_SEND,
                       reason="network authorization is required: pass --authorize-network")
    if not args.authorize_send:
        return _result(CHECK_TELEGRAM_SEND, BLOCKED, SCOPE_TELEGRAM_SEND,
                       reason="telegram send/edit authorization is required: pass --authorize-send")
    if args.chat_id is None:
        return _result(CHECK_TELEGRAM_SEND, BLOCKED, SCOPE_TELEGRAM_SEND,
                       reason="chat id is required: pass --chat-id <numeric chat id>")
    if args.telegram_token_file is None:
        return _result(CHECK_TELEGRAM_SEND, BLOCKED, SCOPE_TELEGRAM_SEND,
                       reason="telegram token file is required: pass --telegram-token-file PATH")
    token, reason = _read_token_file(args.telegram_token_file)
    if token is None:
        return _result(CHECK_TELEGRAM_SEND, FAILED, SCOPE_TELEGRAM_SEND, reason=reason)
    transport = telegram.TelegramHTTPTransport(token, timeout=args.timeout)
    return asyncio.run(check_telegram_send(transport, args.chat_id, authorize_send=True))


def _cli_ton_account(args) -> dict:
    if not args.authorize_network:
        return _result(CHECK_TON_ACCOUNT, BLOCKED, SCOPE_TON_ACCOUNT,
                       reason="network authorization is required: pass --authorize-network")
    if not args.receiver:
        return _result(CHECK_TON_ACCOUNT, BLOCKED, SCOPE_TON_ACCOUNT,
                       reason="receiver address is required: pass --receiver <testnet address>")
    client = watcher.ToncenterClient(timeout=args.timeout)
    return check_ton_account(client, args.receiver, limit=args.ton_limit)


def _cli_deepgram(args) -> dict:
    return check_deepgram_config(
        model=args.stt_model,
        language=args.stt_language,
        endpoint=args.stt_endpoint,
        keepalive_interval_s=args.stt_keepalive_s,
    )


_CLI_DISPATCH = {
    CHECK_TELEGRAM_ACCOUNT: _cli_telegram_account,
    CHECK_TELEGRAM_SEND: _cli_telegram_send,
    CHECK_TON_ACCOUNT: _cli_ton_account,
    CHECK_DEEPGRAM: _cli_deepgram,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.live_checks",
        description=(
            "Bounded live adapter checks for operator-authorized readiness "
            "verification. Default: every network/secret check is BLOCKED "
            "before any file, credential or network access."
        ),
    )
    parser.add_argument(
        "--check", action="append", choices=ALL_CHECKS, dest="checks", metavar="NAME",
        help="run this check (repeatable); default: all of " + ", ".join(ALL_CHECKS),
    )
    parser.add_argument(
        "--authorize-network", action="store_true",
        help="explicitly authorize secret-file reads and bounded network access",
    )
    parser.add_argument(
        "--authorize-send", action="store_true",
        help="additionally authorize the Telegram send/edit check (one test message)",
    )
    parser.add_argument(
        "--telegram-token-file", metavar="PATH",
        help="file containing exactly the bot token (read only after --authorize-network)",
    )
    parser.add_argument("--chat-id", type=int, help="target chat for the send/edit check")
    parser.add_argument("--receiver", help="testnet receiving address for the TON check")
    parser.add_argument("--ton-limit", type=int, default=20,
                        help="TON head page size, 1..20 (default 20)")
    parser.add_argument("--stt-model", default="nova-3", help="Deepgram model id (static check)")
    parser.add_argument("--stt-language", default="en-US", help="Deepgram language (static check)")
    parser.add_argument("--stt-endpoint", default=stt.DEEPGRAM_LISTEN_URL,
                        help="Deepgram wss endpoint (static check; default: the pinned listen URL)")
    parser.add_argument("--stt-keepalive-s", type=float, default=3.0,
                        help="Deepgram KeepAlive cadence in seconds (static check)")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="bounded per-request timeout in seconds (default 10)")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not math.isfinite(args.timeout) or not 0.1 <= args.timeout <= 30:
        print(json.dumps({"status": "failed", "reason": "timeout must be finite and between 0.1 and 30 seconds"}))
        return EXIT_FAILED
    checks = list(args.checks) if args.checks else list(ALL_CHECKS)
    results = [_CLI_DISPATCH[name](args) for name in checks]
    report = {
        "tool": TOOL_NAME,
        "report_version": REPORT_VERSION,
        "authorization": {
            "network": bool(args.authorize_network),
            "telegram_send": bool(args.authorize_send),
        },
        "checks": results,
    }
    print(json.dumps(report, indent=2))
    statuses = {result["status"] for result in results}
    if BLOCKED in statuses:
        return EXIT_BLOCKED
    if FAILED in statuses or ERROR in statuses:
        return EXIT_FAILED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
