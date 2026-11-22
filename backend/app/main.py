"""Manager-owned composition: offline default, explicitly authorized testnet-demo."""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
import os
import re
import secrets

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from .auth import Auth, PairingRateLimit
from .contracts import DomainError
from .orders import OrderEngine
from .provision import require_mock_seller
from .config import AppConfig, TESTNET_DEMO
from .readiness import readiness_report, check_database_alignment


PUBLIC_FIELDS = ("code", "status", "amount_nano", "received_nano", "remaining_nano", "extra_nano", "expires_at")
DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")


def public_order(engine, code, *, simulation=True):
    order = engine.get_order(code)
    if order is None:
        raise HTTPException(404, "Unknown order")
    result = {key: order[key] for key in PUBLIC_FIELDS}
    result["seller_name"] = engine.get_seller(order["seller_id"])["display_name"]
    result["simulation"] = simulation
    return result


class Runtime:
    def __init__(self, config, clock=None, *, chain_client=None, telegram_transport=None):
        database, public_base_url = config.database_path, config.public_base_url
        self.config = config
        from .telegram import BotAdapter
        from .watcher import Watcher
        from .mock_state import PersistentMockChain, PersistentMockTelegram
        self.engine = OrderEngine(database, clock=clock)
        try:
            if config.simulation:
                require_mock_seller(self.engine)
            check_database_alignment(config, self.engine)
            self.auth = Auth(self.engine)
            self.chain = (PersistentMockChain(str(database) + ".mock-chain.json", self.engine.get_seller(1)["wallet_address"])
                          if config.simulation else chain_client)
            self.watcher = Watcher(self.engine, self.chain, clock=self.engine.now)
            self.transport = (PersistentMockTelegram(str(database) + ".mock-telegram.json")
                              if config.simulation else telegram_transport)
            self.bot = BotAdapter(self.transport, public_base_url)
        except Exception:
            self.engine.close()
            raise
        self.public_base_url = public_base_url
        self.clients = {}  # socket -> (seller, token); never logs tokens
        self.operation_lock = asyncio.Lock()
        self.poll_error = False
        self.verified_live_voice = False

    @property
    def watcher_status(self):
        return "error" if self.poll_error else self.watcher.status

    def snapshot(self, seller=1):
        data = self.engine.snapshot(seller)
        data["watcher"] = {"status": self.watcher_status, "last_checked_at": self.watcher.last_checked_at}
        data["simulation"] = self.config.simulation
        data["mode"] = self.config.mode
        data["voice"] = {"live_configured": self.verified_live_voice}
        return data

    async def broadcast(self):
        for socket, (seller, token) in list(self.clients.items()):
            try:
                self.auth.authenticate(token)
                await asyncio.wait_for(socket.send_json(self.snapshot(seller)), timeout=2)
            except (DomainError, RuntimeError, WebSocketDisconnect, asyncio.TimeoutError):
                self.clients.pop(socket, None)
                with suppress(Exception):
                    await socket.close(code=4401)

    async def cycle(self):
        # Called with operation_lock held; async notification transport does not race commands.
        try:
            await asyncio.to_thread(self.watcher.poll_once)
            self.poll_error = False
        except Exception:
            # Never advance/reset a checkpoint or expose provider details on failure.
            self.poll_error = True
        self.engine.expire_orders()
        try:
            await self.bot.sync_pending(self.engine)
        except Exception:
            for order in self.engine.pending_notifications(1):
                self.engine.fail_notification(order["code"], "Payment request synchronization failed; retrying")
        await self.broadcast()


def create_app(*, database_path=None, mode=None, public_base_url=None, allowed_origins=None,
               poll_interval=None, clock=None, voice_parser=None, voice_stt_factory=None,
               verified_live_voice=False, config=None, chain_client=None, telegram_transport=None,
               webhook_secret=None, live_services_authorized=False):
    if type(verified_live_voice) is not bool or (verified_live_voice and
            (voice_parser is None or voice_stt_factory is None or getattr(voice_parser, "simulation", True) is not False)):
        raise ValueError("Live voice requires explicit verified capture, STT and parser configuration")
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
        app.state.runtime = rt
        async with rt.operation_lock:
            await rt.cycle()

        async def background():
            while True:
                await asyncio.sleep(poll_interval)
                async with rt.operation_lock:
                    await rt.cycle()

        task = asyncio.create_task(background())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            for socket in list(rt.clients):
                with suppress(Exception):
                    await socket.close(code=1001)
            rt.engine.close()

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
        return readiness_report(config, telegram_configured=not config.simulation,
                                deepgram_configured=verified_live_voice, parser_configured=verified_live_voice,
                                verified_audio=verified_live_voice, watcher_status=rt.watcher_status)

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
        async with rt.operation_lock:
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
        async with app.state.runtime.operation_lock:
            return public_order(app.state.runtime.engine, code, simulation=config.simulation)

    @app.get("/pay/{code}", response_class=HTMLResponse)
    async def pay(code: str):
        from .payment_page import render_payment_page
        rt = app.state.runtime
        async with rt.operation_lock:
            public_order(rt.engine, code, simulation=config.simulation)  # validates existence and runs expiry
            order = rt.engine.get_order(code)
            seller = rt.engine.get_seller(order["seller_id"])
            return render_payment_page(order, seller, rt.public_base_url, simulation=config.simulation)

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
        async with rt.operation_lock:
            order = rt.engine.get_order(data.get("code"), seller)
            if order is None:
                raise HTTPException(404, "Unknown order")
            rt.chain.append_payment(rt.engine.get_seller(seller)["wallet_address"], int(amount), order["code"],
                                    chain_time=int(rt.engine.now().timestamp()))
            await rt.cycle()
            return {"simulation": True, "order": public_order(rt.engine, order["code"])}

    @app.websocket("/ws")
    async def websocket(socket: WebSocket):
        origin = socket.headers.get("origin")
        if origin is not None and origin not in origins:
            await socket.close(code=4403)
            return
        await socket.accept()
        rt = app.state.runtime
        draft = None
        draft_customer = None
        voice = None
        try:
            first = await asyncio.wait_for(socket.receive_json(), timeout=5)
            if not isinstance(first, dict) or first.get("type") != "authenticate":
                raise DomainError("Authenticate first")
            token = first.get("token")
            seller = rt.auth.authenticate(token)
            if seller != 1:
                raise DomainError("Session invalid for this demo")
            from .voice_connection import VoiceConnection

            async def voice_send(frame):
                rt.auth.authenticate(token)
                await asyncio.wait_for(socket.send_json(frame), timeout=2)

            voice = VoiceConnection(rt.engine, seller, voice_send, parser=voice_parser,
                                    stt_factory=voice_stt_factory, verified_live_voice=verified_live_voice)
            async with rt.operation_lock:
                rt.clients[socket] = (seller, token)
                await socket.send_json(rt.snapshot(seller))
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
                    await socket.close(code=4401)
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
                    async with rt.operation_lock:
                        kind = data.get("type")
                        if kind == "listen_start":
                            draft = None
                            draft_customer = None
                            await voice.discard()
                            if rt.watcher_status != "healthy":
                                raise DomainError("Watcher unavailable; charge disabled")
                            try:
                                await voice.start(data)
                            except Exception:
                                await voice.error("Voice unavailable or invalid audio; use offline voice simulation")
                        elif kind == "listen_stop":
                            await voice.stop()
                        elif kind == "prepare_charge":
                            await voice.discard()
                            if rt.watcher_status != "healthy":
                                raise DomainError("Watcher unavailable; charge disabled")
                            if draft is None:
                                if config.simulation:
                                    draft_customer = {"customer_id": 1001, "username": "alex"}
                                else:
                                    with rt.engine.transaction() as conn:
                                        customers = conn.execute("SELECT c.telegram_id AS customer_id, c.username FROM customers c JOIN seller_customers sc ON sc.customer_id=c.telegram_id WHERE sc.seller_id=? AND c.username IS NOT NULL", (seller,)).fetchall()
                                    if len(customers) != 1:
                                        raise DomainError("Hardcoded demo needs exactly one registered customer with a username; otherwise use an explicit voice proposal")
                                    draft_customer = dict(customers[0])
                                draft = secrets.token_urlsafe(18)
                            await socket.send_json({"type": "confirm", "draft_id": draft, "amount_nano": "500000000",
                                                    "asset": "GRAM", "customer": draft_customer["username"], "alternatives": []})
                        elif kind == "confirm":
                            did = data.get("draft_id")
                            if not isinstance(did, str):
                                raise DomainError("Unknown draft")
                            with rt.engine.transaction() as conn:
                                row = conn.execute("SELECT code FROM orders WHERE draft_id=? AND seller_id=?", (did, seller)).fetchone()
                            if row is None:
                                if rt.watcher_status != "healthy":
                                    raise DomainError("Watcher unavailable; charge disabled")
                                if draft is not None and did == draft:
                                    rt.engine.create_order(seller, draft_customer["customer_id"],
                                                           draft_customer["username"], 500_000_000, did)
                                else:
                                    proposal = voice.proposal(did)
                                    rt.engine.create_order(seller, proposal["customer_id"],
                                                           proposal["customer_username"], proposal["amount_nano"], did)
                            draft = None
                            draft_customer = None
                            await voice.discard()
                            await rt.cycle()
                        elif kind == "cancel":
                            rt.engine.cancel_order(seller, data.get("code"))
                            await rt.cycle()
                        elif kind == "discard_draft":
                            draft = None
                            draft_customer = None
                            await voice.discard()
                            await socket.send_json(rt.snapshot(seller))
                        elif kind in ("request_snapshot", "request_total"):
                            await socket.send_json(rt.snapshot(seller))
                        else:
                            raise DomainError("Unsupported command")
                except (ValueError, DomainError) as exc:
                    await socket.send_json({"type": "error", "message": str(exc) if isinstance(exc, DomainError) else "Invalid JSON"})
        except (DomainError, ValueError, asyncio.TimeoutError):
            with suppress(Exception):
                await socket.close(code=4401)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if voice is not None:
                await voice.close()
            rt.clients.pop(socket, None)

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
