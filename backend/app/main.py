"""Manager-owned HTTP/WebSocket composition. Default and currently enabled mode: MOCK."""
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


PUBLIC_FIELDS = ("code", "status", "amount_nano", "received_nano", "remaining_nano", "extra_nano", "expires_at")
DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")


def public_order(engine, code):
    order = engine.get_order(code)
    if order is None:
        raise HTTPException(404, "Unknown order")
    result = {key: order[key] for key in PUBLIC_FIELDS}
    result["seller_name"] = engine.get_seller(order["seller_id"])["display_name"]
    result["simulation"] = True
    return result


class Runtime:
    def __init__(self, database, public_base_url, clock=None):
        from .telegram import BotAdapter
        from .watcher import Watcher
        from .mock_state import PersistentMockChain, PersistentMockTelegram
        self.engine = OrderEngine(database, clock=clock)
        try:
            require_mock_seller(self.engine)
            self.auth = Auth(self.engine)
            self.chain = PersistentMockChain(str(database) + ".mock-chain.json", self.engine.get_seller(1)["wallet_address"])
            self.watcher = Watcher(self.engine, self.chain, clock=self.engine.now)
            self.transport = PersistentMockTelegram(str(database) + ".mock-telegram.json")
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
        data["simulation"] = True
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
               poll_interval=0.5, clock=None, voice_parser=None, voice_stt_factory=None,
               verified_live_voice=False):
    if type(verified_live_voice) is not bool or (verified_live_voice and
            (voice_parser is None or voice_stt_factory is None or getattr(voice_parser, "simulation", True) is not False)):
        raise ValueError("Live voice requires explicit verified capture, STT and parser configuration")
    selected_mode = mode or os.environ.get("TILL_MODE", "mock")
    if selected_mode != "mock" or os.environ.get("TON_NETWORK", "testnet") != "testnet":
        raise ValueError("Only mock testnet mode is enabled; live integrations require separate verification")
    database = database_path or os.environ.get("DATABASE_PATH", "./till.db")
    base_url = public_base_url or os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:8000")
    origins = tuple(allowed_origins or [value.strip() for value in os.environ.get("ALLOWED_ORIGINS", ",".join(DEFAULT_ORIGINS)).split(",") if value.strip()])

    @asynccontextmanager
    async def lifespan(app):
        rt = Runtime(database, base_url, clock)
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

    app = FastAPI(title="Till — simulated testnet thin flow", lifespan=lifespan)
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
        return {"status": "ok", "mode": "mock", "network": "testnet"}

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
            return public_order(app.state.runtime.engine, code)

    @app.get("/pay/{code}", response_class=HTMLResponse)
    async def pay(code: str):
        from .payment_page import render_payment_page
        rt = app.state.runtime
        async with rt.operation_lock:
            public_order(rt.engine, code)  # validates existence and runs expiry
            order = rt.engine.get_order(code)
            seller = rt.engine.get_seller(order["seller_id"])
            return render_payment_page(order, seller, rt.public_base_url, simulation=True)

    @app.get("/demo/messages")
    async def messages(request: Request):
        seller_for(request)
        rows = app.state.runtime.transport.messages
        messages = [dict(row, chat_id=row.get("chat", {}).get("id")) for row in rows.values()]
        return {"simulation": True, "messages": messages,
                "events": app.state.runtime.transport.events}

    @app.post("/demo/transactions")
    async def simulate(request: Request):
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
                                draft = secrets.token_urlsafe(18)
                            await socket.send_json({"type": "confirm", "draft_id": draft, "amount_nano": "500000000",
                                                    "asset": "GRAM", "customer": "alex", "alternatives": []})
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
                                    rt.engine.create_order(seller, 1001, "alex", 500_000_000, did)
                                else:
                                    proposal = voice.proposal(did)
                                    rt.engine.create_order(seller, proposal["customer_id"],
                                                           proposal["customer_username"], proposal["amount_nano"], did)
                            draft = None
                            await voice.discard()
                            await rt.cycle()
                        elif kind == "cancel":
                            rt.engine.cancel_order(seller, data.get("code"))
                            await rt.cycle()
                        elif kind == "discard_draft":
                            draft = None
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


app = create_app()
