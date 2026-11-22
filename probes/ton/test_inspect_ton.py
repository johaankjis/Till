from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import inspect_ton as probe


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.live = self.load("live-generic-comment")
        self.mock = self.load("synthetic-till-code")

    def load(self, name):
        return json.loads((Path(__file__).parent / "fixtures" / f"{name}.json").read_text())

    def normalize(self, fixture):
        return probe.normalize(fixture["transaction"], fixture["account"], fixture["observed_at"])

    def test_recorded_generic_comment(self):
        result = self.normalize(self.live)
        self.assertEqual(result["comment"], "Yes")
        self.assertEqual(result["amount_nano"], "1050000000")
        self.assertEqual(result["chain_time"], "2026-10-02T12:06:21Z")
        self.assertIsNone(result["single_till_code"])
        self.assertEqual(result["acceptance"], "supported_incoming")

    def test_synthetic_order_token(self):
        msg = self.mock["transaction"]["in_msg"]["message_content"]["decoded"]
        msg["comment"] = "  memo: till-7f3k9q2m6r8x.  "
        result = self.normalize(self.mock)
        self.assertEqual(result["single_till_code"], "TILL-7F3K9Q2M6R8X")
        self.assertEqual(result["tx_lt"], "9007199254740993")
        for bad in ("…2M6R8X", "XTILL-7F3K9Q2M6R8X", "TILL-7F3K9Q2M6R8X TILL-7F3K9Q2M6R8X"):
            msg["comment"] = bad
            self.assertIsNone(self.normalize(self.mock)["single_till_code"])

    def test_incomplete_and_failed_acceptance(self):
        for path, key, value in (
            ("in_msg", "bounced", True), ("description", "aborted", True),
            ("description", "bounce", {"type": "ok"}),
            ("description", "compute_ph", {"skipped": True, "reason": "no_state"}),
            ("description", "credit_ph", {"credit": "1"}), ("description", "action", None),
            ("in_msg", "opcode", "0x7362d09c"), ("in_msg", "source", None),
            ("in_msg", "destination", "0:" + "ff" * 32),
            ("in_msg", "value_extra_currencies", {"1": "1"}),
        ):
            sample = deepcopy(self.mock)
            sample["transaction"][path][key] = value
            with self.subTest(path=path, key=key):
                self.assertEqual(self.normalize(sample)["acceptance"], "outside_supported_case")

    def test_links(self):
        for url in probe.payment_links(probe.PUBLIC_ACCOUNT, "0.500000001", "TILL-7F3K9Q2M6R8X").values():
            self.assertEqual(parse_qs(urlsplit(url).query),
                             {"amount": ["500000001"], "text": ["TILL-7F3K9Q2M6R8X"]})
        for invalid in ("1e-3", "0", "20.000000001", "0.5000000001"):
            with self.assertRaises(ValueError):
                probe.payment_links(probe.PUBLIC_ACCOUNT, invalid, "TILL-7F3K9Q2M6R8X")
        for address in (self.mock["account"], probe.PUBLIC_ACCOUNT[:-1] + "A",
                        "EQDKbjIcfM6ezt8KjKJJLshZJJSqX7XOA4ff-W72r5gqPrHF"):
            with self.assertRaises(ValueError):
                probe.payment_links(address, "0.5", "TILL-7F3K9Q2M6R8X")

    @patch("inspect_ton.http.client.HTTPSConnection")
    def test_endpoint_and_redirect_rejection(self, https):
        for endpoint in ("https://toncenter.com/api/v3/transactions",
                         "https://custom.invalid/api/v3/transactions"):
            with self.assertRaisesRegex(ValueError, "allowlist"):
                probe.read_page(probe.PUBLIC_ACCOUNT, 1, endpoint=endpoint)
        https.assert_not_called()
        conn = https.return_value
        response = conn.getresponse.return_value
        for location in ("https://toncenter.com/api/v3/transactions",
                         "https://custom.invalid/", probe.ENDPOINT):
            conn.request.reset_mock()
            response.status = 302
            response.getheader.return_value = location
            with self.assertRaisesRegex(ValueError, "redirect rejected"):
                probe.read_page(probe.PUBLIC_ACCOUNT, 1)
            conn.request.assert_called_once()
        https.assert_called_with("testnet.toncenter.com", timeout=10)
        response.read.assert_not_called()

    @patch("inspect_ton.read_page")
    def test_gap_and_cross_page_continuity(self, read):
        older = self.mock["transaction"]
        newer = dict(older, hash="A" * 43 + "=", lt="9007199254740994",
                     prev_trans_lt=older["lt"], prev_trans_hash=older["hash"])
        read.side_effect = [[newer], [older]]
        result = probe.inspect_window(self.mock["account"], 1, 2)
        self.assertEqual(len(result["observations"]), 2)
        read.assert_called_with(self.mock["account"], 1, older["lt"])
        for second_page in ([], [dict(older, hash="A" * 43 + "=")]):
            read.side_effect = [[newer], second_page]
            with self.assertRaises(ValueError):
                probe.inspect_window(self.mock["account"], 1, 2)


if __name__ == "__main__":
    unittest.main()
