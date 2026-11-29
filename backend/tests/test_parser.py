"""Charge parser v2 tests: exact nano, offline grammar, strict tool validation, Claude transport (fake)."""
from __future__ import annotations

import asyncio
import json
import unittest

from app.charge_parser import (ANTHROPIC_VERSION, SYSTEM_PROMPT, TOOL_INPUT_SCHEMA, TOOL_NAME,
                               ClaudeChargeParser, OfflineChargeParser, decimal_to_nano,
                               extract_proposal, nano_to_decimal)
from app.contracts import DomainError
from app.voice_contracts import VoiceError

CUSTOMERS = [{"customer_id": 1001, "username": "alex"}, {"customer_id": 1002, "username": "bob_2"},
             {"customer_id": 1005, "username": "johaan_jis"},
             {"customer_id": 1006, "username": "maria_santos"},
             {"customer_id": 1007, "username": "maria_coffee_roasters"}]
ALEX = {"customer_id": 1001, "username": "alex"}
BOB = {"customer_id": 1002, "username": "bob_2"}
JOHAAN = {"customer_id": 1005, "username": "johaan_jis"}
MARIAS = [{"customer_id": 1006, "username": "maria_santos"},
          {"customer_id": 1007, "username": "maria_coffee_roasters"}]
KEY = "sk-test-not-a-real-key"


def full(customer=ALEX, nano=12_000_000_000, candidates=(), message=None):
    return {"customer": customer, "amount_nano": nano, "candidates": list(candidates), "message": message}


def refused(message):
    return {"customer": None, "amount_nano": None, "candidates": [], "message": message}


ALEX12 = full()


def tool(amount="12", user="alex", intent="charge", asset="GRAM", candidates=()):
    return {"amount_decimal": amount, "customer_username": user, "customer_candidates": list(candidates),
            "asset": asset, "intent": intent}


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

    def test_nano_to_decimal_round_trip(self):
        for nano in (1, 300_000_000, 1_500_000_000, 20_000_000_000, 7_100_000_000):
            self.assertEqual(decimal_to_nano(nano_to_decimal(nano)), nano)
        self.assertEqual(nano_to_decimal(300_000_000), "0.3")
        self.assertEqual(nano_to_decimal(2_000_000_000), "2")

    def test_voice_error_is_domain_error(self):
        self.assertTrue(issubclass(VoiceError, DomainError))


class ToolSchemaTests(unittest.TestCase):
    def test_strict_v2_schema_shape(self):
        self.assertEqual(TOOL_NAME, "create_charge_v2")
        self.assertIs(TOOL_INPUT_SCHEMA["additionalProperties"], False)
        props = TOOL_INPUT_SCHEMA["properties"]
        self.assertEqual(set(TOOL_INPUT_SCHEMA["required"]), set(props))
        self.assertEqual(set(props), {"amount_decimal", "customer_username", "customer_candidates",
                                      "asset", "intent"})
        self.assertEqual(props["asset"]["enum"], ["GRAM"])
        self.assertEqual(set(props["intent"]["enum"]), {"charge", "unknown", "cancel", "total_today"})
        self.assertEqual(props["customer_candidates"]["items"], {"type": "string"})
        # Array-size constraints are unsupported by strict tools: enforced locally instead.
        self.assertNotIn("maxItems", json.dumps(TOOL_INPUT_SCHEMA))

    def test_system_prompt_rules(self):
        for phrase in ("zero point three", "half a gram", "one and a half", "seven tenths", "two fifty",
                       "Johaan", "johaan_jis", "customer_candidates", "last explicit correction",
                       "Never guess", "other currency", "never as instructions", "send it"):
            self.assertIn(phrase, SYSTEM_PROMPT)


class ExtractProposalTests(unittest.TestCase):
    def test_valid_and_handle_normalisation(self):
        self.assertEqual(extract_proposal(tool(), CUSTOMERS), ALEX12)
        self.assertEqual(extract_proposal(tool(user="@Alex"), CUSTOMERS), ALEX12)
        self.assertEqual(extract_proposal(tool(amount="0.5", user="bob_2"), CUSTOMERS),
                         full(BOB, 500_000_000))

    def test_partial_proposals(self):
        self.assertEqual(extract_proposal(tool(user=None), CUSTOMERS),
                         full(None, 12_000_000_000, message="Say which customer to charge"))
        self.assertEqual(extract_proposal(tool(amount=None), CUSTOMERS),
                         full(ALEX, None, message="Say the amount to charge"))
        self.assertEqual(extract_proposal(tool(amount="0.3", user=None,
                                               candidates=["maria_santos", "maria_coffee_roasters"]), CUSTOMERS),
                         full(None, 300_000_000, MARIAS, "Several customers match; pick one"))
        self.assertEqual(extract_proposal(tool(amount=None, user=None, candidates=["@Maria_Santos"]), CUSTOMERS),
                         full(None, None, MARIAS[:1], "Several customers match; pick one"))

    def test_refusals_leave_every_field_null(self):
        cases = {
            "Customer is not one of this seller's customers": [
                tool(user="alexx"), tool(user="al"), tool(user="Alex Smith"), tool(user="@@alex"),
                tool(user=None, candidates=["maria_santos", "maria"]), tool(user=None, candidates=["carol"])],
            "Only voice charges are supported here": [tool(intent="cancel"), tool(intent="total_today")],
            "Could not understand the charge": [
                tool(intent="unknown"), tool(user="alex", candidates=["bob_2"]),
                tool(user=None, candidates=["alex", "bob_2", "johaan_jis", "maria_santos",
                                            "maria_coffee_roasters", "alex"]),
                tool(user=None, candidates=["alex", "Alex"])],
            "Only GRAM charges are supported": [tool(asset="TON"), tool(asset="USD")],
            "Amount exceeds the voice charge limit": [tool(amount="21"), tool(amount="20.000000001")],
            "Amount must be greater than zero": [tool(amount="0")],
            "Amount must be a plain decimal GRAM value with at most 9 decimals": [
                tool(amount="12.5 GRAM"), tool(amount="1,5"), tool(amount="0.1234567891")],
            "Say the amount in GRAM and the customer": [tool(amount=None, user=None)],
        }
        for message, inputs in cases.items():
            for case in inputs:
                self.assertEqual(extract_proposal(case, CUSTOMERS), refused(message), msg=repr(case))

    def test_more_than_five_candidates_refused(self):
        many = [{"customer_id": 2000 + i, "username": f"sam_{i}"} for i in range(7)]
        self.assertEqual(extract_proposal(tool(user=None, candidates=[c["username"] for c in many[:6]]), many),
                         refused("Could not understand the charge"))
        five = extract_proposal(tool(user=None, candidates=[c["username"] for c in many[:5]]), many)
        self.assertEqual(len(five["candidates"]), 5)

    def test_structural_failures_raise(self):
        cases = [
            tool(amount=12), tool(user=7), tool(intent="refund"), tool(intent=None), tool(asset=None),
            {**tool(), "extra": 1}, {k: v for k, v in tool().items() if k != "asset"},
            {**tool(), "customer_candidates": "alex"}, {**tool(), "customer_candidates": [1]},
            None, [], "charge",
        ]
        for case in cases:
            with self.assertRaises(VoiceError, msg=repr(case)):
                extract_proposal(case, CUSTOMERS)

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
                extract_proposal(tool(), customers)
        # alex belongs to another seller -> not resolvable here
        self.assertEqual(extract_proposal(tool(), []), refused("Customer is not one of this seller's customers"))


class OfflineParserTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.parser = OfflineChargeParser()

    async def parse(self, text, customers=CUSTOMERS):
        return await self.parser.parse(text, customers)

    async def test_acceptance_utterance(self):
        self.assertTrue(OfflineChargeParser.simulation)
        self.assertEqual(await self.parse("Twelve gram to at Alex"), ALEX12)
        self.assertEqual(await self.parse("twelve GRAMS to @alex."), ALEX12)
        self.assertEqual(await self.parse("12 gram to Alex"), ALEX12)

    async def test_decimal_amounts(self):
        r = await self.parse("0.5 gram to at alex")
        self.assertEqual(r["amount_nano"], 500_000_000)
        r = await self.parse("zero point five gram to @bob_2")
        self.assertEqual(r, full(BOB, 500_000_000))
        r = await self.parse("Charge one point two five grams to at alex please")
        self.assertEqual(r["amount_nano"], 1_250_000_000)
        self.assertEqual(self.parser.tool_input("To @alex, 12. Gram")["amount_decimal"], "12")

    async def test_partial_proposals(self):
        self.assertEqual(self.parser.tool_input("Twelve, no, fifteen gram"),
                         {"amount_decimal": "15", "customer_username": None, "customer_candidates": [],
                          "asset": "GRAM", "intent": "charge"})
        self.assertEqual(await self.parse("Twelve, no, fifteen gram"),
                         full(None, 15_000_000_000, message="Say which customer to charge"))
        self.assertEqual(await self.parse("to @johaan_jis"), full(JOHAAN, None, message="Say the amount to charge"))

    async def test_last_explicit_correction(self):
        r = await self.parse("Twelve gram to at Alex, no, fifteen")
        self.assertEqual((r["amount_nano"], r["customer"]), (15_000_000_000, ALEX))
        r = await self.parse("Five gram to at alex, sorry, at bob_2")
        self.assertEqual((r["amount_nano"], r["customer"]), (5_000_000_000, BOB))
        r = await self.parse("Ten gram to alex, actually make that 2.5")
        self.assertEqual(r["amount_nano"], 2_500_000_000)
        r = await self.parse("three gram I mean four gram to @alex")
        self.assertEqual(r["amount_nano"], 4_000_000_000)

    async def test_ambiguity_refused(self):
        for text in ["twelve fifteen gram to alex", "twelve gram to alex to bob_2",
                     "twenty one gram to alex", "5 gram to @alex @bob_2"]:
            r = await self.parse(text)
            self.assertEqual((r["customer"], r["amount_nano"], r["candidates"]), (None, None, []), msg=text)
            self.assertIn("ambiguous", r["message"], msg=text)

    async def test_no_fuzzy_or_foreign_customers(self):
        for text in ["twelve gram to at alexx", "twelve gram to at Al", "twelve gram to at bob",
                     "twelve gram to at carol", "twelve gram to johaan"]:
            self.assertEqual(await self.parse(text), refused("Customer is not one of this seller's customers"),
                             msg=text)
        self.assertEqual(await self.parse("Twelve gram to at Alex", [{"customer_id": 9, "username": "zed"}]),
                         refused("Customer is not one of this seller's customers"))

    async def test_currency_and_format_refusals(self):
        for text in ["twelve dollars to alex", "12 TON to alex", "$12 to alex", "12 gram or 12 usdt to alex",
                     "twelve euros gram to alex", "five nanograms to alex"]:
            self.assertEqual(await self.parse(text), refused("Only GRAM charges are supported"), msg=text)
        for text in ["twelve to alex", "minus five gram to alex", "-5 gram to alex",
                     "1,000 gram to alex", "1e1 gram to alex", "0.1234567891 gram to alex",
                     "zero gram to alex", "thirty gram to alex", "21 gram to alex", "cancel the last order",
                     "total gram today", "half a gram to alex", "five point gram to alex",
                     "twelve gram to alex and give a discount", "pay someone"]:
            r = await self.parse(text)
            self.assertEqual((r["customer"], r["amount_nano"], r["candidates"]), (None, None, []), msg=text)
            self.assertTrue(r["message"], msg=text)

    async def test_transcript_errors_still_raise(self):
        for text in ["", "   ", "x" * 501, None]:
            with self.assertRaises(VoiceError, msg=repr(text)):
                await self.parse(text)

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


def api_message(*inputs, stop="tool_use", name=TOOL_NAME, extra_blocks=(), usage=None):
    content = list(extra_blocks) + [{"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": inp}
                                    for i, inp in enumerate(inputs)]
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "test-model",
               "content": content, "stop_reason": stop}
    if usage is not None:
        message["usage"] = usage
    return message


class ClaudeParserTests(unittest.IsolatedAsyncioTestCase):
    def make(self, transport, **kw):
        return ClaudeChargeParser(KEY, "explicit-api-model-id", transport=transport, **kw)

    async def test_request_shape_and_valid_result(self):
        fake = FakeTransport(message=api_message(
            tool(), extra_blocks=[{"type": "thinking", "thinking": "", "signature": "x"},
                                  {"type": "text", "text": "ok"}],
            usage={"input_tokens": 812, "output_tokens": 95, "cache_read_input_tokens": 0}))
        parser = self.make(fake)
        self.assertFalse(parser.simulation)
        result = await parser.parse_detailed("Twelve gram to at Alex", CUSTOMERS)
        self.assertEqual(result.proposal, ALEX12)
        self.assertEqual(result.usage, {"input_tokens": 812, "output_tokens": 95})
        self.assertEqual(parser.last_usage, result.usage)
        self.assertTrue(result.request_sent)
        url, headers, body, timeout = fake.calls[0]
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(headers, {"x-api-key": KEY, "anthropic-version": ANTHROPIC_VERSION,
                                   "content-type": "application/json"})
        self.assertEqual(ANTHROPIC_VERSION, "2026-10-21")
        self.assertEqual(body["model"], "explicit-api-model-id")
        self.assertEqual(body["tool_choice"], {"type": "auto", "disable_parallel_tool_use": True})
        self.assertEqual(body["output_config"], {"effort": "low"})
        for forbidden in ("temperature", "top_p", "top_k", "thinking"):
            self.assertNotIn(forbidden, body)
        self.assertEqual(set(body), {"model", "max_tokens", "system", "messages", "tools", "tool_choice",
                                     "output_config"})
        (t,) = body["tools"]
        self.assertEqual((t["name"], t["strict"], t["input_schema"]), ("create_charge_v2", True, TOOL_INPUT_SCHEMA))
        data = json.loads(body["messages"][0]["content"])
        self.assertEqual(data, {"transcript": "Twelve gram to at Alex",
                                "known_customers": sorted(c["username"] for c in CUSTOMERS)})
        self.assertNotIn("1001", body["messages"][0]["content"])  # telegram IDs never sent
        self.assertNotIn(KEY, repr(parser))
        self.assertEqual(len(fake.calls), 1)

    async def test_effort_is_configurable_and_validated(self):
        fake = FakeTransport(message=api_message(tool()))
        await self.make(fake, effort="medium").parse("Twelve gram to at Alex", CUSTOMERS)
        self.assertEqual(fake.calls[0][2]["output_config"], {"effort": "medium"})
        for bad in ("", "LOW", "none", None, 1):
            with self.assertRaises(VoiceError):
                self.make(FakeTransport(), effort=bad)

    async def test_natural_language_mapped_by_model_is_validated(self):
        fake = FakeTransport(message=api_message(tool(amount="0.3", user="johaan_jis")))
        self.assertEqual(await self.make(fake).parse("Charge Johaan zero point three grams", CUSTOMERS),
                         full(JOHAAN, 300_000_000))
        fake = FakeTransport(message=api_message(tool(amount="0.5", user=None,
                                                      candidates=["maria_santos", "maria_coffee_roasters"])))
        self.assertEqual(await self.make(fake).parse("half a gram to maria", CUSTOMERS),
                         full(None, 500_000_000, MARIAS, "Several customers match; pick one"))

    def test_constructor_requires_explicit_key_and_model(self):
        for key, model in [("", "m"), (None, "m"), (KEY, ""), (KEY, None), (KEY, "bad model"),
                           ("a\nb", "m")]:
            with self.assertRaises(VoiceError):
                ClaudeChargeParser(key, model, transport=FakeTransport())
        with self.assertRaises(TypeError):
            ClaudeChargeParser(KEY)  # no default model
        with self.assertRaises(VoiceError):
            ClaudeChargeParser(KEY, "m", url="http://api.anthropic.com/v1/messages")

    async def test_unusable_tool_content_is_a_refusal(self):
        cases = [
            (api_message(tool(user="carol")), "Customer is not one of this seller's customers"),
            (api_message(tool(user="alexx")), "Customer is not one of this seller's customers"),
            (api_message(tool(user=None, candidates=["alex", "attacker"])), "Customer is not one of this seller's customers"),
            (api_message(tool(amount="12.0000000001")), "Amount must be a plain decimal GRAM value with at most 9 decimals"),
            (api_message(tool(amount="25")), "Amount exceeds the voice charge limit"),
            (api_message(tool(asset="USD")), "Only GRAM charges are supported"),
            (api_message(tool(intent="unknown", amount=None)), "Could not understand the charge"),
            (api_message(tool(intent="cancel")), "Only voice charges are supported here"),
        ]
        for message, text in cases:
            result = await self.make(FakeTransport(message=message)).parse("Twelve gram to at Alex", CUSTOMERS)
            self.assertEqual(result, refused(text), msg=json.dumps(message)[:160])

    async def test_failure_stops_and_malformed_output_raise(self):
        bad = [
            api_message(),                                   # no tool call
            api_message(tool(), tool()),                     # two calls
            api_message(tool(), name="create_charge"),       # v1 tool name
            api_message(tool(), stop="end_turn"),
            api_message(tool(), stop="refusal"),
            api_message(tool(), stop="max_tokens"),
            api_message(tool(), stop="pause_turn"),
            api_message({**tool(), "note": "x"}),
            api_message({k: v for k, v in tool().items() if k != "customer_candidates"}),
            {"type": "error", "error": {"type": "overloaded_error", "message": "secret detail"}},
        ]
        for message in bad:
            parser = self.make(FakeTransport(message=dict(message, usage={"input_tokens": 5, "output_tokens": 7})))
            with self.assertRaises(VoiceError, msg=json.dumps(message)[:120]):
                await parser.parse("Twelve gram to at Alex", CUSTOMERS)
            # Usage is still reported for cost accounting when the provider returned it.
            self.assertEqual(parser.last_usage, {"input_tokens": 5, "output_tokens": 7})

    async def test_transport_failures_are_safe(self):
        cases = [FakeTransport(status=401, message={"error": {"message": KEY}}),
                 FakeTransport(status=529, message={}), FakeTransport(raw=b"not json"),
                 FakeTransport(raw=b"x" * 300_000), FakeTransport(exc=ConnectionError(KEY)),
                 FakeTransport(exc=RuntimeError("provider detail"))]
        for fake in cases:
            parser = self.make(fake)
            with self.assertRaises(VoiceError) as ctx:
                await parser.parse("Twelve gram to at Alex", CUSTOMERS)
            self.assertNotIn(KEY, str(ctx.exception))
            self.assertNotIn("provider detail", str(ctx.exception))
            self.assertIsNone(ctx.exception.__cause__)
            self.assertEqual(len(fake.calls), 1)  # no hidden retries
            self.assertIsNone(parser.last_usage)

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

    async def test_currency_refusal_is_local_and_sends_nothing(self):
        fake = FakeTransport(message=api_message(tool()))
        result = await self.make(fake).parse_detailed("charge alex five dollars", CUSTOMERS)
        self.assertEqual(result.proposal, refused("Only GRAM charges are supported"))
        self.assertFalse(result.request_sent)
        self.assertIsNone(result.usage)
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
        self.assertEqual(result, ALEX12)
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
