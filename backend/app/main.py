"""Manager-owned composition: offline default, explicitly authorized testnet-demo."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
import json
import logging
import os
import re
import secrets
import time

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from .auth import Auth, PairingRateLimit
from .contracts import DomainError
from .orders import CODE_RE, HISTORY_PAGE_DEFAULT, HISTORY_PAGE_MAX, OrderEngine
from .voice_contracts import MAX_ORDER_NANO
from .provision import require_mock_seller
from .config import AppConfig, TESTNET_DEMO
from .readiness import readiness_report, check_database_alignment
from .runtime_supervision import (CLOSE_AUTH, CLOSE_GOING_AWAY, CLOSE_INTERNAL, CLOSE_ORIGIN, CLOSE_TRY_AGAIN,
                                  NOTIFY_WAIT, POLL_DEADLINE, SHUTDOWN_JOIN, ClientChannel, PollPolicy, SingleFlight,
                                  is_transient)

logger = logging.getLogger("till.runtime")


HANDSHAKE_TIMEOUT = 5.0
PUBLIC_FIELDS = ("code", "status", "amount_nano", "received_nano", "remaining_nano", "extra_nano", "expires_at")
DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")

# M7C (docs/49 §2, docs/52): additive, backward-compatible merchant protocol.
#: Advertised in every snapshot so a client can detect support; an older server
#: sends no ``capabilities`` and the client keeps the M7B parameterless behaviour.
#: M8 (docs/57): ``voice_proposal`` -- a voice result only pre-fills the New Charge form and
#: ``confirm`` accepts nothing but the draft stored by ``prepare_charge`` on this connection.
#: M8B (docs/61 C-1, C-2): ``voice_navigate`` -- a voice run may instead end with a read-only
#: navigation frame naming one of six screens; the snapshot ``voice`` object adds ``stack`` and
#: ``endpoint_ms``.
#: M8C (docs/67 §3.1): ``assistant`` -- ``listen_start`` may opt in with ``assistant: true`` (Ask Till);
#: the snapshot ``voice`` object adds ``endpoint`` (the backend endpointer's configuration).
CAPABILITIES = ("prepare_params", "customers", "list_orders", "get_order", "voice_proposal", "voice_navigate",
                "assistant")
#: Snapshot ``voice.stack`` values. ``offline`` whenever live voice is not configured.
VOICE_STACKS = ("direct", "or-nova3", "or-parakeet", "or-gemini-audio")
DEFAULT_AMOUNT_NANO = "500000000"
SIMULATION_CUSTOMER = {"customer_id": 1001, "username": "alex"}
_AMOUNT_RE = re.compile(r"[1-9][0-9]{0,18}")
_TS_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_CURSOR_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def encode_cursor(position):
    """Opaque history cursor over ``(created_at, code)`` of the last row of a page."""
    if position is None:
        return None
    created, code = position
    return base64.urlsafe_b64encode(f"{created}|{code}".encode("ascii")).decode("ascii").rstrip("=")


def decode_cursor(value):
    """Strictly decode a cursor this server issued; anything else is a ``DomainError``."""
    if not isinstance(value, str) or not _CURSOR_RE.fullmatch(value):
        raise DomainError("Invalid cursor")
    try:
        text = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("ascii")
    except (ValueError, UnicodeDecodeError):
        raise DomainError("Invalid cursor") from None
    created, sep, code = text.partition("|")
    if not sep or not _TS_RE.fullmatch(created) or not CODE_RE.match(code) or encode_cursor((created, code)) != value:
        raise DomainError("Invalid cursor")
    return created, code


def resolve_amount(data):
    """``amount_nano`` of a parameterized ``prepare_charge``: canonical decimal string in (0, max]."""
    if "amount_nano" not in data:
        return DEFAULT_AMOUNT_NANO
    value = data["amount_nano"]
    if not isinstance(value, str) or not _AMOUNT_RE.fullmatch(value) or int(value) > MAX_ORDER_NANO:
        raise DomainError("Invalid amount")
    return value


def public_order(engine, code, *, simulation=True):
    order = engine.get_order(code)
    if order is None:
        raise HTTPException(404, "Unknown order")
    result = {key: order[key] for key in PUBLIC_FIELDS}
    result["seller_name"] = engine.get_seller(order["seller_id"])["display_name"]
    result["simulation"] = simulation
    return result


class Runtime:
    """Runtime composition with supervised, single-flight external work (docs/32).

    ``operation_lock`` now guards only short synchronous engine command sections
    and is never held across chain, Telegram, voice or socket awaits. The
    engine's own lock/transactions serialize financial state; ``poll_lock`` and
    a one-thread executor serialize chain polls; ``notifier`` serializes
    Telegram delivery; each socket has its own ordered send channel.
    """

    def __init__(self, config, clock=None, *, chain_client=None, telegram_transport=None, monotonic=None):
        database, public_base_url = config.database_path, config.public_base_url
        self.config = config
        from .telegram import BotAdapter
        from .watcher import Watcher
        from .mock_state import PersistentMockChain, PersistentMockTelegram
        self.monotonic = monotonic or time.monotonic
        self.engine = OrderEngine(database, clock=clock)
        try:
            if config.simulation:
                require_mock_seller(self.engine)
            check_database_alignment(config, self.engine)
            self.auth = Auth(self.engine)
            self.chain = (PersistentMockChain(str(database) + ".mock-chain.json", self.engine.get_seller(1)["wallet_address"])
                          if config.simulation else chain_client)
            # M6D-R2 (docs/42 §3): a live watcher always verifies the account head; the mock
            # chain offers it too, so both modes compare listing and account heads.
            self.watcher = Watcher(self.engine, self.chain, clock=self.engine.now,
                                   max_poll_seconds=POLL_DEADLINE, monotonic=self.monotonic,
                                   verify_account_head=True if not config.simulation else None)
            self.transport = (PersistentMockTelegram(str(database) + ".mock-telegram.json")
                              if config.simulation else telegram_transport)
            self.bot = BotAdapter(self.transport, public_base_url)
        except Exception:
            self.engine.close()
            raise
        self.public_base_url = public_base_url
        self.clients = {}  # socket -> ClientChannel; never logs tokens
        self.operation_lock = asyncio.Lock()
        self.poll_lock = asyncio.Lock()
        self.policy = PollPolicy(config.poll_interval)
        self.next_delay = self.policy.base
        self.verified_live_voice = False
        self.voice_stack = "offline"
        self.voice_endpoint_ms = 1500
        self._last_poll_ok = None  # None until the first poll completes
        self._last_poll_status = None  # watcher summary status of the last completed poll
        self._last_success_at = None
        self.last_poll_error = None
        self.fault = None  # latched: storage/integrity/unknown runtime failure
        self.last_iteration_error = None
        self.last_notification_error = None
        self.supervisor = None
        self.stopping = False
        self.engine_closed = False
        self.shutdown_incomplete = False
        self._poll_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="till-watcher")
        self._poll_future = None
        self._reported_error = None
        self.notifier = SingleFlight(self._sync_notifications, on_error=self._record_notification_error)

    # -- derived health -----------------------------------------------------

    @property
    def poll_error(self):
        return self._last_poll_ok is False

    @property
    def watcher_status(self):
        if self.fault is not None or self.stopping:
            return "error"
        if self.supervisor is not None and self.supervisor.done():
            return "error"  # supervisor died: never keep reporting the last value
        if self._last_poll_ok is None:
            return "catching_up"
        if not self._last_poll_ok:
            return "error"  # known failed/invalid poll: no grace period
        if self.monotonic() - self._last_success_at > self.policy.stale_after:
            return "error"  # no verified success recently enough
        return "healthy"

    @property
    def watcher_detail_status(self):
        """Operator-facing status (readiness): ``watcher_status`` plus the transient
        ``provider_lagging`` (docs/42 §3). The WebSocket snapshot keeps the three wire
        statuses, so a lagging provider appears there as ``error`` (non-healthy)."""
        status = self.watcher_status
        if status == "error" and self.fault is None and not self.stopping and self._last_poll_ok is False \
                and self._last_poll_status == "provider_lagging" \
                and not (self.supervisor is not None and self.supervisor.done()):
            return "provider_lagging"
        return status

    def watcher_diagnostics(self):
        """Sanitized operator diagnostics; never includes credentials or customers."""
        error = self.fault or self.last_poll_error
        blocked = None
        action = None
        if self.fault is not None:
            blocked, action = "runtime_fault", "Charges blocked; inspect server logs and restart after storage is verified."
        elif self.last_poll_error is not None:
            if self._last_poll_status == "provider_lagging":
                blocked = "provider_lagging"
                action = ("Charges blocked; checkpoint preserved. The testnet provider's transaction listing is "
                          "behind the verified account head; retrying from the same checkpoint. Nothing is "
                          "skipped or reset.")
            elif self.last_poll_error.startswith(("unexpected watcher failure", "engine rejected", "runtime iteration")):
                blocked = "watcher_internal"
                action = "Charges blocked; checkpoint preserved. Inspect server logs; retrying with bounded backoff."
            elif "unsupported transaction" in self.last_poll_error:
                blocked = "unsupported_record"
                action = ("Charges blocked; checkpoint preserved; blocked evidence retained in the audit "
                          "journal. Till retries from the same checkpoint; a record that stays unsupported "
                          "needs operator review and, if ever eligible, a separately approved profile "
                          "release (no skip or reset exists).")
            elif "history evidence limit" in self.last_poll_error:
                blocked = "history_unverified"
                action = ("Charges blocked; checkpoint preserved. Captured history exceeds the audit "
                          "evidence bounds; investigate. Evidence is never truncated or split.")
            elif any(word in self.last_poll_error for word in ("gap", "checkpoint", "continuity", "link mismatch",
                                                               "duplicate", "account", "malformed", "page bound")):
                blocked = "history_unverified"
                action = "Charges blocked; checkpoint preserved. Retrying; never reset the database or checkpoint."
            else:
                blocked = "provider_unavailable"
                action = "Charges blocked; checkpoint preserved. Retrying with bounded backoff."
        return {"status": self.watcher_status, "detail_status": self.watcher_detail_status,
                "reason_code": None if self.fault is not None else self.watcher.last_reason,
                "blocked": blocked, "error": error,
                "consecutive_failures": self.policy.failures, "next_poll_seconds": self.next_delay,
                "stale_after_seconds": self.policy.stale_after, "checkpoint_preserved": True,
                "action": action}

    def snapshot(self, seller=1):
        data = self.engine.snapshot(seller)
        data["watcher"] = {"status": self.watcher_status, "last_checked_at": self.watcher.last_checked_at}
        data["simulation"] = self.config.simulation
        data["mode"] = self.config.mode
        from .endpointer import endpoint_config
        data["voice"] = {"live_configured": self.verified_live_voice, "stack": self.voice_stack,
                         "endpoint_ms": self.voice_endpoint_ms, "endpoint": endpoint_config(self.voice_endpoint_ms)}
        # M7C (b): roster without chat ids; capability marker for mixed-version clients.
        data["customers"] = self.engine.customer_roster(seller)
        data["capabilities"] = list(CAPABILITIES)
        return data

    # -- delivery -----------------------------------------------------------

    async def _deliver(self, socket, channel):
        """Send one fresh snapshot; never raises and never holds shared state."""
        try:
            self.auth.authenticate(channel.token)
            await channel.send(lambda: self.snapshot(channel.seller))
            return
        except DomainError:
            code = CLOSE_AUTH if not self._authenticates(channel.token) else CLOSE_INTERNAL
        except (asyncio.TimeoutError, OSError, WebSocketDisconnect):
            code = CLOSE_TRY_AGAIN  # transient delivery failure keeps the stored session
        except Exception:
            code = CLOSE_INTERNAL
        self.clients.pop(socket, None)
        with suppress(Exception):
            await socket.close(code=code)

    def _authenticates(self, token):
        try:
            self.auth.authenticate(token)
            return True
        except DomainError:
            return False
        except Exception:
            return True  # storage failure is not an authorization decision

    async def broadcast(self):
        clients = list(self.clients.items())
        if clients:
            await asyncio.gather(*(self._deliver(socket, channel) for socket, channel in clients))

    # -- notifications ------------------------------------------------------

    async def _sync_notifications(self):
        started = asyncio.get_running_loop().time()
        try:
            await self.bot.sync_pending(self.engine)
        except Exception:
            for order in self.engine.pending_notifications(1):
                self.engine.fail_notification(order["code"], "Payment request synchronization failed; retrying")
            raise
        finally:
            if asyncio.get_running_loop().time() - started >= NOTIFY_WAIT and not self.stopping:
                # Waiters gave up before delivery finished: publish its outcome.
                with suppress(Exception):
                    await self.broadcast()

    def _record_notification_error(self, exc):
        self.last_notification_error = type(exc).__name__
        if not is_transient(exc):
            self._latch(exc)

    async def notify(self, wait=None):
        ticket = self.notifier.request()
        await self.notifier.wait(ticket, NOTIFY_WAIT if wait is None else wait)

    # -- polling ------------------------------------------------------------

    async def poll(self):
        """Run one serialized chain poll in the dedicated watcher thread."""
        async with self.poll_lock:
            if self.stopping:
                return False
            future = self._poll_executor.submit(self.watcher.poll_once)
            self._poll_future = future
            # Shield: cancelling this await never pretends the thread stopped.
            summary = await asyncio.shield(asyncio.wrap_future(future))
            ok = isinstance(summary, dict) and summary.get("status") == "healthy"
            self._last_poll_ok = ok
            self._last_poll_status = summary.get("status") if isinstance(summary, dict) else None
            if ok:
                self._last_success_at = self.monotonic()
                self.last_poll_error = None
            else:
                self.last_poll_error = self.watcher.last_error or "watcher poll failed"
                failure = self.watcher.last_failure
                if failure is not None and not is_transient(failure):
                    self._latch(failure)
            self._report()
            return ok

    async def cycle(self):
        """Poll, expire, deliver notifications (bounded wait) and broadcast."""
        ok = await self.poll()
        self.engine.expire_orders()
        await self.notify()
        await self.broadcast()
        return ok

    def _latch(self, exc):
        if self.fault is None:
            self.fault = f"runtime fault: {type(exc).__name__}"
            logger.error("Till runtime fault latched; charges blocked: %s", type(exc).__name__)

    def record_iteration_error(self, exc):
        self.last_iteration_error = type(exc).__name__
        if is_transient(exc):
            self._last_poll_ok = False
            self.last_poll_error = self.last_poll_error or f"runtime iteration failed: {type(exc).__name__}"
            self._report()
        else:
            self._latch(exc)

    def _report(self):
        current = self.last_poll_error
        if current != self._reported_error:
            self._reported_error = current
            if current is None:
                logger.info("Till watcher recovered from the preserved checkpoint")
            else:
                diag = self.watcher_diagnostics()
                logger.warning("Till watcher blocked (%s): %s; %s", diag["blocked"], current, diag["action"])

    async def supervise(self):
        """Supervised background loop: errors are observed, cancellation propagates."""
        while True:
            await asyncio.sleep(self.next_delay)
            try:
                ok = await self.cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.record_iteration_error(exc)
                ok = False
                with suppress(Exception):
                    await self.broadcast()
            self.next_delay = self.policy.record(ok)

    async def shutdown(self):
        """Stop background work, join the poll thread, then (only then) close storage."""
        self.stopping = True
        self.watcher.request_stop()
        task = self.supervisor
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        await self.notifier.cancel()
        future = self._poll_future
        joined = True
        if future is not None and not future.done():
            done, _ = await asyncio.wait([asyncio.wrap_future(future)], timeout=SHUTDOWN_JOIN)
            joined = bool(done)
        self._poll_executor.shutdown(wait=False)
        for socket in list(self.clients):
            with suppress(Exception):
                await socket.close(code=CLOSE_GOING_AWAY)
        self.clients.clear()
        if joined:
            self.engine.close()
            self.engine_closed = True
        else:
            # Thread cancellation is not termination: never close SQLite under it.
            self.shutdown_incomplete = True
            logger.error("Till shutdown: watcher thread still running; storage left open for process exit")


def create_app(*, database_path=None, mode=None, public_base_url=None, allowed_origins=None,
               poll_interval=None, clock=None, voice_parser=None, voice_stt_factory=None,
               verified_live_voice=False, config=None, chain_client=None, telegram_transport=None,
               webhook_secret=None, live_services_authorized=False, voice_stack=None, voice_endpoint_ms=None,
               voice_stop_on_speech_final=False, voice_aliases=None, voice_capture_debug_dir=None,
               voice_capture_wav=False):
    if type(verified_live_voice) is not bool or (verified_live_voice and
            (voice_parser is None or voice_stt_factory is None or getattr(voice_parser, "simulation", True) is not False)):
        raise ValueError("Live voice requires explicit verified capture, STT and parser configuration")
    from .voice_connection import DEFAULT_ENDPOINT_MS, validate_endpoint_ms
    if voice_stack is not None and (voice_stack not in VOICE_STACKS or not verified_live_voice):
        raise ValueError("A voice stack is named only for verified live voice")
    voice_stack = ("direct" if voice_stack is None else voice_stack) if verified_live_voice else "offline"
    voice_endpoint_ms = validate_endpoint_ms(DEFAULT_ENDPOINT_MS if voice_endpoint_ms is None else voice_endpoint_ms)
    if type(voice_stop_on_speech_final) is not bool or (voice_stop_on_speech_final and voice_stack != "direct"):
        raise ValueError("speech_final stop applies to the direct live stack only")
    from .voice_aliases import AliasStore
    if voice_aliases is not None and not isinstance(voice_aliases, AliasStore):
        raise ValueError("Voice aliases must be an explicit AliasStore")
    if voice_capture_debug_dir is not None and not isinstance(voice_capture_debug_dir, (str, os.PathLike)):
        raise ValueError("Capture debug directory must be a path")
    if type(voice_capture_wav) is not bool or (voice_capture_wav and voice_capture_debug_dir is None):
        raise ValueError("Capture WAV needs a capture debug directory")
    if config is not None:
        if not isinstance(config, AppConfig) or any(x is not None for x in
                (database_path, mode, public_base_url, allowed_origins, poll_interval)):
            raise ValueError("Supply AppConfig or individual public settings, not both")
    else:
        from .config import ENV_KEYS
        settings = {key: os.environ.get(key) for key in ENV_KEYS}
        overrides = {"DATABASE_PATH": database_path, "TILL_MODE": mode,
                     "PUBLIC_BASE_URL": public_base_url}
        for key, value in overrides.items():
            if value is not None:
                settings[key] = str(value)
        if allowed_origins is not None:
            settings["ALLOWED_ORIGINS"] = ",".join(allowed_origins)
        if poll_interval is not None:
            # Preserve direct numeric validation (reject bool/nonfinite values).
            from dataclasses import replace
            config = replace(AppConfig.from_env(settings), poll_interval=poll_interval)
        else:
            config = AppConfig.from_env(settings)
    if config.mode == TESTNET_DEMO:
        from .watcher import ToncenterClient
        from .telegram import TelegramHTTPTransport
        if live_services_authorized is not True:
            raise ValueError("testnet-demo requires explicit authorization for live chain and Telegram services")
        if not isinstance(chain_client, ToncenterClient) or not isinstance(telegram_transport, TelegramHTTPTransport):
            raise ValueError("testnet-demo requires explicit Toncenter testnet and Telegram HTTP transports")
        if not isinstance(webhook_secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", webhook_secret):
            raise ValueError("Provide a 32-256 character Telegram webhook secret through the authorized startup procedure")
    elif any(x is not None for x in (chain_client, telegram_transport, webhook_secret)) or live_services_authorized:
        raise ValueError("Mock payment mode cannot use live payment transports or credentials")
    database, base_url = config.database_path, config.public_base_url
    origins, poll_interval = config.allowed_origins, config.poll_interval

    @asynccontextmanager
    async def lifespan(app):
        rt = Runtime(config, clock, chain_client=chain_client, telegram_transport=telegram_transport)
        rt.verified_live_voice = verified_live_voice
        rt.voice_stack = voice_stack
        rt.voice_endpoint_ms = voice_endpoint_ms
        app.state.runtime = rt
        try:
            # Initial catch-up completes (or fails closed) before serving.
            try:
                ok = await rt.cycle()
            except Exception as exc:
                rt.record_iteration_error(exc)
                ok = False
            rt.next_delay = rt.policy.record(ok)
            rt.supervisor = asyncio.create_task(rt.supervise())
            yield
        finally:
            await rt.shutdown()

    app = FastAPI(title="Till — " + config.mode + " testnet flow", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=list(origins), allow_methods=["GET", "POST"],
                       allow_headers=["Authorization", "Content-Type"], allow_credentials=False)

    async def body(request):
        raw = await request.body()
        if len(raw) > 8192:
            raise HTTPException(413, "Request too large")
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "Invalid JSON")
        if not isinstance(data, dict):
            raise HTTPException(400, "Expected JSON object")
        return data

    def seller_for(request):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            if scheme.lower() != "bearer":
                raise DomainError("Session invalid or expired")
            seller = request.app.state.runtime.auth.authenticate(token)
            if seller != 1:
                raise DomainError("Session invalid for this demo")
            return seller
        except DomainError as exc:
            raise HTTPException(401, str(exc))

    @app.get("/health")
    async def health():
        return {"status": "ok", "mode": config.mode, "network": "testnet", "simulation": config.simulation}

    @app.get("/seller/readiness")
    async def readiness(request: Request):
        seller_for(request)
        rt = app.state.runtime
        report = readiness_report(config, telegram_configured=not config.simulation,
                                  deepgram_configured=verified_live_voice, parser_configured=verified_live_voice,
                                  verified_audio=verified_live_voice, watcher_status=rt.watcher_detail_status)
        # Authenticated only: redacted boundary summary (kind, head LT, counts, digests; no raw evidence).
        report["provisioning_boundary"] = rt.engine.boundary_summary(1)
        return report

    @app.post("/telegram/webhook")
    async def telegram_webhook(request: Request):
        if config.simulation:
            raise HTTPException(404, "Not available in mock mode")
        supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not secrets.compare_digest(supplied.encode("utf-8"), webhook_secret.encode("utf-8")):
            raise HTTPException(403, "Webhook authentication failed")
        data = await body(request)
        # Telegram onboarding is private-chat only; never register group identities.
        message = data.get("message", {})
        chat = message.get("chat", {}) if isinstance(message, dict) else {}
        sender = message.get("from", {}) if isinstance(message, dict) else {}
        if (not isinstance(chat, dict) or not isinstance(sender, dict) or
                chat.get("type") != "private" or chat.get("id") != sender.get("id")):
            return {"ok": True}
        rt = app.state.runtime
        # Engine upsert only (no network await); the engine serializes writes.
        await rt.bot.handle_update(rt.engine, data)
        return {"ok": True}

    @app.post("/pair")
    async def pair(request: Request):
        data = await body(request)
        try:
            return app.state.runtime.auth.pair(data.get("pairing_code"))
        except PairingRateLimit as exc:
            raise HTTPException(429, str(exc))
        except DomainError as exc:
            raise HTTPException(401, str(exc))

    @app.get("/seller/today")
    async def today(request: Request):
        return app.state.runtime.engine.today(seller_for(request))

    @app.get("/orders/{code}")
    async def order_status(code: str):
        # Public reads never wait behind polls, notifications or commands.
        return public_order(app.state.runtime.engine, code, simulation=config.simulation)

    @app.get("/pay/{code}", response_class=HTMLResponse)
    async def pay(code: str):
        from .payment_page import render_payment_page
        rt = app.state.runtime
        public_order(rt.engine, code, simulation=config.simulation)  # validates existence and runs expiry
        order = rt.engine.get_order(code)
        seller = rt.engine.get_seller(order["seller_id"])
        return render_payment_page(order, seller, rt.public_base_url, simulation=config.simulation, now=rt.engine.now())

    @app.get("/demo/messages")
    async def messages(request: Request):
        if not config.simulation:
            raise HTTPException(404, "Demo endpoints are disabled in testnet-demo")
        seller_for(request)
        rows = app.state.runtime.transport.messages
        messages = [dict(row, chat_id=row.get("chat", {}).get("id")) for row in rows.values()]
        return {"simulation": True, "messages": messages,
                "events": app.state.runtime.transport.events}

    @app.post("/demo/transactions")
    async def simulate(request: Request):
        if not config.simulation:
            raise HTTPException(404, "Demo endpoints are disabled in testnet-demo")
        seller = seller_for(request)
        data = await body(request)
        amount = data.get("amount_nano")
        if not isinstance(amount, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", amount) or int(amount) > 2**63 - 1:
            raise HTTPException(400, "amount_nano must be a positive signed-64-bit decimal string")
        rt = app.state.runtime
        order = rt.engine.get_order(data.get("code"), seller)
        if order is None:
            raise HTTPException(404, "Unknown order")
        rt.chain.append_payment(rt.engine.get_seller(seller)["wallet_address"], int(amount), order["code"],
                                chain_time=int(rt.engine.now().timestamp()))
        await rt.cycle()  # mock chain only; serialized with the background poller
        return {"simulation": True, "order": public_order(rt.engine, order["code"])}

    @app.websocket("/ws")
    async def websocket(socket: WebSocket):
        origin = socket.headers.get("origin")
        if origin is not None and origin not in origins:
            await socket.close(code=CLOSE_ORIGIN)
            return
        await socket.accept()
        rt = app.state.runtime
        draft = None
        draft_customer = None
        draft_amount = None
        draft_default = False  # True only for a parameterless (pre-M7C default) draft
        voice = None
        channel = None
        close_code = None
        try:
            try:
                first = await asyncio.wait_for(socket.receive_json(), timeout=HANDSHAKE_TIMEOUT)
            except asyncio.TimeoutError:
                # Slow handshake is not an authorization failure.
                close_code = CLOSE_TRY_AGAIN
                return
            if not isinstance(first, dict) or first.get("type") != "authenticate":
                raise DomainError("Authenticate first")
            token = first.get("token")
            seller = rt.auth.authenticate(token)
            if seller != 1:
                raise DomainError("Session invalid for this demo")
            from .voice_connection import VoiceConnection
            channel = ClientChannel(socket, seller, token)

            async def voice_send(frame):
                rt.auth.authenticate(token)
                await channel.send(frame)

            from .assistant_queries import AssistantQueries
            from .assistant_runtime import AssistantRuntime

            def assistant_status():
                # SYSTEM_STATUS facts: runtime state only (no database access, no secret).
                return {"watcher": rt.watcher_status, "simulation": config.simulation, "mode": config.mode,
                        "voice_stack": rt.voice_stack}
            assistant = AssistantRuntime(AssistantQueries(rt.engine, seller, status=assistant_status),
                                         alias_store=voice_aliases, seller_id=seller)
            voice = VoiceConnection(rt.engine, seller, voice_send, parser=voice_parser,
                                    stt_factory=voice_stt_factory, verified_live_voice=verified_live_voice,
                                    endpoint_ms=voice_endpoint_ms, stop_on_speech_final=voice_stop_on_speech_final,
                                    assistant=assistant, capture_debug_dir=voice_capture_debug_dir,
                                    capture_wav=voice_capture_wav)
            rt.clients[socket] = channel
            await channel.send(lambda: rt.snapshot(seller))
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                raw = message.get("text")
                pcm = message.get("bytes")
                if raw is not None and len(raw) > 8192:
                    await socket.close(code=1009)
                    break
                try:
                    seller = rt.auth.authenticate(token)
                except DomainError:
                    close_code = CLOSE_AUTH
                    break
                if pcm is not None:
                    try:
                        await voice.feed(pcm)
                    except Exception:
                        await voice.error("Audio interrupted; repeat the charge")
                    continue
                try:
                    data = json.loads(raw)
                    if not isinstance(data, dict):
                        raise DomainError("Expected JSON object")
                    kind = data.get("type")
                    # Voice, socket, Telegram and chain awaits happen outside the
                    # shared operation lock; it only guards engine command sections.
                    if kind == "listen_start":
                        draft, draft_customer, draft_amount, draft_default = None, None, None, False
                        await voice.discard()
                        if rt.watcher_status != "healthy":
                            raise DomainError("Watcher unavailable; charge disabled")
                        try:
                            await voice.start(data)
                        except Exception:
                            await voice.error("Voice unavailable or invalid audio; use offline voice simulation")
                    elif kind == "listen_stop":
                        await voice.stop()
                    elif kind == "assistant_reset":
                        # M8C (docs/67 §3.3): forget the Ask Till context; never touches a draft.
                        voice.reset_assistant()
                    elif kind == "prepare_charge":
                        await voice.discard()
                        if rt.watcher_status != "healthy":
                            raise DomainError("Watcher unavailable; charge disabled")

                        def default_customer():
                            if config.simulation:
                                return dict(SIMULATION_CUSTOMER)
                            with rt.engine.transaction() as conn:
                                customers = conn.execute("SELECT c.telegram_id AS customer_id, c.username FROM customers c JOIN seller_customers sc ON sc.customer_id=c.telegram_id WHERE sc.seller_id=? AND c.username IS NOT NULL", (seller,)).fetchall()
                            if len(customers) != 1:
                                raise DomainError("Hardcoded demo needs exactly one registered customer with a username; otherwise use an explicit voice proposal")
                            return dict(customers[0])

                        if "customer_id" not in data and "amount_nano" not in data:
                            # Parameterless: exactly the pre-M7C behaviour (a repeated request
                            # re-offers the same default draft id and customer).
                            if draft is None or not draft_default:
                                draft, draft_customer, draft_amount, draft_default = None, None, None, False
                                draft_customer = default_customer()
                                draft_amount = DEFAULT_AMOUNT_NANO
                                draft = secrets.token_urlsafe(18)
                                draft_default = True
                        else:
                            # Parameterized (M7C (a)): any invalid parameter leaves no usable draft.
                            draft, draft_customer, draft_amount, draft_default = None, None, None, False
                            if "customer_id" in data:
                                cid = data["customer_id"]
                                if isinstance(cid, bool) or not isinstance(cid, int) or not 0 < cid < 2**63:
                                    raise DomainError("Invalid customer")
                                resolved = rt.engine.roster_customer(seller, cid)
                                if resolved is None:
                                    raise DomainError("Invalid customer")
                            else:
                                resolved = None
                            amount = resolve_amount(data)
                            draft_customer = resolved if resolved is not None else default_customer()
                            draft_amount = amount
                            draft = secrets.token_urlsafe(18)
                        await channel.send({"type": "confirm", "draft_id": draft, "amount_nano": draft_amount,
                                            "asset": "GRAM", "customer": draft_customer["username"], "alternatives": []})
                    elif kind == "confirm":
                        did = data.get("draft_id")
                        if not isinstance(did, str):
                            raise DomainError("Unknown draft")
                        async with rt.operation_lock:  # synchronous engine section only
                            with rt.engine.transaction() as conn:
                                row = conn.execute("SELECT code FROM orders WHERE draft_id=? AND seller_id=?", (did, seller)).fetchone()
                            if row is None:
                                if rt.watcher_status != "healthy":
                                    raise DomainError("Watcher unavailable; charge disabled")
                                if draft is None or did != draft:
                                    # M8: the only order path. Voice never stores a draft, so no
                                    # voice id, proposal or forged id can reach create_order.
                                    raise DomainError("Unknown or discarded draft")
                                # Exactly the terms stored by prepare_charge; the client sends only the id.
                                rt.engine.create_order(seller, draft_customer["customer_id"],
                                                       draft_customer["username"], int(draft_amount), did)
                        draft, draft_customer, draft_amount, draft_default = None, None, None, False
                        await voice.discard()
                        # No chain poll from commands: the supervised poller owns it.
                        await rt.notify()
                        await rt.broadcast()
                    elif kind == "cancel":
                        async with rt.operation_lock:  # synchronous engine section only
                            rt.engine.cancel_order(seller, data.get("code"))
                        await rt.notify()
                        await rt.broadcast()
                    elif kind == "discard_draft":
                        draft, draft_customer, draft_amount, draft_default = None, None, None, False
                        await voice.discard()
                        await channel.send(lambda: rt.snapshot(seller))
                    elif kind in ("request_snapshot", "request_total"):
                        await channel.send(lambda: rt.snapshot(seller))
                    elif kind == "list_orders":
                        # M7C (c): read-only history; works while the watcher is unhealthy.
                        before = None if data.get("before") is None else decode_cursor(data.get("before"))
                        limit = data.get("limit", HISTORY_PAGE_DEFAULT)
                        if isinstance(limit, bool) or not isinstance(limit, int):
                            raise DomainError("Invalid page request")
                        page = rt.engine.list_orders_page(seller, before, max(1, min(HISTORY_PAGE_MAX, limit)))
                        await channel.send({"type": "orders_page", "before": encode_cursor(before),
                                            "orders": page["orders"],
                                            "next_before": encode_cursor(page["next_before"])})
                    elif kind == "get_order":
                        # M7C (d): read-only detail and reconciliation provenance; display only.
                        detail = rt.engine.order_detail(seller, data.get("code"))
                        if detail is None:
                            raise DomainError("Unknown order")
                        await channel.send({"type": "order_detail", "order": detail["order"],
                                            "reconciliation": detail["reconciliation"]})
                    else:
                        raise DomainError("Unsupported command")
                except (ValueError, DomainError) as exc:
                    await channel.send({"type": "error", "message": str(exc) if isinstance(exc, DomainError) else "Invalid JSON"})
        except (DomainError, ValueError):
            # Only reached for an invalid, missing, expired or revoked credential
            # during the handshake (or a malformed authenticate frame).
            close_code = CLOSE_AUTH
        except asyncio.TimeoutError:
            close_code = CLOSE_TRY_AGAIN  # transient send delay keeps the session
        except WebSocketDisconnect:
            pass
        except Exception:
            # Runtime/socket failure is not an authorization decision.
            close_code = CLOSE_INTERNAL
        finally:
            rt.clients.pop(socket, None)
            if voice is not None:
                with suppress(Exception):
                    await voice.close()
            if close_code is not None:
                with suppress(Exception):
                    await socket.close(code=close_code)

    return app


class DefaultApplication:
    """Defer environment validation until ASGI startup, allowing explicit live factory imports."""
    def __init__(self):
        self.application = None

    async def __call__(self, scope, receive, send):
        if self.application is None:
            self.application = create_app()
        await self.application(scope, receive, send)


app = DefaultApplication()
