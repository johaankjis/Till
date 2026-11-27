"""Telegram transports and bot adapter for Till order requests and onboarding.

Contract: docs/15-milestone-2-contracts.md (adapter contract) and docs/08-api-reference.md
("Telegram"). Handoff notes for the manager (reported; no shared types were changed):

* :class:`BotAdapter` sends/edits one request message per order and edits the
  SAME message for remainder updates and the Paid receipt; it never sends a
  separate receipt message. Acks are fingerprint-aware through the engine:
  ``ack_notification(code, chat_id, message_id, status, received_nano)`` is
  called with exactly the status/accepted sum that was rendered, and only the
  engine decides whether the state still matches before clearing the pending
  flag. Delivery failures go to ``fail_notification`` with a redacted message
  and stay pending for retry.
* Engine serialization provides ``telegram_chat_id`` at order creation for
  the first send as well as later edits. ``chat_id`` is accepted only as a
  compatibility fallback for standalone adapter test doubles.
* ``handle_update`` performs the idempotent membership upsert from the update's
  numeric IDs only. M9 (docs/72 §6): the payload ``m_<slug>`` resolves to an
  ACTIVE merchant through the engine (12 random characters; not enumerable);
  the legacy ``s_1`` keeps working for seller 1 only; any other ``s_<n>`` and
  any unknown or suspended slug is ignored and grants no membership. Plain ``/start`` and ``/help`` instruction replies
  (docs/08) are composition-level concerns and are intentionally not sent
  here. The manager validates the webhook secret before calling.
* :class:`TelegramHTTPTransport` is for future authorized use only. The token
  is constructor-injected, never discovered, appears only in the request URL
  and is never placed in any exception message or log.
* Milestone 4 compatible addition (reported): ``get_me`` performs the
  read-only Bot API ``getMe`` account diagnostic on both transports. It never
  sends or edits a message, and a successful account check does not establish
  delivery acceptance; sending/editing requires separate explicit
  authorization.
* Milestone 6D-R2 (docs/42 §7): when the engine attaches a
  ``delayed_confirmation`` (an on-chain payment sent before expiry but confirmed
  after it), the SAME order message is edited to say so calmly: confirmed late
  because the network confirmation was delayed, and paid on chain at the exact UTC
  chain time before the order expired. It always follows an earlier EXPIRED edit
  through the ordinary ``telegram_sync_pending`` flow; no new message type or path.
* docs/43: when the engine attaches an ``allocation_correction`` (an existing late
  receipt allocated by the offline, owner-approved correction), the SAME message is
  edited to the PAID text with a distinct line: "Payment reconciled after review.
  Received on-chain before expiry." plus the exact UTC chain time. It is never the
  automatic delayed-confirmation wording and uses the same outbox and ack fingerprint.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
import urllib.error
import urllib.request

from app import payments
from app.contracts import DomainError

_CANONICAL_TS = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}:[0-9]{2}:[0-9]{2})Z")
_SAFE_TEXT = re.compile(r"https?://\S+")
ACTIVE_STATUSES = ("pending", "underpaid")
TERMINAL_STATUSES = ("paid", "expired", "cancelled")


class TelegramError(RuntimeError):
    """Generic transport failure; never carries the token or a token-bearing URL."""


def _redact(message: str) -> str:
    """Return a short, seller-safe error string with URLs stripped."""
    text = _SAFE_TEXT.sub("[url-redacted]", str(message))
    text = "".join(character if character.isprintable() else " " for character in text)
    return re.sub(r"\s+", " ", text).strip()[:200] or "telegram delivery failed"


def _numeric_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class MockTelegramTransport:
    """In-memory transport: simulated message ids, recorded sends/edits, no network."""

    simulated = True

    def __init__(self) -> None:
        self.messages: dict[int, dict] = {}
        self.events: list[dict] = []
        self._next_id = 1000
        self._send_failures = 0
        self._edit_failures = 0

    def fail_next_send(self, times: int = 1) -> None:
        """Script the next ``times`` send attempts to fail (test/demo support)."""
        self._send_failures += times

    def fail_next_edit(self, times: int = 1) -> None:
        """Script the next ``times`` edit attempts to fail (test/demo support)."""
        self._edit_failures += times

    async def get_me(self) -> dict:
        """Return the scripted read-only bot identity; no message is sent."""
        self.events.append({"op": "get_me", "ok": True, "error": None})
        return {"id": 7001, "is_bot": True, "first_name": "Till Mock Bot",
                "username": "till_mock_bot", "mock": True}

    async def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None) -> dict:
        if not _numeric_id(chat_id):
            raise TelegramError("chat id must be numeric")
        event = {"op": "send", "chat_id": chat_id, "text": text,
                 "reply_markup": reply_markup, "ok": True, "error": None}
        try:
            if self._send_failures > 0:
                self._send_failures -= 1
                raise TelegramError("simulated send failure")
            message_id = self._next_id
            self._next_id += 1
            message = {"message_id": message_id, "chat": {"id": chat_id},
                       "date": int(time.time()), "text": text, "reply_markup": reply_markup,
                       "edits": 0, "mock": True}
            self.messages[message_id] = message
            event["message_id"] = message_id
            return dict(message)
        except TelegramError as exc:
            event["ok"] = False
            event["error"] = str(exc)
            raise
        finally:
            self.events.append(event)

    async def edit_message(self, chat_id: int, message_id: int, text: str,
                           reply_markup: dict | None = None) -> dict:
        if not _numeric_id(chat_id) or not _numeric_id(message_id):
            raise TelegramError("chat id and message id must be numeric")
        event = {"op": "edit", "chat_id": chat_id, "message_id": message_id, "text": text,
                 "reply_markup": reply_markup, "ok": True, "error": None}
        try:
            if self._edit_failures > 0:
                self._edit_failures -= 1
                raise TelegramError("simulated edit failure")
            message = self.messages.get(message_id)
            if message is None:
                raise TelegramError("unknown message id")
            if message["chat"]["id"] != chat_id:
                raise TelegramError("message belongs to a different chat")
            message["text"] = text
            message["reply_markup"] = reply_markup
            message["edits"] += 1
            return dict(message)
        except TelegramError as exc:
            event["ok"] = False
            event["error"] = str(exc)
            raise
        finally:
            self.events.append(event)


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise TelegramError("Telegram redirect refused")


def _telegram_urlopen(request, *, timeout):
    # Do not inherit proxies or follow a token-bearing request to another host.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirect())
    return opener.open(request, timeout=timeout)


class TelegramHTTPTransport:
    """Real Bot API transport for future authorized use only.

    The token is constructor-injected; the transport never reads the
    environment, never logs, uses a bounded timeout and response size, and
    raises :class:`TelegramError` with static generic messages so the
    token-bearing URL can never leak through an exception.
    """

    API_BASE = "https://api.telegram.org"

    def __init__(self, token: str, *, timeout: float = 10.0,
                 max_response_bytes: int = 1_000_000) -> None:
        if not isinstance(token, str) or not token:
            raise DomainError("telegram token must be a non-empty string")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("timeout must be a positive number")
        self._token = token
        self._timeout = float(timeout)
        self._max_response = max_response_bytes

    async def get_me(self) -> dict:
        """Read-only ``getMe`` account diagnostic; no message is sent/edited."""
        return await asyncio.to_thread(self._call, "getMe", {})

    async def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None) -> dict:
        payload = {"chat_id": chat_id, "text": text}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return await asyncio.to_thread(self._call, "sendMessage", payload)

    async def edit_message(self, chat_id: int, message_id: int, text: str,
                           reply_markup: dict | None = None) -> dict:
        payload = {"chat_id": chat_id, "message_id": message_id, "text": text}
        # Explicitly clear the original Pay keyboard on terminal receipts.
        payload["reply_markup"] = reply_markup if reply_markup is not None else {"inline_keyboard": []}
        return await asyncio.to_thread(self._call, "editMessageText", payload)

    def _call(self, method: str, payload: dict) -> dict:
        url = f"{self.API_BASE}/bot{self._token}/{method}"
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with _telegram_urlopen(request, timeout=self._timeout) as response:
                body = response.read(self._max_response + 1)
        except Exception:
            # Never chain the original exception: its args can carry the
            # token-bearing URL (e.g. HTTPError.url).
            raise TelegramError("Telegram API request failed") from None
        if len(body) > self._max_response:
            raise TelegramError("Telegram response exceeds the size bound")
        try:
            parsed = json.loads(body)
        except ValueError:
            raise TelegramError("Telegram API returned an invalid response") from None
        if not isinstance(parsed, dict) or parsed.get("ok") is not True \
                or not isinstance(parsed.get("result"), dict):
            raise TelegramError("Telegram API request was not accepted")
        return parsed["result"]


class BotAdapter:
    """Sync pending order notifications and onboard customers from bot updates."""

    def __init__(self, transport, public_base_url: str) -> None:
        if not isinstance(public_base_url, str) or not re.match(r"https?://", public_base_url):
            raise DomainError("public_base_url must be an http(s) URL")
        self._transport = transport
        self._base = public_base_url.rstrip("/")

    async def sync_pending(self, engine, seller_id: int = 1) -> None:
        """Send or edit every pending order request for the seller.

        One request message per order, edited in place for remainder updates
        and the Paid receipt; no separate receipt message is ever sent.
        """
        seller = engine.get_seller(seller_id)
        seller_name = str(seller.get("display_name") or "") if isinstance(seller, dict) else ""
        for order in engine.pending_notifications(seller_id):
            code = order.get("code") if isinstance(order, dict) else None
            if not isinstance(code, str) or not payments.ORDER_CODE.fullmatch(code):
                # Structurally invalid queue entry: there is no order to
                # persist a delivery error against, so it is skipped safely.
                continue
            try:
                await self._sync_one(engine, order, code, seller_name)
            except TelegramError as exc:
                engine.fail_notification(code, _redact(str(exc)))
            except Exception:
                engine.fail_notification(code, "telegram delivery failed")

    async def _sync_one(self, engine, order: dict, code: str, seller_name: str) -> None:
        status = str(order.get("status") or "")
        try:
            amount = payments.parse_nano(order.get("amount_nano"))
            received_text = order.get("received_nano")
            if not isinstance(received_text, str) or not re.fullmatch(r"[0-9]{1,20}", received_text) or int(received_text) > 2**64 - 1:
                raise DomainError("received total is invalid")
            received = int(received_text)
        except DomainError:
            engine.fail_notification(code, "order amount data is invalid")
            return
        remaining = max(amount - received, 0)
        message_id = order.get("telegram_message_id")
        chat_id = order.get("telegram_chat_id")
        if chat_id is None:
            chat_id = order.get("chat_id")
        if not _numeric_id(chat_id):
            engine.fail_notification(code, "order has no telegram chat identity")
            return
        text, reply_markup = self._compose(
            status, seller_name, code, order.get("customer"), amount, received, remaining,
            delayed=order.get("delayed_confirmation"), correction=order.get("allocation_correction"),
        )
        try:
            if message_id is None:
                result = await self._transport.send_message(chat_id, text, reply_markup)
                sent_id = result.get("message_id")
                if not _numeric_id(sent_id):
                    raise TelegramError("transport returned no message identity")
            else:
                result = await self._transport.edit_message(chat_id, message_id, text, reply_markup)
                sent_id = message_id
        except TelegramError as exc:
            engine.fail_notification(code, _redact(str(exc)))
            return
        engine.ack_notification(code, chat_id, sent_id, status, str(received))

    @staticmethod
    def _chain_time_text(delayed: object) -> str | None:
        """``YYYY-MM-DD HH:MM:SS UTC`` for a delayed confirmation, or None if absent/invalid."""
        if not isinstance(delayed, dict):
            return None
        value = delayed.get("chain_time")
        match = _CANONICAL_TS.fullmatch(value) if isinstance(value, str) else None
        return f"{match.group(1)} {match.group(2)} UTC" if match else None

    def _compose(self, status: str, seller_name: str, code: str, customer: object,
                 amount: int, received: int, remaining: int, *, delayed: object = None,
                 correction: object = None) -> tuple[str, dict | None]:
        """Render the request text and keyboard for the CURRENT order state."""
        chain_time = self._chain_time_text(delayed)
        corrected_chain_time = self._chain_time_text(correction)
        pay_url = f"{self._base}/pay/{code}"
        who = f"@{customer}" if isinstance(customer, str) and customer else "customer"
        amount_gram = payments.format_gram(amount)
        received_gram = payments.format_gram(received)
        remaining_gram = payments.format_gram(remaining)
        if status == "pending":
            text = f"Pay {amount_gram} GRAM to {seller_name}\n{code} · {who}"
            markup = {"inline_keyboard": [[{"text": f"Pay {amount_gram} GRAM", "url": pay_url}]]}
        elif status == "underpaid":
            text = (
                f"Payment short for {seller_name}\n"
                f"Received {received_gram} of {amount_gram} GRAM · remaining {remaining_gram} GRAM\n"
                f"{code} · {who}"
            )
            markup = {"inline_keyboard": [[{"text": f"Pay {remaining_gram} GRAM", "url": pay_url}]]}
        elif status == "paid":
            overpaid = f"\nReceived {received_gram} GRAM" if received > amount else ""
            late = ""
            if corrected_chain_time is not None:
                late = (f"\nPayment reconciled after review. Received on-chain before expiry "
                        f"(sent on chain at {corrected_chain_time}).")
            elif chain_time is not None:
                late = (f"\nConfirmed late: the network confirmation was delayed. "
                        f"Paid on chain at {chain_time}, before the order expired.")
            text = f"PAID · {amount_gram} GRAM to {seller_name}{overpaid}{late}\n{code} · {who}"
            markup = None
        elif status == "expired":
            partial = f"\nReceived {received_gram} GRAM (kept for review)" if received > 0 else ""
            if chain_time is not None and received > 0:
                partial += (f"\nA payment sent on chain at {chain_time}, before the order expired, was "
                            f"confirmed late because the network confirmation was delayed.")
            text = f"EXPIRED · {amount_gram} GRAM order for {seller_name}{partial}\n{code} · {who}"
            markup = None
        elif status == "cancelled":
            partial = f"\nReceived {received_gram} GRAM (kept for review)" if received > 0 else ""
            text = f"CANCELLED · {amount_gram} GRAM order for {seller_name}{partial}\n{code} · {who}"
            markup = None
        else:
            raise DomainError(f"unknown order status for notification: {status}")
        return text, markup

    async def handle_update(self, engine, update: dict, seller_id: int = 1) -> dict:
        """Idempotently upsert customer membership for ``/start m_<slug>`` (or legacy ``s_1``).

        Only verified Telegram numeric IDs are used. ``m_<slug>`` must resolve to an active
        merchant (``engine.merchant_by_slug``); ``s_1`` is accepted for seller 1 only, and only
        while seller 1 is active when the engine can tell; every other payload is ignored.
        ``seller_id`` is kept for call compatibility and no longer selects the merchant: the
        payload does. Returns a small result dict (compatible extension, reported).
        """
        result = {"action": "ignored", "seller_id": None,
                  "telegram_id": None, "chat_id": None, "username": None}
        if not isinstance(update, dict):
            return result
        message = update.get("message")
        if not isinstance(message, dict):
            return result
        text = message.get("text")
        if not isinstance(text, str) or not text.startswith("/start"):
            return result
        sender = message.get("from")
        chat = message.get("chat")
        if not isinstance(sender, dict) or not isinstance(chat, dict):
            return result
        telegram_id = sender.get("id")
        chat_id = chat.get("id")
        if not _numeric_id(telegram_id) or not _numeric_id(chat_id):
            return result
        from app.merchants import parse_onboarding_payload
        parsed = parse_onboarding_payload(text[len("/start"):].strip())
        if parsed is None:
            return result
        kind, value = parsed
        if kind == "legacy":
            target = 1
            is_active = getattr(engine, "merchant_is_active", None)
            try:
                if callable(is_active) and not is_active(target):
                    return result
            except DomainError:
                return result
        else:
            resolve = getattr(engine, "merchant_by_slug", None)
            target = resolve(value) if callable(resolve) else None
            if target is None:
                return result
        seller_id = target
        username = sender.get("username")
        if isinstance(username, str):
            username = username.lstrip("@").lower() or None
        else:
            username = None
        engine.upsert_customer(seller_id, telegram_id, chat_id, username)
        return {"action": "upserted", "seller_id": seller_id,
                "telegram_id": telegram_id, "chat_id": chat_id, "username": username}
