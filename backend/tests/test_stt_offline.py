"""Deterministic offline STT adapter tests (Milestone 3, OpenCode ownership).

No network, no recognition: :class:`app.stt.OfflineSTTAdapter` only replays an
explicit simulation transcript (docs/17: partial on feed, final on finish,
including with zero audio). Metrics are offline instrumentation only and are
asserted to be numeric durations with an injected step clock.
"""

from __future__ import annotations

import asyncio

import pytest

from app.stt import OfflineSTTAdapter
from app.voice_contracts import (
    MAX_AUDIO_BYTES,
    MAX_AUDIO_FRAME_BYTES,
    AudioFormat,
    TranscriptEvent,
    VoiceError,
)

DEFAULT_TRANSCRIPT = "Twelve gram to at Alex"

#: Allowed stage metric names (numeric millisecond durations only).
STAGE_METRICS = {
    "connect_ms", "first_feed_ms", "first_partial_ms", "first_final_ms",
    "finalize_ms", "close_ms", "total_ms",
}


def run(coro):
    """Run a coroutine to completion (no pytest-asyncio in the lock file)."""
    return asyncio.run(coro)


class StepClock:
    """Deterministic clock: every call advances the same fixed step (ms)."""

    def __init__(self, step: float = 5.0) -> None:
        self.step = step
        self.now = 1000.0

    def __call__(self) -> float:
        value = self.now
        self.now += self.step
        return value


class Recorder:
    """Async event collector matching the required callback contract."""

    def __init__(self) -> None:
        self.events: list[TranscriptEvent] = []

    async def __call__(self, event: TranscriptEvent) -> None:
        self.events.append(event)


class TestOfflineAdapterConstruction:
    def test_default_transcript(self):
        adapter = OfflineSTTAdapter()
        assert adapter.simulation is True
        assert adapter._transcript == DEFAULT_TRANSCRIPT

    def test_explicit_transcript_accepted_up_to_500_chars(self):
        adapter = OfflineSTTAdapter("x" * 500)
        assert adapter._transcript == "x" * 500

    def test_transcript_over_limit_rejected(self):
        with pytest.raises(VoiceError):
            OfflineSTTAdapter("x" * 501)

    @pytest.mark.parametrize("bad", [None, 7, b"twelve", ["t"]])
    def test_transcript_must_be_string(self, bad):
        with pytest.raises(VoiceError):
            OfflineSTTAdapter(bad)

    def test_invalid_frame_bounds_rejected(self):
        with pytest.raises(VoiceError):
            OfflineSTTAdapter(max_frame_bytes=0)
        with pytest.raises(VoiceError):
            OfflineSTTAdapter(max_frame_bytes=True)
        with pytest.raises(VoiceError):
            OfflineSTTAdapter(max_total_bytes=10)
        with pytest.raises(VoiceError):
            OfflineSTTAdapter(clock="not callable")


class TestOfflineSessionFlow:
    def test_partial_on_feed_and_final_on_finish(self):
        async def scenario():
            recorder = Recorder()
            adapter = OfflineSTTAdapter(DEFAULT_TRANSCRIPT)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await session.finish()
            await session.close()
            return recorder.events

        events = run(scenario())
        assert [(e.text, e.final, e.speech_final, e.simulation) for e in events] == [
            (DEFAULT_TRANSCRIPT, False, False, True),
            (DEFAULT_TRANSCRIPT, True, True, True),
        ]
        assert all(isinstance(e, TranscriptEvent) for e in events)

    def test_partial_on_every_feed_is_deterministic(self):
        async def scenario():
            recorder = Recorder()
            adapter = OfflineSTTAdapter("Fifteen gram to at Alex")
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00" * 3200)
            await session.feed(b"\x00" * 3200)
            await session.feed(b"\x00" * 3200)
            await session.close()
            return recorder.events

        events = run(scenario())
        assert [e.text for e in events] == ["Fifteen gram to at Alex"] * 3
        assert [e.final for e in events] == [False, False, False]

    def test_final_without_any_audio(self):
        async def scenario():
            recorder = Recorder()
            adapter = OfflineSTTAdapter(DEFAULT_TRANSCRIPT)
            session = await adapter.start(AudioFormat(), recorder)
            await session.finish()
            await session.close()
            return recorder, session

        recorder, session = run(scenario())
        assert [(e.text, e.final, e.speech_final, e.simulation) for e in recorder.events] == [
            (DEFAULT_TRANSCRIPT, True, True, True),
        ]
        # No audio was fed: the feed/partial stages stay unmeasured.
        assert "first_feed_ms" not in session.metrics
        assert "first_partial_ms" not in session.metrics

    @pytest.mark.parametrize("bad", ["text", 5, None, bytearray(b"ab"), memoryview(b"ab")])
    def test_feed_rejects_non_bytes(self, bad):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter().start(AudioFormat(), recorder)
            await session.feed(bad)

        with pytest.raises(VoiceError):
            run(scenario())

    def test_feed_rejects_empty_frame(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter().start(AudioFormat(), recorder)
            await session.feed(b"")

        with pytest.raises(VoiceError):
            run(scenario())

    def test_feed_rejects_unaligned_frame(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter().start(AudioFormat(), recorder)
            await session.feed(b"\x00" * 3)  # odd length: not whole samples

        with pytest.raises(VoiceError):
            run(scenario())

    def test_feed_rejects_oversize_frame(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter().start(AudioFormat(), recorder)
            await session.feed(b"\x00" * (MAX_AUDIO_FRAME_BYTES + 2))

        with pytest.raises(VoiceError):
            run(scenario())

    def test_frame_at_exactly_the_limit_is_accepted(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter().start(AudioFormat(), recorder)
            await session.feed(b"\x00" * MAX_AUDIO_FRAME_BYTES)
            await session.close()

        run(scenario())

    def test_total_capture_bound_is_exactly_960000_bytes(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter().start(AudioFormat(), recorder)
            for _ in range(MAX_AUDIO_BYTES // MAX_AUDIO_FRAME_BYTES):
                await session.feed(b"\x00" * MAX_AUDIO_FRAME_BYTES)
            try:
                await session.feed(b"\x00\x00")
            except VoiceError:
                return recorder, session, False
            return recorder, session, True

        recorder, session, accepted = run(scenario())
        assert not accepted
        # 15 full frames were accepted and simulated; the 16th was refused.
        assert [e.text for e in recorder.events] == [DEFAULT_TRANSCRIPT] * 15

    def test_lifecycle_rejects_misuse(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter().start(AudioFormat(), recorder)
            await session.feed(b"\x00\x00")
            await session.finish()
            return session

        session = run(scenario())
        with pytest.raises(VoiceError):
            run(session.feed(b"\x00\x00"))
        with pytest.raises(VoiceError):
            run(session.finish())
        run(session.close())
        # close is idempotent and terminal
        run(session.close())
        with pytest.raises(VoiceError):
            run(session.feed(b"\x00\x00"))
        with pytest.raises(VoiceError):
            run(session.finish())

    def test_close_without_finish_also_locks_the_session(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter().start(AudioFormat(), recorder)
            await session.close()
            return session

        session = run(scenario())
        with pytest.raises(VoiceError):
            run(session.feed(b"\x00\x00"))
        with pytest.raises(VoiceError):
            run(session.finish())

    @pytest.mark.parametrize(
        "fmt",
        [
            AudioFormat(encoding="f32le"),
            AudioFormat(sample_rate=8000),
            AudioFormat(channels=2),
            AudioFormat(sample_width_bits=24),
            None,
            object(),
        ],
    )
    def test_start_rejects_anything_but_exact_s16le_16k_mono(self, fmt):
        async def scenario(fmt):
            recorder = Recorder()
            return await OfflineSTTAdapter().start(fmt, recorder)

        with pytest.raises(VoiceError):
            run(scenario(fmt))

    @pytest.mark.parametrize("bad_callback", [None, "not callable", lambda event: None])
    def test_start_requires_async_callback(self, bad_callback):
        async def scenario(bad_callback):
            return await OfflineSTTAdapter().start(AudioFormat(), bad_callback)

        with pytest.raises(VoiceError):
            run(scenario(bad_callback))

    def test_metrics_are_deterministic_with_step_clock(self):
        async def scenario():
            recorder = Recorder()
            clock = StepClock(step=5.0)
            adapter = OfflineSTTAdapter(DEFAULT_TRANSCRIPT, clock=clock)
            session = await adapter.start(AudioFormat(), recorder)
            await session.feed(b"\x00\x00" * 1600)
            await session.finish()
            await session.close()
            return session.metrics

        metrics = run(scenario())
        assert metrics == {
            "first_feed_ms": 5.0,     # one clock step after session start
            "first_partial_ms": 10.0,  # after the callback returned
            "first_final_ms": 20.0,
            "finalize_ms": 10.0,
            "close_ms": 5.0,
            "total_ms": 40.0,
        }

    def test_metrics_are_numeric_durations_only(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter(DEFAULT_TRANSCRIPT).start(AudioFormat(), recorder)
            await session.feed(b"\x00\x00")
            await session.finish()
            await session.close()
            return session.metrics

        metrics = run(scenario())
        assert set(metrics) <= STAGE_METRICS
        for name, value in metrics.items():
            assert isinstance(value, (int, float)), name
            assert not isinstance(value, bool), name
            assert value >= 0, name

    def test_metrics_property_returns_a_copy(self):
        async def scenario():
            recorder = Recorder()
            session = await OfflineSTTAdapter(DEFAULT_TRANSCRIPT).start(AudioFormat(), recorder)
            await session.feed(b"\x00\x00")
            return session

        session = run(scenario())
        snapshot = session.metrics
        snapshot["injected"] = 1
        assert "injected" not in session.metrics

    def test_adapter_starts_independent_sessions(self):
        async def scenario():
            first_recorder, second_recorder = Recorder(), Recorder()
            adapter = OfflineSTTAdapter(DEFAULT_TRANSCRIPT)
            first = await adapter.start(AudioFormat(), first_recorder)
            second = await adapter.start(AudioFormat(), second_recorder)
            await first.feed(b"\x00\x00")
            await second.feed(b"\x00\x00")
            await second.feed(b"\x00\x00")
            await first.finish()
            await second.finish()
            await first.close()
            await second.close()
            return first_recorder.events, second_recorder.events

        first_events, second_events = run(scenario())
        assert [e.final for e in first_events] == [False, True]
        assert [e.final for e in second_events] == [False, False, True]
