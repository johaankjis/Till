"""Adapter tests: addresses, wallet links and strict testnet normalization.

Evidence distinction (task contract): the verified probes/ton fixtures prove
only a narrow incoming profile. The tests below pin the adapter to that
profile — accepted rows reproduce the exact probe field mapping, everything
outside it classifies as skip or unsupported — and acceptance never implies
wallet settlement, allocation or a sale.
"""

from __future__ import annotations

import base64
import binascii
from copy import deepcopy
from urllib.parse import parse_qs, urlsplit

import pytest

from app import payments
from app.contracts import DomainError
from test_adapters_support import FULL_CODE, RECEIVER, load_probe_fixture

PROBE_PUBLIC_ACCOUNT = "0QD36XRy1ISfSB8zmlSQKBsa5bmeixAWwD6vUUhOXXur8ZLd"
PROBE_PUBLIC_RAW = "0:f7e97472d4849f481f339a5490281b1ae5b99e8b1016c03eaf51484e5d7babf1"


def friendly_raw(hex_account: str, tag: int, workchain: int = 0) -> str:
    payload = bytes([tag, workchain & 0xFF]) + bytes.fromhex(hex_account)
    wire = payload + binascii.crc_hqx(payload, 0).to_bytes(2, "big")
    return base64.urlsafe_b64encode(wire).decode("ascii")


class TestCanonicalAddress:
    def test_raw_addresses_are_lowercased(self):
        assert payments.canonical_address("0:" + "AB" * 32) == "0:" + "ab" * 32
        assert payments.canonical_address("-1:" + "AB" * 32) == "-1:" + "ab" * 32

    def test_probe_public_friendly_test_address(self):
        assert payments.canonical_address(PROBE_PUBLIC_ACCOUNT) == PROBE_PUBLIC_RAW

    def test_mainnet_friendly_is_valid_but_not_network_safe(self):
        raw = "0:" + "2a" * 32
        assert payments.canonical_address(friendly_raw("2a" * 32, 0x11)) == raw

    def test_test_only_friendly_forms(self):
        raw = "0:" + "3b" * 32
        assert payments.canonical_address(friendly_raw("3b" * 32, 0x91)) == raw
        assert payments.canonical_address(friendly_raw("3b" * 32, 0xD1)) == raw

    def test_rejections(self):
        for bad in (
            None, 123, "", "0:" + "ab" * 31, "0:" + "ab" * 33, "2:" + "ab" * 32,
            "0:" + "zz" * 32, PROBE_PUBLIC_ACCOUNT[:-1] + "A", "EQ" + "A" * 46,
            "ton://transfer", "0:0000000000000000000000000000000000000000000000000000000000000000 ",
        ):
            with pytest.raises(DomainError):
                payments.canonical_address(bad)


class TestPaymentLinks:
    def _query(self, url):
        return parse_qs(urlsplit(url).query)

    def test_links_carry_exact_remainder_and_full_code(self):
        links = payments.payment_links(RECEIVER, 500000001, FULL_CODE)
        assert set(links) == {"ton_uri", "tonkeeper_https"}
        for url in links.values():
            query = self._query(url)
            assert query == {"amount": ["500000001"], "text": [FULL_CODE]}
            assert "/transfer/" in url

    def test_link_receiver_is_test_only_and_round_trips(self):
        links = payments.payment_links(RECEIVER, 500000000, FULL_CODE)
        for url in links.values():
            address = url.split("/transfer/")[1].split("?")[0]
            assert address.startswith("kQ"), "encoded receiver must carry the test-only flag"
            assert payments.canonical_address(address) == RECEIVER

    def test_friendly_test_receiver_is_accepted(self):
        raw = "0:" + "4c" * 32
        links = payments.payment_links(friendly_raw("4c" * 32, 0xD1), 500000000, FULL_CODE)
        address = links["ton_uri"].split("/transfer/")[1].split("?")[0]
        assert payments.canonical_address(address) == raw
        assert address.startswith("kQ")

    def test_mainnet_friendly_receiver_is_rejected(self):
        with pytest.raises(DomainError, match="mainnet"):
            payments.payment_links(friendly_raw("5d" * 32, 0x11), 500000000, FULL_CODE)
        with pytest.raises(DomainError, match="mainnet"):
            payments.payment_links(friendly_raw("5d" * 32, 0x51), 500000000, FULL_CODE)

    def test_corrupted_receiver_is_rejected(self):
        with pytest.raises(DomainError):
            payments.payment_links(PROBE_PUBLIC_ACCOUNT[:-1] + "A", 500000000, FULL_CODE)
        with pytest.raises(DomainError):
            payments.payment_links("not-an-address", 500000000, FULL_CODE)

    def test_amount_must_be_exact_positive_int(self):
        for bad in (True, False, 0, -1, 1.5, "500000000", 2**63, None):
            with pytest.raises(DomainError):
                payments.payment_links(RECEIVER, bad, FULL_CODE)
        assert payments.payment_links(RECEIVER, 2**63 - 1, FULL_CODE)["ton_uri"]

    def test_code_must_be_one_full_permanent_code(self):
        for bad in (
            "till-7f3k9q2m6r8x", "TILL-7F3K9Q2M6R8", "TILL-7F3K9Q2M6R8X2",
            "TILL-7F3K9Q2M6R8I", "TILL-7F3K9Q2M6R8O", "TILL-7F3K9Q2M6R8 ",
            "…2M6R8X", "", None, 123,
        ):
            with pytest.raises(DomainError):
                payments.payment_links(RECEIVER, 500000000, bad)


class TestNanoHelpers:
    def test_parse_nano(self):
        assert payments.parse_nano("500000000") == 500000000
        assert payments.parse_nano("0", allow_zero=True) == 0
        assert payments.parse_nano("9223372036854775807") == 2**63 - 1
        for bad in ("0", "-1", "1.5", "abc", "", "1e3", "0x10", 500, None, True):
            with pytest.raises(DomainError):
                payments.parse_nano(bad)
        with pytest.raises(DomainError):
            payments.parse_nano("9223372036854775808")

    def test_format_gram(self):
        assert payments.format_gram(500000000) == "0.5"
        assert payments.format_gram(1500000000) == "1.5"
        assert payments.format_gram(1) == "0.000000001"
        assert payments.format_gram(1234567890123) == "1234.567890123"
        assert payments.format_gram(0) == "0"
        for bad in (True, -1, "500", None, 0.5):
            with pytest.raises(DomainError):
                payments.format_gram(bad)


class TestNormalizeLiveEvidence:
    """The adapter must reproduce the verified probe field mapping exactly."""

    def test_live_generic_comment_fixture_is_accepted(self):
        fixture = load_probe_fixture("live-generic-comment")
        result = payments.normalize_transaction(
            fixture["transaction"], fixture["account"], fixture["observed_at"]
        )
        assert result.disposition == "accepted"
        assert result.reason == ""
        payment = result.payment
        assert payment.receiving_account == fixture["account"]
        assert payment.amount_nano == 1050000000
        assert payment.comment == "Yes"
        assert payment.tx_lt == "100381424000003"
        assert payment.tx_hash == base64.b64decode(fixture["transaction"]["hash"]).hex()
        assert payment.chain_time == "2026-10-02T12:06:21Z"
        assert payment.network == "testnet"
        assert payment.observed_at == fixture["observed_at"]
        # Distinction from a Till payment: this verified evidence is a generic
        # incoming transfer with no order code; acceptance here only proves the
        # narrow profile, never an allocation or a sale.
        assert "TILL-" not in (payment.comment or "")

    def test_synthetic_till_code_fixture_is_accepted(self):
        fixture = load_probe_fixture("synthetic-till-code")
        result = payments.normalize_transaction(fixture["transaction"], fixture["account"])
        assert result.disposition == "accepted"
        payment = result.payment
        assert payment.amount_nano == 500000000
        assert payment.comment == FULL_CODE
        assert payment.tx_lt == "9007199254740993"
        assert payment.chain_time == "1970-01-01T00:00:00Z"
        assert payment.observed_at is None
        assert payment.receiving_account == fixture["account"]

    def test_comment_is_passed_through_verbatim(self):
        # Comment/code extraction and boundary matching belong to the engine;
        # the adapter must not uppercase, trim or parse codes itself.
        fixture = load_probe_fixture("synthetic-till-code")
        fixture["transaction"]["in_msg"]["message_content"]["decoded"]["comment"] = (
            "  memo: till-7f3k9q2m6r8x.  "
        )
        payment = payments.normalize_transaction(fixture["transaction"], fixture["account"]).payment
        assert payment.comment == "  memo: till-7f3k9q2m6r8x.  "

    def test_empty_comment_payload_is_accepted_without_comment(self):
        fixture = load_probe_fixture("synthetic-till-code")
        message = fixture["transaction"]["in_msg"]
        message["opcode"] = None
        message["message_content"] = {"decoded": {"@type": "empty_cell"}}
        result = payments.normalize_transaction(fixture["transaction"], fixture["account"])
        assert result.disposition == "accepted"
        assert result.payment.comment is None


class TestNormalizeRejectsProbeUnsupportedProfile:
    """The probe's documented failure matrix must classify as unsupported (blocks)."""

    def mutate(self, path, key, value):
        fixture = load_probe_fixture("synthetic-till-code")
        fixture["transaction"][path][key] = value
        return payments.normalize_transaction(fixture["transaction"], fixture["account"])

    @pytest.mark.parametrize("path,key,value", [
        ("in_msg", "bounced", True),
        ("description", "aborted", True),
        ("description", "bounce", {"type": "ok"}),
        ("description", "compute_ph", {"skipped": True, "reason": "no_state"}),
        ("description", "credit_ph", {"credit": "1"}),
        ("description", "action", None),
        ("in_msg", "opcode", "0x7362d09c"),
        ("in_msg", "destination", "0:" + "ff" * 32),
        ("in_msg", "value_extra_currencies", {"1": "1"}),
    ])
    def test_probe_documented_failure_matrix(self, path, key, value):
        result = self.mutate(path, key, value)
        assert result.disposition == "unsupported"
        assert result.payment is None
        assert result.reason

    def test_external_message_claiming_value_is_unsupported(self):
        # The probe sets source=None while keeping the value attached.
        result = self.mutate("in_msg", "source", None)
        assert result.disposition == "unsupported"
        assert "external" in result.reason

    @pytest.mark.parametrize("path,key,value", [
        ("description", "type", "tick_tock"),
        ("description", "destroyed", True),
        ("description", "compute_ph", {"skipped": False, "success": False}),
        ("description", "action", {"success": True, "valid": False, "no_funds": False}),
        ("description", "action", {"success": False, "valid": True, "no_funds": False}),
        ("description", "action", {"success": True, "valid": True, "no_funds": True}),
        ("in_msg", "value", None),
        ("in_msg", "value", "0x10"),
        ("in_msg", "value_extra_currencies", None),
    ])
    def test_more_unsupported_phases(self, path, key, value):
        result = self.mutate(path, key, value)
        assert result.disposition == "unsupported"
        assert result.reason

    def test_sender_bounce_flag_is_allowed_on_accepted_records(self):
        # probes/ton documents in_msg.bounce (the sender's bounce-on-error
        # flag) as true on the verified live receipt; only in_msg.bounced
        # (a return) is disqualifying.
        fixture = load_probe_fixture("live-generic-comment")
        fixture["transaction"]["in_msg"]["bounce"] = True
        result = payments.normalize_transaction(
            fixture["transaction"], fixture["account"], fixture["observed_at"]
        )
        assert result.disposition == "accepted"


class TestNormalizeSkips:
    """Adapter-level ``skip`` is only a non-credit *candidate* classification.

    M6B contract change (docs/34 §8, docs/35): it is no longer a verdict that lets
    a watcher advance. The engine's audited assessment blocks these records
    unless an approved non-credit profile verifies them, and the production
    non-credit allowlist is empty (``assert_blocked_in_production``).
    """

    @staticmethod
    def assert_blocked_in_production(tx):
        from app import history
        verdict = history.assess_row(tx, "0:" + "1" * 64, history.PRODUCTION_REGISTRY)
        assert verdict.verdict == "blocked"
        assert verdict.reason_code == "non_credit_profile_not_approved"
        assert verdict.profile is None and verdict.value_nano is None

    def base(self):
        return deepcopy(load_probe_fixture("synthetic-till-code")["transaction"])

    def test_external_message_without_value_is_skip(self):
        tx = self.base()
        tx["in_msg"]["source"] = None
        tx["in_msg"]["value"] = None
        result = payments.normalize_transaction(tx, "0:" + "1" * 64)
        assert result.disposition == "skip"
        assert result.payment is None
        assert "external" in result.reason
        self.assert_blocked_in_production(tx)

    def test_external_message_with_explicit_zero_value_is_skip(self):
        tx = self.base()
        tx["in_msg"]["source"] = None
        tx["in_msg"]["value"] = "0"
        assert payments.normalize_transaction(tx, "0:" + "1" * 64).disposition == "skip"
        self.assert_blocked_in_production(tx)

    def test_zero_value_internal_message_is_skip(self):
        tx = self.base()
        tx["in_msg"]["value"] = "0"
        tx["description"]["credit_ph"]["credit"] = "0"
        result = payments.normalize_transaction(tx, "0:" + "1" * 64)
        assert result.disposition == "skip"
        assert "zero-value" in result.reason
        self.assert_blocked_in_production(tx)

    def test_zero_value_internal_with_bounced_message_is_not_skipped(self):
        tx = self.base()
        tx["in_msg"]["value"] = "0"
        tx["in_msg"]["bounced"] = True
        assert payments.normalize_transaction(tx, "0:" + "1" * 64).disposition == "unsupported"


class TestNormalizeMalformedRecords:
    """Malformed data classifies (never raises) so the watcher can fail closed."""

    def base(self):
        return deepcopy(load_probe_fixture("synthetic-till-code")["transaction"])

    def test_not_a_dict(self):
        result = payments.normalize_transaction([1, 2], "0:" + "1" * 64)
        assert result.disposition == "unsupported"

    def test_account_mismatch(self):
        result = payments.normalize_transaction(self.base(), "0:" + "2" * 64)
        assert result.disposition == "unsupported"
        assert "account" in result.reason

    def test_structural_fields(self):
        for key, value in [
            ("hash", "not-base64!"), ("hash", "AAAA"), ("hash", None),
            ("lt", 12), ("lt", "-5"), ("lt", None), ("lt", "0x10"),
            ("now", None), ("now", True), ("now", "1790942781"), ("now", 1790942781.5),
            ("account", None), ("account", "0:" + "2" * 64),
            ("description", None), ("finality", "unfinalized"),
            ("emulated", True), ("in_msg", None), ("in_msg", "x"),
        ]:
            tx = self.base()
            tx[key] = value
            result = payments.normalize_transaction(tx, "0:" + "1" * 64)
            assert result.disposition == "unsupported", (key, value, result.reason)

    def test_overflowing_value_is_unsupported(self):
        tx = self.base()
        tx["in_msg"]["value"] = "9223372036854775808"
        tx["description"]["credit_ph"]["credit"] = "9223372036854775808"
        result = payments.normalize_transaction(tx, "0:" + "1" * 64)
        assert result.disposition == "unsupported"
        assert "bound" in result.reason or "value" in result.reason

    def test_payload_shapes(self):
        for content, opcode in [
            (None, "0x00000000"),
            ({}, "0x00000000"),
            ({"decoded": {"@type": "encrypted_text"}}, "0x00000000"),
            ({"decoded": {"@type": "text_comment", "comment": 12}}, "0x00000000"),
            ({"decoded": {"@type": "text_comment", "comment": "hi"}}, None),
            ({"decoded": {"@type": "text_comment", "comment": "hi"}}, "0x7362d09c"),
            ({"decoded": {"@type": "empty_cell"}}, "0x00000000"),
        ]:
            tx = self.base()
            if content is None:
                tx["in_msg"].pop("message_content", None)
            else:
                tx["in_msg"]["message_content"] = content
            tx["in_msg"]["opcode"] = opcode
            result = payments.normalize_transaction(tx, "0:" + "1" * 64)
            assert result.disposition == "unsupported", (content, opcode, result.reason)

    def test_missing_destination_is_unsupported(self):
        tx = self.base()
        tx["in_msg"].pop("destination")
        result = payments.normalize_transaction(tx, "0:" + "1" * 64)
        assert result.disposition == "unsupported"

    def test_invalid_source_address_is_unsupported(self):
        tx = self.base()
        tx["in_msg"]["source"] = "0:zz"
        assert payments.normalize_transaction(tx, "0:" + "1" * 64).disposition == "unsupported"


class TestNormalizeArgumentValidation:
    def test_bad_account_argument_raises(self):
        fixture = load_probe_fixture("synthetic-till-code")
        with pytest.raises(DomainError):
            payments.normalize_transaction(fixture["transaction"], None)
        with pytest.raises(DomainError):
            payments.normalize_transaction(fixture["transaction"], "garbage")

    def test_bad_observed_at_argument_raises(self):
        fixture = load_probe_fixture("synthetic-till-code")
        with pytest.raises(DomainError):
            payments.normalize_transaction(fixture["transaction"], fixture["account"], 12345)

    def test_synthetic_receiver_constant_matches_manager_provision(self):
        assert payments.SYNTHETIC_RECEIVER == "0:" + "1" * 64
