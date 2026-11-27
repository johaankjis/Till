"""VoiceSession lifecycle tests: final-only parsing, form proposals only, no draft or order side effects."""
from __future__ import annotations

import asyncio
import unittest

from app.charge_parser import OfflineChargeParser
from app.voice import VoiceSession
from app.voice_contracts import TranscriptEvent, VoiceError

CUSTOMERS = [{"customer_id": 1001, "username": "alex"}, {"customer_id": 1002, "username": "bob_2"}]


def ev(text, final=True, simulation=True):
    return TranscriptEvent(text=text, final=final, speech_final=final, simulation=simulation)


class RecordingParser:
    simulation = False

    def __init__(self, result=..., exc=None, gate=None):
        self.result = result if result is not ... else {"customer": {"customer_id": 1001, "username": "alex"},
                                                        "amount_nano": 500_000_000, "candidates": [], "message": None}
        self.exc, self.gate, self.calls = exc, gate, []

    async def parse(self, transcript, customers):
        self.calls.append((transcript, customers))
        if self.gate:
            await self.gate.wait()
        if self.exc:
            raise self.exc
        return self.result


class VoiceSessionTests(unittest.IsolatedAsyncioTestCase):
    def make(self, parser=None, customers=None):
        self.customer_calls = 0

        def load():
            self.customer_calls += 1
            return list(CUSTOMERS if customers is None else customers)
        return VoiceSession(parser or OfflineChargeParser(), load)

    async def test_offline_end_to_end_proposal_frame(self):
        s = self.make()
        s.start("v1")
        self.assertEqual(s.accept(ev("Twelve gram", final=False)),
                         {"type": "transcript", "voice_id": "v1", "text": "Twelve gram", "is_final": False,
                          "simulation": True})
        self.assertEqual(s.accept(ev("Twelve gram to at Alex"))["text"], "Twelve gram to at Alex")
        frame = await s.finish()
        self.assertEqual(frame, {"type": "voice_proposal", "voice_id": "v1", "transcript": "Twelve gram to at Alex",
                                 "customer": {"customer_id": 1001, "username": "alex"},
                                 "amount_nano": "12000000000", "candidates": [], "message": None,
                                 "simulation": True})
        self.assertNotIn("draft_id", frame)
        self.assertFalse(hasattr(s, "draft"))  # nothing is stored that a confirm could accept
        self.assertEqual(s.state, "proposed")
        self.assertTrue(all(isinstance(v, (int, float)) for v in s.metrics.values()))

    async def test_partial_and_refusal_proposals(self):
        s = self.make()
        s.start("v1")
        s.accept(ev("Twelve, no, fifteen gram"))
        frame = await s.finish()
        self.assertEqual((frame["customer"], frame["amount_nano"], frame["candidates"], frame["message"]),
                         (None, "15000000000", [], "Say which customer to charge"))
        s.start("v2")
        s.accept(ev("twelve dollars to alex"))
        frame = await s.finish()
        self.assertEqual((frame["customer"], frame["amount_nano"], frame["candidates"], frame["message"]),
                         (None, None, [], "Only GRAM charges are supported"))
        self.assertEqual(frame["transcript"], "twelve dollars to alex")

    async def test_new_listen_resets(self):
        s = self.make()
        for i in range(3):
            s.start(f"v{i}")
            s.accept(ev("0.5 gram to @alex"))
            self.assertEqual((await s.finish())["voice_id"], f"v{i}")
        s.start("v9")
        self.assertEqual((s.state, s.transcript), ("listening", ""))

    async def test_only_final_text_parsed_and_finals_joined(self):
        parser = RecordingParser()
        s = self.make(parser)
        s.start("v1")
        s.accept(ev("Twelve gram", final=False, simulation=False))
        s.accept(ev("Twelve gram", simulation=False))
        s.accept(ev("to at alex extra partial", final=False, simulation=False))
        frame = s.accept(ev("to at alex", simulation=False))
        self.assertEqual(frame["text"], "Twelve gram to at alex")
        s.accept(ev("ignored trailing partial", final=False, simulation=False))
        await s.finish()
        self.assertEqual(parser.calls[0][0], "Twelve gram to at alex")
        self.assertEqual(parser.calls[0][1], CUSTOMERS)
        self.assertEqual(self.customer_calls, 1)

    async def test_partial_only_cannot_authorize(self):
        parser = RecordingParser()
        s = self.make(parser)
        s.start("v1")
        s.accept(ev("Twelve gram to at Alex", final=False))
        with self.assertRaisesRegex(VoiceError, "No speech"):
            await s.finish()
        self.assertEqual(parser.calls, [])
        self.assertEqual(s.state, "idle")

    async def test_silent_audio_rejected(self):
        s = self.make()
        s.start("v1")
        s.accept(ev(""))
        with self.assertRaises(VoiceError):
            await s.finish()

    async def test_failed_listen_cannot_be_reparsed(self):
        s = self.make(RecordingParser(exc=VoiceError("Charge parser unavailable")))
        s.start("v1")
        s.accept(ev("Twelve, no, fifteen gram", simulation=False))
        with self.assertRaisesRegex(VoiceError, "unavailable"):
            await s.finish()
        self.assertEqual(s.state, "idle")
        with self.assertRaises(VoiceError):
            await s.finish()  # cannot re-parse a failed listen

    async def test_lifecycle_enforced(self):
        s = self.make()
        with self.assertRaises(VoiceError):
            s.accept(ev("x"))
        with self.assertRaises(VoiceError):
            await s.finish()
        for bad in ["", "a" * 129, "v 1", None, 5, "v/1"]:
            with self.assertRaises(VoiceError):
                s.start(bad)
        s.start("v1")
        s.accept(ev("0.5 gram to @alex"))
        await s.finish()
        with self.assertRaises(VoiceError):
            s.accept(ev("more"))  # proposed state is not listening
        with self.assertRaises(VoiceError):
            await s.finish()
        with self.assertRaises(VoiceError):
            VoiceSession(object(), lambda: CUSTOMERS)

    async def test_transcript_bounds_and_event_validation(self):
        s = self.make()
        s.start("v1")
        with self.assertRaises(VoiceError):
            s.accept(ev("x" * 501, final=False))
        s.accept(ev("x" * 300))
        with self.assertRaises(VoiceError):
            s.accept(ev("y" * 250))  # combined finals over 500
        with self.assertRaises(VoiceError):
            s.accept({"text": "hi", "final": True})
        with self.assertRaises(VoiceError):
            s.accept(TranscriptEvent(text=5, final=True))
        with self.assertRaises(VoiceError):
            s.accept(ev("mixed", simulation=False))  # source cannot change mid-listen

    async def test_discard_resets_and_invalidates_inflight_parse(self):
        gate = asyncio.Event()
        s = self.make(RecordingParser(gate=gate))
        s.start("v1")
        s.accept(ev("0.5 gram to @alex", simulation=False))
        task = asyncio.create_task(s.finish())
        await asyncio.sleep(0)
        self.assertEqual(s.state, "processing")
        s.discard()
        gate.set()
        with self.assertRaisesRegex(VoiceError, "replaced or discarded"):
            await task
        self.assertEqual((s.state, s.voice_id, s.transcript), ("idle", None, ""))

    async def test_new_start_during_parse_ignores_late_result(self):
        gate = asyncio.Event()
        s = self.make(RecordingParser(gate=gate))
        s.start("v1")
        s.accept(ev("0.5 gram to @alex", simulation=False))
        task = asyncio.create_task(s.finish())
        await asyncio.sleep(0)
        s.start("v2")
        gate.set()
        with self.assertRaises(VoiceError):
            await task
        self.assertEqual((s.state, s.voice_id), ("listening", "v2"))

    async def test_discard_after_proposal(self):
        s = self.make()
        s.start("v1")
        s.accept(ev("0.5 gram to @alex"))
        await s.finish()
        s.discard()
        self.assertEqual((s.state, s.voice_id), ("idle", None))

    async def test_parser_output_revalidated_against_seller_customers(self):
        alex = {"customer_id": 1001, "username": "alex"}

        def result(**kw):
            base = {"customer": alex, "amount_nano": 5, "candidates": [], "message": None}
            base.update(kw)
            return base
        bad_results = [
            result(customer={"customer_id": 9999, "username": "alex"}),
            result(customer={"customer_id": 1001, "username": "bob_2"}),
            result(customer={"customer_id": 1001, "username": "alex", "chat_id": 1}),
            result(customer=None, candidates=[{"customer_id": 1001, "username": "alex"},
                                              {"customer_id": 4242, "username": "attacker"}]),
            result(customer=None, candidates=[alex, alex]),
            result(candidates=[{"customer_id": 1002, "username": "bob_2"}]),  # both customer and candidates
            result(customer=None, candidates=[alex] * 6),
            result(amount_nano=20_000_000_001), result(amount_nano=0), result(amount_nano="5"),
            result(amount_nano=True), result(message=5), result(message=""), result(message="x" * 161),
            result(customer=None, amount_nano=None),  # nothing and no message
            {"amount_nano": 5, "customer_id": 1001, "customer_username": "alex"},  # v1 shape
            dict(result(), order="x"),
            None,
        ]
        for result in bad_results:
            s = self.make(RecordingParser(result=result))
            s.start("v1")
            s.accept(ev("0.5 gram to @alex", simulation=False))
            with self.assertRaises(VoiceError, msg=repr(result)):
                await s.finish()
            self.assertEqual(s.state, "idle")

    async def test_parser_errors_are_safe(self):
        s = self.make(RecordingParser(exc=RuntimeError("sk-secret provider body")))
        s.start("v1")
        s.accept(ev("0.5 gram to @alex", simulation=False))
        with self.assertRaises(VoiceError) as ctx:
            await s.finish()
        self.assertNotIn("sk-secret", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)

    async def test_async_customer_loader_and_live_simulation_flag(self):
        async def load():
            return CUSTOMERS
        s = VoiceSession(RecordingParser(), load)
        s.start("v1")
        self.assertFalse(s.accept(ev("0.5 gram to @alex", simulation=False))["simulation"])
        frame = await s.finish()
        self.assertFalse(frame["simulation"])
        # Offline parser marks the result simulated even with a live transcript.
        s2 = VoiceSession(OfflineChargeParser(), load)
        s2.start("v2")
        s2.accept(ev("0.5 gram to @alex", simulation=False))
        self.assertTrue((await s2.finish())["simulation"])

    async def test_session_has_no_order_side_effects(self):
        # VoiceSession only sees the parser and a customer loader; it has no engine, DB or payment
        # handle, and issues no draft id: an order exists only via prepare_charge + explicit confirm.
        import app.voice as voice_module
        for forbidden in ("orders", "db", "payments", "telegram", "watcher", "sqlite3"):
            self.assertNotIn(forbidden, vars(voice_module))


if __name__ == "__main__":
    unittest.main()
