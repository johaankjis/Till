"""Adapter tests: the escaped public payment page.

No real wallet interaction: link and QR assertions verify the offline link
contract (exact remainder, full code, test-only receiver) and the escaping of
all public data. The page must never offer a Pay action on terminal orders.
"""

from __future__ import annotations

from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from app import payments, payment_page
from app.contracts import DomainError
from test_adapters_support import FULL_CODE, make_order

BASE = "https://till.example"
# A regular (non-synthetic) receiver so the auto simulation banner stays off.
WALLET = "0:" + "2" * 64
FUTURE = "2030-01-01T00:00:00Z"
PAST = "2020-01-01T00:00:00Z"


def seller(wallet=WALLET, name="Sam's Coffee"):
    return {"id": 1, "display_name": name, "wallet_address": wallet, "network": "testnet"}


def render(order, slr=None, simulation=False, base=BASE):
    return payment_page.render_payment_page(order, slr or seller(), base, simulation=simulation)


def link_urls(page):
    """Extract the unescaped wallet transfer URLs rendered on the page."""
    urls = []
    for marker in ("https://app.tonkeeper.com/transfer/", "ton://transfer/"):
        if f'href="{marker}' in page:
            start = page.index(f'href="{marker}') + len('href="')
            urls.append(unescape(page[start:page.index('"', start)]))
    return urls


class TestActivePage:
    def test_pending_page_shows_public_data_and_exact_links(self):
        page = render(make_order(expires_at=FUTURE))
        assert FULL_CODE in page
        assert "Sam&#x27;s Coffee" in page  # apostrophe correctly escaped
        assert "0.5 GRAM" in page
        assert 'id="status">Pending' in page
        urls = link_urls(page)
        assert len(urls) == 2
        for url in urls:
            query = parse_qs(urlsplit(url.replace("ton://", "https://")).query)
            assert query == {"amount": ["500000000"], "text": [FULL_CODE]}
            address = url.split("/transfer/")[1].split("?")[0]
            assert address.startswith("kQ")
            assert payments.canonical_address(address) == WALLET

    def test_underpaid_links_carry_recomputed_remainder_not_stale_field(self):
        order = make_order(
            status="underpaid", received_nano="200000000",
            remaining_nano="100000000",  # deliberately stale serialized remainder
            expires_at=FUTURE,
        )
        page = render(order)
        for url in link_urls(page):
            query = parse_qs(urlsplit(url.replace("ton://", "https://")).query)
            assert query["amount"] == ["300000000"]
            assert query["text"] == [FULL_CODE]
        assert "0.3 GRAM" in page

    def test_qr_encodes_the_remainder_aware_deep_link(self):
        page = render(make_order(status="underpaid", received_nano="200000000",
                                 expires_at=FUTURE))
        assert "<svg" in page, "QR must be rendered as inline SVG"
        marker = 'data-qr="'
        start = page.index(marker) + len(marker)
        value = unescape(page[start:page.index('"', start)])
        assert value.startswith("ton://transfer/")
        query = parse_qs(urlsplit(value.replace("ton://", "https://")).query)
        assert query == {"amount": ["300000000"], "text": [FULL_CODE]}

    def test_poll_script_targets_the_public_status_endpoint(self):
        page = render(make_order(expires_at=FUTURE))
        assert f'"{BASE}/orders/{FULL_CODE}"' in page
        assert "setInterval" in page


class TestTerminalPage:
    @pytest.mark.parametrize("status", ["paid", "expired", "cancelled"])
    def test_terminal_orders_never_offer_pay(self, status):
        page = render(make_order(status=status, received_nano="200000000"))
        assert link_urls(page) == []
        assert "<svg" not in page, "terminal pages must not render a payment QR"
        assert "/transfer/" not in page

    def test_active_status_past_deadline_never_offers_pay(self):
        page = render(make_order(status="pending", expires_at=PAST))
        assert link_urls(page) == []
        assert "<svg" not in page
        assert "expired" in page.lower()

    def test_paid_page_shows_amounts_without_pay(self):
        page = render(make_order(status="paid", received_nano="600000000"))
        assert "Paid" in page
        assert "0.6 GRAM" in page
        assert "0.1 GRAM" in page  # extra shown separately
        assert 'id="status">Paid' in page

    def test_zero_remaining_active_order_has_no_pay_section(self):
        # Defensive: an inconsistent active order with zero remainder must not
        # ask for a zero-value transfer.
        page = render(make_order(status="underpaid", received_nano="500000000",
                                  expires_at=FUTURE))
        assert link_urls(page) == []


class TestEscapingAndPrivacy:
    def test_seller_markup_is_escaped(self):
        malicious = "Sam<script>alert('x')</script>"
        page = render(make_order(expires_at=FUTURE), seller(name=malicious))
        assert "<script>alert" not in page
        assert "&lt;script&gt;" in page

    def test_customer_identity_is_never_rendered(self):
        order = make_order(customer="topsecretcustomer", expires_at=FUTURE)
        page = render(order)
        assert "topsecretcustomer" not in page
        assert "@topsecretcustomer" not in page

    def test_code_and_urls_are_validated_before_rendering(self):
        for bad_code in ("till-7f3k9q2m6r8x", "TILL-7F3K9Q2M6R8", "TILL-7F3K9Q2M6R8X2"):
            with pytest.raises(DomainError):
                render(make_order(code=bad_code))
        for bad_base in ("ftp://x", "javascript:alert(1)", "till.example",
                         'https://x"><script>', "", None):
            with pytest.raises(DomainError):
                render(make_order(expires_at=FUTURE), base=bad_base)


class TestSimulationBanner:
    def test_flag_forces_the_prominent_banner(self):
        page = render(make_order(expires_at=FUTURE), simulation=True)
        assert "SIMULATION" in page
        assert "Do not send funds" in page
        assert "unowned synthetic testnet receiver" in page

    def test_synthetic_fixture_receiver_forces_the_banner(self):
        page = render(make_order(expires_at=FUTURE), slr=seller(wallet=payments.SYNTHETIC_RECEIVER))
        assert "SIMULATION" in page
        assert "Do not send funds" in page

    def test_regular_receiver_has_no_banner(self):
        page = render(make_order(expires_at=FUTURE))
        assert "SIMULATION" not in page


class TestValidation:
    def test_mainnet_seller_is_refused(self):
        with pytest.raises(DomainError, match="testnet"):
            render(make_order(expires_at=FUTURE), slr=seller(wallet="0:" + "3" * 64) | {"network": "mainnet"})

    def test_malformed_amounts_are_refused(self):
        for field, value in (("amount_nano", "500000000.0"), ("amount_nano", "abc"),
                             ("amount_nano", "0"), ("amount_nano", None),
                             ("received_nano", "-1"), ("received_nano", "1.5"),
                             ("received_nano", None)):
            with pytest.raises(DomainError):
                render(make_order(**{field: value}, expires_at=FUTURE))

    def test_malformed_timestamps_and_status_are_refused(self):
        for kwargs in ({"expires_at": "not-a-time"}, {"expires_at": "2030-01-01T00:00:00"},
                       {"expires_at": None}, {"status": "frozen"}, {"status": None}):
            with pytest.raises(DomainError):
                render(make_order(**kwargs))

    def test_malformed_seller_shapes_are_refused(self):
        with pytest.raises(DomainError):
            render(make_order(expires_at=FUTURE), slr={"id": 1})
        with pytest.raises(DomainError):
            render(make_order(expires_at=FUTURE), slr=seller(wallet="garbage"))
