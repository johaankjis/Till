"""Public payment page rendering for ``/pay/{full_code}``.

Contract: docs/15-milestone-2-contracts.md (adapter contract), docs/05-payment-flow.md
("Customer handoff") and docs/08-api-reference.md (public endpoints). Handoff
notes for the manager (reported; no shared types were changed):

* The page recomputes the remainder/extra from ``amount_nano``/``received_nano``
  on every render ("recompute remaining nano on every visit"); the serialized
  ``remaining_nano``/``extra_nano`` fields are ignored.
* Wallet links (``ton://`` deep link and Tonkeeper HTTPS) and the QR — which
  encodes the ``ton://`` deep link carrying the exact recomputed remainder and
  the full code — are offered ONLY while the order is active (pending or
  underpaid) and before its expiry. Paid/expired/cancelled pages never offer a
  Pay action, and neither does an active-status page whose deadline already
  passed (the engine expires such orders before serving).
* The page renders only public data: seller display name, full code, amounts
  and status. Customer usernames and chat ids are never included.
* ``simulation=True`` renders the prominent SIMULATION / do-not-send-funds
  banner; the synthetic unowned fixture receiver (``0:`` + 64 ``1`` digits)
  forces the banner regardless of the flag.
* Safe status polling: the embedded script polls only the documented public
  minimal ``GET /orders/{code}`` endpoint, updates the displayed status and
  amounts, and removes the pay section as soon as the order is terminal. It
  swallows all errors so a dead endpoint never breaks the page.
"""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape
import io
import json
import re
from urllib.parse import urlsplit

from app import payments
from app.contracts import DomainError

_STATUSES = ("pending", "underpaid", "paid", "expired", "cancelled")
_STATUS_LABELS = {
    "pending": "Pending",
    "underpaid": "Partially paid",
    "paid": "Paid",
    "expired": "Expired",
    "cancelled": "Cancelled",
}
_ACTIVE = ("pending", "underpaid")
_STYLE = """
body{font-family:system-ui,sans-serif;max-width:32rem;margin:2rem auto;padding:0 1rem;color:#111}
.simulation{background:#7a1f1f;color:#fff;padding:1rem;border-radius:.5rem;font-weight:700;text-align:center}
.code{font-family:monospace;font-size:1.4rem;letter-spacing:.08rem;background:#f2f2f2;padding:.6rem;border-radius:.4rem;text-align:center;overflow-wrap:anywhere}
.status{display:inline-block;padding:.2rem .7rem;border-radius:1rem;background:#e8e8e8;font-weight:600}
.status.paid{background:#0d6a3f;color:#fff}.status.pending,.status.underpaid{background:#8a6d00;color:#fff}
.status.expired,.status.cancelled{background:#555;color:#fff}
dl.amounts div{display:flex;justify-content:space-between;padding:.2rem 0;border-bottom:1px solid #eee}
.pay{margin:1.5rem 0}.pay a{display:inline-block;margin:.3rem .4rem .3rem 0;padding:.6rem 1rem;border-radius:.4rem;background:#0d6d94;color:#fff;text-decoration:none}
.qr{margin:1rem auto;width:14rem}
.note{color:#555;font-size:.9rem;margin-top:2rem}
"""


def _parse_rfc3339(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise DomainError(f"{field} must be an RFC 3339 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise DomainError(f"{field} is not an RFC 3339 timestamp") from None
    if parsed.tzinfo is None:
        raise DomainError(f"{field} must carry a timezone")
    return parsed


def _normalize_base(public_base_url: str) -> str:
    if not isinstance(public_base_url, str):
        raise DomainError("public_base_url must be a string")
    parts = urlsplit(public_base_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise DomainError("public_base_url must be an http(s) URL")
    if any(character in public_base_url for character in "<>\"' "):
        raise DomainError("public_base_url contains invalid characters")
    return public_base_url.rstrip("/")


def _qr_svg(data: str) -> str:
    import qrcode
    import qrcode.image.svg

    image = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage)
    buffer = io.BytesIO()
    image.save(buffer)
    svg = buffer.getvalue().decode("utf-8")
    # Drop the XML declaration so the SVG embeds cleanly inline in HTML.
    return svg[svg.index("<svg"):]


def render_payment_page(order: dict, seller: dict, public_base_url: str,
                        *, simulation: bool = False, now: datetime | None = None) -> str:
    """Render the escaped public payment page for one serialized order.

    ``order`` is an engine-serialized order dict (docs/15) and ``seller`` the
    engine-serialized seller dict. Only public fields are rendered; customer
    identity is ignored even if present.
    """
    if not isinstance(order, dict) or not isinstance(seller, dict):
        raise DomainError("order and seller must be dictionaries")
    code = order.get("code")
    if not isinstance(code, str) or not payments.ORDER_CODE.fullmatch(code):
        raise DomainError("order code is malformed")
    status = order.get("status")
    if status not in _STATUSES:
        raise DomainError("order status is unknown")
    amount = payments.parse_nano(order.get("amount_nano"))
    received_text = order.get("received_nano")
    if not isinstance(received_text, str) or not re.fullmatch(r"[0-9]{1,20}", received_text) or int(received_text) > 2**64 - 1:
        raise DomainError("received total is invalid")
    received = int(received_text)
    expires_at = _parse_rfc3339(order.get("expires_at"), "expires_at")

    seller_name = seller.get("display_name")
    if not isinstance(seller_name, str) or not seller_name.strip():
        raise DomainError("seller display name is missing")
    if seller.get("network") != "testnet":
        raise DomainError("refusing to render a payment page for a non-testnet seller")
    canonical = payments.canonical_address(seller.get("wallet_address"))

    base = _normalize_base(public_base_url)
    # Recompute on every visit; never trust the serialized remainder.
    remaining = max(amount - received, 0)
    extra = max(received - amount, 0)
    now = now if now is not None else datetime.now(timezone.utc)
    deadline_passed = expires_at <= now
    active = status in _ACTIVE and not deadline_passed and remaining > 0
    simulation = bool(simulation) or canonical == payments.SYNTHETIC_RECEIVER

    amount_gram = payments.format_gram(amount)
    received_gram = payments.format_gram(received)
    remaining_gram = payments.format_gram(remaining)
    extra_gram = payments.format_gram(extra)

    pay_section = ""
    if active:
        links = payments.payment_links(canonical, remaining, code)
        pay_section = f"""
<section id="pay" class="pay">
  <p>Pay exactly {escape(remaining_gram)} GRAM to this order with the comment
  <strong>{escape(code)}</strong> (testnet only).</p>
  <div class="qr" data-qr="{escape(links['ton_uri'], quote=True)}">{_qr_svg(links['ton_uri'])}</div>
  <a href="{escape(links['tonkeeper_https'], quote=True)}">Open in Tonkeeper</a>
  <a href="{escape(links['ton_uri'], quote=True)}">Open wallet app</a>
</section>"""
    elif status in _ACTIVE:
        pay_section = """
<section class="pay">
  <p>This order has expired; no payment action is offered.</p>
</section>"""

    banner = ""
    if simulation:
        banner = """
<section class="simulation" role="alert">
  SIMULATION — This is a demo page for an unowned synthetic testnet receiver.
  Do not send funds. No real payment is expected or tracked.
</section>"""

    def display_time(value: str) -> str:
        return value.replace("+00:00", "Z")

    if status in _ACTIVE:
        expiry_line = (
            f"Expires {escape(display_time(expires_at.isoformat()))}"
            if not deadline_passed
            else "Deadline passed"
        )
    else:
        closed_at = order.get("paid_at") or order.get("cancelled_at")
        closed = closed_at if isinstance(closed_at, str) and closed_at else display_time(
            expires_at.isoformat()
        )
        expiry_line = f"Closed {escape(closed)}"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Till payment {escape(code)}</title>
<style>{_STYLE}</style>
</head>
<body>
{banner}
<main>
  <h1>{escape(seller_name)}</h1>
  <p class="code">{escape(code)}</p>
  <p class="status {escape(status)}" id="status">{escape(_STATUS_LABELS[status])}</p>
  <dl class="amounts">
    <div><dt>Requested</dt><dd id="amount">{escape(amount_gram)} GRAM</dd></div>
    <div><dt>Received</dt><dd id="received">{escape(received_gram)} GRAM</dd></div>
    <div><dt>Remaining</dt><dd id="remaining">{escape(remaining_gram)} GRAM</dd></div>
    <div><dt>Extra</dt><dd id="extra">{escape(extra_gram)} GRAM</dd></div>
  </dl>
  <p class="expiry">{expiry_line}</p>
  {pay_section}
  <p class="note">Payments found after expiry need attention, even if sent earlier. Testnet demo only.</p>
</main>
<script>
(function () {{
  "use strict";
  var endpoint = {_js_string(base + "/orders/" + code)};
  var initialRemaining = {_js_string(str(remaining))};
  var pay = document.getElementById("pay");
  function gram(value) {{
    value = String(value || "0");
    while (value.length < 10) {{ value = "0" + value; }}
    var whole = value.slice(0, value.length - 9) || "0";
    var fraction = value.slice(value.length - 9).replace(/0+$/, "");
    return fraction ? whole + "." + fraction : whole;
  }}
  function set(id, text) {{
    var element = document.getElementById(id);
    if (element) {{ element.textContent = text; }}
  }}
  function refresh() {{
    fetch(endpoint, {{cache: "no-store"}})
      .then(function (response) {{ return response.json(); }})
      .then(function (data) {{
        if (!data || typeof data !== "object") {{ return; }}
        var status = String(data.status || "");
        set("status", status);
        set("received", gram(data.received_nano) + " GRAM");
        set("remaining", gram(data.remaining_nano) + " GRAM");
        set("extra", gram(data.extra_nano) + " GRAM");
        if (status === "paid" || status === "expired" || status === "cancelled") {{
          if (pay) {{ pay.remove(); pay = null; }}
        }} else if (pay && String(data.remaining_nano) !== initialRemaining) {{
          // Refresh server-rendered links/QR as well as displayed amounts.
          window.location.reload();
        }}
      }})
      .catch(function () {{ /* keep the page usable when polling fails */ }});
  }}
  setInterval(refresh, 4000);
}})();
</script>
</body>
</html>"""


def _js_string(value: str) -> str:
    """Serialize a validated URL/code string into a JSON string literal."""
    return json.dumps(value)
