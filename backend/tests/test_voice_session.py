"""VoiceSession lifecycle tests: final-only parsing, ephemeral drafts, no order side effects."""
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
        self.result = result if result is not ... else {"amount_nano": 500_000_000, "customer_id": 1001, "customer_username": "alex"}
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

    async def test_offline_end_to_end_confirm_frame(self):
        s = self.make()
        s.start("v1")
        self.assertEqual(s.accept(ev("Twelve gram", final=False)),
                         {"type": "transcript", "voice_id": "v1", "text": "Twelve gram", "is_final": False,
                          "simulation": True})
        self.assertEqual(s.accept(ev("Twelve gram to at Alex"))["text"], "Twelve gram to at Alex")
        frame = await s.finish()
        self.assertEqual(set(frame), {"type", "draft_id", "amount_nano", "asset", "customer", "alternatives",
                                      "voice_id", "simulation"})
        self.assertEqual((frame["type"], frame["amount_nano"], frame["asset"], frame["customer"],
                          frame["alternatives"], frame["voice_id"], frame["simulation"]),
                         ("confirm", "12000000000", "GRAM", "alex", [], "v1", True))
        self.assertEqual(s.draft, {"customer_id": 1001, "customer_username": "alex",
                                   "amount_nano": 12_000_000_000, "draft_id": frame["draft_id"]})
        self.assertGreaterEqual(len(frame["draft_id"]), 32)
        self.assertEqual(s.state, "confirm")
        self.assertTrue(all(isinstance(v, (int, float)) for v in s.metrics.values()))
        d = s.draft
        d["amount_nano"] = 1
        self.assertEqual(s.draft["amount_nano"], 12_000_000_000)  # copy, not mutable state

    async def test_draft_ids_random_and_new_listen_replaces_draft(self):
        s = self.make()
        ids = set()
        for i in range(5):
            s.start(f"v{i}")
            s.accept(ev("0.5 gram to @alex"))
            ids.add((await s.finish())["draft_id"])
        self.assertEqual(len(ids), 5)
        s.start("v9")
        self.assertIsNone(s.draft)
        self.assertEqual(s.transcript, "")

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
        self.assertIsNone(s.draft)
        self.assertEqual(s.state, "idle")

    async def test_silent_audio_rejected(self):
        s = self.make()
        s.start("v1")
        s.accept(ev(""))
        with self.assertRaises(VoiceError):
            await s.finish()

    async def test_amount_only_correction_yields_no_draft(self):
        s = self.make()
        s.start("v1")
        s.accept(ev("Twelve, no, fifteen gram"))
        with self.assertRaisesRegex(VoiceError, "customer"):
            await s.finish()
        self.assertIsNone(s.draft)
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
            s.accept(ev("more"))  # confirm state is not listening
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
        self.assertIsNone(s.draft)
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
        self.assertIsNone(s.draft)
        self.assertEqual((s.state, s.voice_id), ("listening", "v2"))

    async def test_discard_after_confirm(self):
        s = self.make()
        s.start("v1")
        s.accept(ev("0.5 gram to @alex"))
        await s.finish()
        s.discard()
        self.assertIsNone(s.draft)
        self.assertEqual(s.state, "idle")

    async def test_parser_output_revalidated_against_seller_customers(self):
        bad_results = [
            {"amount_nano": 5, "customer_id": 9999, "customer_username": "alex"},
            {"amount_nano": 5, "customer_id": 1001, "customer_username": "bob_2"},
            {"amount_nano": 20_000_000_001, "customer_id": 1001, "customer_username": "alex"},
            {"amount_nano": 0, "customer_id": 1001, "customer_username": "alex"},
            {"amount_nano": "5", "customer_id": 1001, "customer_username": "alex"},
            {"amount_nano": True, "customer_id": 1001, "customer_username": "alex"},
            {"amount_nano": 5, "customer_id": 1001, "customer_username": "alex", "order": "x"},
            None,
        ]
        for result in bad_results:
            s = self.make(RecordingParser(result=result))
            s.start("v1")
            s.accept(ev("0.5 gram to @alex", simulation=False))
            with self.assertRaises(VoiceError, msg=repr(result)):
                await s.finish()
            self.assertIsNone(s.draft)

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
        # handle, so a draft can only become an order through the manager's explicit confirmation.
        import app.voice as voice_module
        for forbidden in ("orders", "db", "payments", "telegram", "watcher", "sqlite3"):
            self.assertNotIn(forbidden, vars(voice_module))


if __name__ == "__main__":
    unittest.main()
