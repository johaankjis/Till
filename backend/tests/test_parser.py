"""Charge parser tests: exact nano, offline grammar, strict tool validation, Claude transport (fake)."""
from __future__ import annotations

import asyncio
import json
import unittest

from app.charge_parser import (ANTHROPIC_VERSION, TOOL_INPUT_SCHEMA, ClaudeChargeParser,
                               OfflineChargeParser, decimal_to_nano, extract)
from app.contracts import DomainError
from app.voice_contracts import VoiceError

CUSTOMERS = [{"customer_id": 1001, "username": "alex"}, {"customer_id": 1002, "username": "bob_2"}]
ALEX = {"amount_nano": 12_000_000_000, "customer_id": 1001, "customer_username": "alex"}
KEY = "sk-test-not-a-real-key"


def tool(amount="12", user="alex", intent="charge", asset="GRAM"):
    return {"amount_decimal": amount, "asset": asset, "customer_username": user, "intent": intent}


class DecimalToNanoTests(unittest.TestCase):
    def test_exact_values(self):
        self.assertEqual(decimal_to_nano("0.125"), 125_000_000)
        self.assertEqual(decimal_to_nano("0.5"), 500_000_000)
        self.assertEqual(decimal_to_nano("0.000000001"), 1)
        self.assertEqual(decimal_to_nano("20"), 20_000_000_000)
        self.assertEqual(decimal_to_nano("19.999999999"), 19_999_999_999)
        self.assertEqual(decimal_to_nano("007.10"), 7_100_000_000)
        self.assertEqual(decimal_to_nano("9223372036.854775807", max_nano=2**63 - 1), 2**63 - 1)

    def test_rejections(self):
        bad = ["", " 1", "1 ", "+1", "-1", "1e3", "1E3", "1,000", "1_000", ".5", "5.", "0.1234567891",
               "NaN", "inf", "Infinity", "0", "0.000000000", "20.000000001", "21", "1" * 33, "١٢",
               "0x10", "1/2", None, 1, 1.5, b"1", True]
        for value in bad:
            with self.assertRaises(VoiceError, msg=repr(value)):
                decimal_to_nano(value)

    def test_int64_and_max_bounds(self):
        with self.assertRaises(VoiceError):
            decimal_to_nano("9223372036.854775808", max_nano=2**63 - 1)
        for limit in (0, -1, 2**63, 1.0, True, None):
            with self.assertRaises(VoiceError):
                decimal_to_nano("1", max_nano=limit)
        self.assertEqual(decimal_to_nano("1", max_nano=10**9), 10**9)
        with self.assertRaises(VoiceError):
            decimal_to_nano("1.000000001", max_nano=10**9)

    def test_voice_error_is_domain_error(self):
        self.assertTrue(issubclass(VoiceError, DomainError))


class ExtractTests(unittest.TestCase):
    def test_valid_and_handle_normalisation(self):
        self.assertEqual(extract(tool(), CUSTOMERS), ALEX)
        self.assertEqual(extract(tool(user="@Alex"), CUSTOMERS), ALEX)
        self.assertEqual(extract(tool(amount="0.5", user="bob_2"), CUSTOMERS),
                         {"amount_nano": 500_000_000, "customer_id": 1002, "customer_username": "bob_2"})

    def test_fail_closed(self):
        cases = [
            tool(user="alexx"), tool(user="al"), tool(user="Alex Smith"), tool(user="@@alex"),
            tool(user=None), tool(amount=None), tool(amount="12.5 GRAM"), tool(amount=12),
            tool(intent="cancel"), tool(intent="total_today"), tool(intent="unknown"), tool(intent="refund"),
            tool(asset="TON"), tool(asset="USD"), tool(amount="21"), tool(amount="0"),
            {**tool(), "extra": 1}, {k: v for k, v in tool().items() if k != "asset"},
            None, [], "charge", tool(user=7),
        ]
        for case in cases:
            with self.assertRaises(VoiceError, msg=repr(case)):
                extract(case, CUSTOMERS)

    def test_customer_list_validation_is_seller_scoped(self):
        bad_lists = [
            None, {}, [{"customer_id": 1, "username": "Alex"}],
            [{"customer_id": True, "username": "alex"}], [{"customer_id": "1", "username": "alex"}],
            [{"customer_id": 1, "username": "alex", "chat_id": 5}], [{"customer_id": 1}],
            [{"customer_id": 1, "username": "alex"}, {"customer_id": 2, "username": "alex"}],
            [{"customer_id": 1, "username": "alex"}, {"customer_id": 1, "username": "bob"}],
            [{"customer_id": 0, "username": "alex"}], [{"customer_id": 1, "username": None}],
        ]
        for customers in bad_lists:
            with self.assertRaises(VoiceError, msg=repr(customers)):
                extract(tool(), customers)
        with self.assertRaises(VoiceError):
            extract(tool(), [])  # alex belongs to another seller -> not resolvable here


class OfflineParserTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.parser = OfflineChargeParser()

    async def parse(self, text, customers=CUSTOMERS):
        return await self.parser.parse(text, customers)

    async def test_acceptance_utterance(self):
        self.assertTrue(OfflineChargeParser.simulation)
        self.assertEqual(await self.parse("Twelve gram to at Alex"), ALEX)
        self.assertEqual(await self.parse("twelve GRAMS to @alex."), ALEX)
        self.assertEqual(await self.parse("12 gram to Alex"), ALEX)

    async def test_decimal_amounts(self):
        r = await self.parse("0.5 gram to at alex")
        self.assertEqual(r["amount_nano"], 500_000_000)
        r = await self.parse("zero point five gram to @bob_2")
        self.assertEqual(r, {"amount_nano": 500_000_000, "customer_id": 1002, "customer_username": "bob_2"})
        r = await self.parse("Charge one point two five grams to at alex please")
        self.assertEqual(r["amount_nano"], 1_250_000_000)
        self.assertEqual(self.parser.tool_input("To @alex, 12. Gram")["amount_decimal"], "12")

    async def test_amount_only_correction_extracts_but_cannot_charge(self):
        self.assertEqual(self.parser.tool_input("Twelve, no, fifteen gram"),
                         {"amount_decimal": "15", "asset": "GRAM", "customer_username": None,
                          "intent": "charge"})
        with self.assertRaisesRegex(VoiceError, "customer"):
            await self.parse("Twelve, no, fifteen gram")

    async def test_last_explicit_correction(self):
        r = await self.parse("Twelve gram to at Alex, no, fifteen")
        self.assertEqual(r["amount_nano"], 15_000_000_000)
        self.assertEqual(r["customer_username"], "alex")
        r = await self.parse("Five gram to at alex, sorry, at bob_2")
        self.assertEqual((r["amount_nano"], r["customer_username"]), (5_000_000_000, "bob_2"))
        r = await self.parse("Ten gram to alex, actually make that 2.5")
        self.assertEqual(r["amount_nano"], 2_500_000_000)
        r = await self.parse("three gram I mean four gram to @alex")
        self.assertEqual(r["amount_nano"], 4_000_000_000)

    async def test_ambiguity_rejected(self):
        for text in ["twelve fifteen gram to alex", "twelve gram to alex to bob_2",
                     "twenty one gram to alex", "5 gram to @alex @bob_2"]:
            with self.assertRaisesRegex(VoiceError, "ambiguous", msg=text):
                await self.parse(text)

    async def test_no_fuzzy_or_foreign_customers(self):
        for text in ["twelve gram to at alexx", "twelve gram to at Al", "twelve gram to at bob",
                     "twelve gram to at carol"]:
            with self.assertRaisesRegex(VoiceError, "customer", msg=text):
                await self.parse(text)
        with self.assertRaises(VoiceError):
            await self.parse("Twelve gram to at Alex", [{"customer_id": 9, "username": "zed"}])

    async def test_currency_and_format_rejections(self):
        for text in ["twelve dollars to alex", "12 TON to alex", "$12 to alex", "12 gram or 12 usdt to alex",
                     "twelve euros gram to alex", "five nanograms to alex"]:
            with self.assertRaisesRegex(VoiceError, "GRAM", msg=text):
                await self.parse(text)
        for text in ["twelve to alex", "", "   ", "minus five gram to alex", "-5 gram to alex",
                     "1,000 gram to alex", "1e1 gram to alex", "0.1234567891 gram to alex",
                     "zero gram to alex", "thirty gram to alex", "21 gram to alex", "cancel the last order",
                     "total gram today", "half a gram to alex", "five point gram to alex",
                     "twelve gram to alex and give a discount", "x" * 501]:
            with self.assertRaises(VoiceError, msg=text):
                await self.parse(text)
        with self.assertRaises(VoiceError):
            await self.parse(None)

    async def test_deterministic(self):
        results = {json.dumps(await self.parse("Twelve gram to at Alex"), sort_keys=True) for _ in range(5)}
        self.assertEqual(len(results), 1)


class FakeTransport:
    def __init__(self, *, status=200, message=None, raw=None, exc=None, delay=0.0):
        self.status, self.message, self.raw, self.exc, self.delay = status, message, raw, exc, delay
        self.calls = []

    async def __call__(self, url, headers, body, timeout):
        self.calls.append((url, headers, json.loads(body), timeout))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc:
            raise self.exc
        raw = self.raw if self.raw is not None else json.dumps(self.message).encode()
        return self.status, raw


def api_message(*inputs, stop="tool_use", name="create_charge", extra_blocks=()):
    content = list(extra_blocks) + [{"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": inp}
                                    for i, inp in enumerate(inputs)]
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "test-model",
            "content": content, "stop_reason": stop}


class ClaudeParserTests(unittest.IsolatedAsyncioTestCase):
    def make(self, transport, **kw):
        return ClaudeChargeParser(KEY, "explicit-api-model-id", transport=transport, **kw)

    async def test_request_shape_and_valid_result(self):
        fake = FakeTransport(message=api_message(tool(), extra_blocks=[{"type": "thinking", "thinking": ""},
                                                                       {"type": "text", "text": "ok"}]))
        parser = self.make(fake)
        self.assertFalse(parser.simulation)
        self.assertEqual(await parser.parse("Twelve gram to at Alex", CUSTOMERS), ALEX)
        url, headers, body, timeout = fake.calls[0]
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(headers, {"x-api-key": KEY, "anthropic-version": ANTHROPIC_VERSION,
                                   "content-type": "application/json"})
        self.assertEqual(body["model"], "explicit-api-model-id")
        self.assertEqual(body["tool_choice"], {"type": "auto", "disable_parallel_tool_use": True})
        (t,) = body["tools"]
        self.assertEqual((t["name"], t["strict"], t["input_schema"]), ("create_charge", True, TOOL_INPUT_SCHEMA))
        self.assertEqual(TOOL_INPUT_SCHEMA["additionalProperties"], False)
        data = json.loads(body["messages"][0]["content"])
        self.assertEqual(data, {"transcript": "Twelve gram to at Alex", "known_customers": ["alex", "bob_2"]})
        self.assertNotIn("1001", body["messages"][0]["content"])  # telegram IDs never sent
        self.assertNotIn(KEY, repr(parser))
        self.assertEqual(len(fake.calls), 1)

    def test_constructor_requires_explicit_key_and_model(self):
        for key, model in [("", "m"), (None, "m"), (KEY, ""), (KEY, None), (KEY, "bad model"),
                           ("a\nb", "m")]:
            with self.assertRaises(VoiceError):
                ClaudeChargeParser(key, model, transport=FakeTransport())
        with self.assertRaises(TypeError):
            ClaudeChargeParser(KEY)  # no default model
        with self.assertRaises(VoiceError):
            ClaudeChargeParser(KEY, "m", url="http://api.anthropic.com/v1/messages")

    async def test_tool_output_rejections(self):
        bad = [
            api_message(),                                   # no tool call
            api_message(tool(), tool()),                     # two calls
            api_message(tool(), name="other_tool"),
            api_message(tool(), stop="end_turn"),
            api_message(tool(), stop="refusal"),
            api_message(tool(), stop="max_tokens"),
            api_message(tool(user="carol")),                 # not this seller's customer
            api_message(tool(user="alexx")),
            api_message(tool(amount="12.0000000001")),
            api_message(tool(amount="25")),
            api_message(tool(asset="USD")),
            api_message(tool(intent="unknown", amount=None)),
            api_message({**tool(), "note": "x"}),
            {"type": "error", "error": {"type": "overloaded_error", "message": "secret detail"}},
        ]
        for message in bad:
            with self.assertRaises(VoiceError, msg=json.dumps(message)[:120]):
                await self.make(FakeTransport(message=message)).parse("Twelve gram to at Alex", CUSTOMERS)

    async def test_transport_failures_are_safe(self):
        cases = [FakeTransport(status=401, message={"error": {"message": KEY}}),
                 FakeTransport(status=529, message={}), FakeTransport(raw=b"not json"),
                 FakeTransport(raw=b"x" * 300_000), FakeTransport(exc=ConnectionError(KEY)),
                 FakeTransport(exc=RuntimeError("provider detail"))]
        for fake in cases:
            with self.assertRaises(VoiceError) as ctx:
                await self.make(fake).parse("Twelve gram to at Alex", CUSTOMERS)
            self.assertNotIn(KEY, str(ctx.exception))
            self.assertNotIn("provider detail", str(ctx.exception))
            self.assertIsNone(ctx.exception.__cause__)
            self.assertEqual(len(fake.calls), 1)  # no hidden retries

    async def test_timeout(self):
        fake = FakeTransport(message=api_message(tool()), delay=1.0)
        with self.assertRaisesRegex(VoiceError, "timed out"):
            await self.make(fake, timeout=0.05).parse("Twelve gram to at Alex", CUSTOMERS)

    async def test_input_validated_before_any_request(self):
        fake = FakeTransport(message=api_message(tool()))
        for transcript, customers in [("", CUSTOMERS), ("x" * 501, CUSTOMERS), (None, CUSTOMERS),
                                      ("Twelve gram to at Alex", [{"customer_id": 1, "username": "A"}])]:
            with self.assertRaises(VoiceError):
                await self.make(fake).parse(transcript, customers)
        self.assertEqual(fake.calls, [])


class DefaultHttpxTransportTests(unittest.IsolatedAsyncioTestCase):
    """Exercise the built-in httpx transport against httpx.MockTransport (no network)."""

    async def run_with(self, handler, **kw):
        import httpx
        from unittest import mock
        seen = {}
        real = httpx.AsyncClient

        def factory(**kwargs):
            seen.update(kwargs)
            return real(transport=httpx.MockTransport(handler), **kwargs)
        with mock.patch.object(httpx, "AsyncClient", factory):
            result = await ClaudeChargeParser(KEY, "explicit-api-model-id", **kw).parse(
                "Twelve gram to at Alex", CUSTOMERS)
        return result, seen

    async def test_round_trip_and_client_options(self):
        import httpx
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json=api_message(tool()))
        result, seen = await self.run_with(handler)
        self.assertEqual(result, ALEX)
        self.assertEqual((seen["trust_env"], seen["follow_redirects"]), (False, False))
        (req,) = requests
        self.assertEqual((req.method, str(req.url)), ("POST", "https://api.anthropic.com/v1/messages"))
        self.assertEqual(req.headers["x-api-key"], KEY)
        self.assertEqual(req.headers["anthropic-version"], ANTHROPIC_VERSION)

    async def test_oversize_response_and_redirect_rejected(self):
        import httpx
        with self.assertRaisesRegex(VoiceError, "too large"):
            await self.run_with(lambda r: httpx.Response(200, content=b"x" * 5000), max_response_bytes=1024)
        with self.assertRaises(VoiceError):
            await self.run_with(lambda r: httpx.Response(307, headers={"location": "https://evil.example"}))


if __name__ == "__main__":
    unittest.main()
