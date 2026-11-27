"""M8C backend endpointer (docs/67 §3.5, docs/68 §2): the ONLY automatic end of a voice capture.

Audio-time based and deterministic (no wall clock), so the same PCM always stops at the same place:

* every 20 ms subframe (320 samples of 16 kHz s16le mono) gets an RMS level in dBFS (digital
  silence is clamped to :data:`DBFS_MIN`);
* the noise floor is the quietest subframe of the first 300 ms (at most -40 dBFS, so speech from
  the first sample is not taken for noise), then tracked slowly during non-speech (faster
  downwards than upwards);
* a subframe is speech when ``rms >= max(floor + margin_db, abs_floor_dbfs)``;
* stop rules: ``silence`` after ``silence_ms`` of non-speech once at least 200 ms of speech was
  heard; ``no_speech`` after ``no_speech_ms`` without that much speech; ``max_duration`` at
  ``max_ms`` of audio;
* re-estimation: when *no* subframe of the last 2 s fell below the speech threshold, that "speech"
  is steady noise louder than the first estimate (the microphone started with digital zeros, or
  noise began after the start). The floor jumps to the quietest subframe of that window and the
  run is re-classified as non-speech.

``margin_db`` and ``abs_floor_dbfs`` were tuned on :mod:`app.capture_profiles` (docs/68 §2).
"""
from __future__ import annotations

import math
import operator
import sys
from array import array
from collections import deque

from .assistant_contracts import (DEFAULT_NO_SPEECH_MS, DEFAULT_SILENCE_MS, ENDPOINT_MODE, MAX_CAPTURE_MS,
                                  MAX_SILENCE_MS, MIN_SILENCE_MS, MIN_SPEECH_MS)

SAMPLE_RATE = 16000
SUBFRAME_MS = 20
SUBFRAME_SAMPLES = SAMPLE_RATE * SUBFRAME_MS // 1000
SUBFRAME_BYTES = SUBFRAME_SAMPLES * 2
DBFS_MIN = -100.0
INIT_MS = 300
#: Tuned on the synthetic profiles (docs/68 §2): the middle of the range that passes every profile.
MARGIN_DB = 7.0
ABS_FLOOR_DBFS = -60.0
#: Non-speech floor tracking per subframe (EMA weights): slow up, faster down.
FLOOR_RISE = 0.02   # ~1 s time constant
FLOOR_FALL = 0.2    # ~100 ms time constant
REESTIMATE_MS = 2000
MAX_FLOOR_DBFS = -20.0
#: The first estimate is capped: speech from the very first sample (a flushed pre-ACK buffer) must
#: not become the floor. Louder steady noise is caught by re-estimation instead.
INIT_FLOOR_MAX_DBFS = -40.0
LEGACY_PEAK_THRESHOLD = 300  # M8's single-sample rule, kept only for the capture_stats comparison


def _samples(pcm: bytes) -> array:
    values = array("h")
    values.frombytes(pcm)
    if sys.byteorder != "little":  # pragma: no cover - s16le on a big-endian host
        values.byteswap()
    return values


def rms_dbfs(samples) -> float:
    if not samples:
        return DBFS_MIN
    power = sum(map(operator.mul, samples, samples)) / len(samples)
    if power <= 0:
        return DBFS_MIN
    return max(DBFS_MIN, 10 * math.log10(power / (32768.0 * 32768.0)))


def peak_dbfs(peak: int) -> float:
    return DBFS_MIN if peak <= 0 else max(DBFS_MIN, 20 * math.log10(peak / 32768.0))


def validate_silence_ms(value):
    if type(value) is not int or not MIN_SILENCE_MS <= value <= MAX_SILENCE_MS:
        raise ValueError(f"Voice endpoint must be an integer from {MIN_SILENCE_MS} to {MAX_SILENCE_MS} ms")
    return value


def endpoint_config(silence_ms: int) -> dict:
    """The ``endpoint`` object of the snapshot ``voice`` and the ``listening`` ACK (docs/67 §3.1)."""
    return {"silence_ms": silence_ms, "no_speech_ms": DEFAULT_NO_SPEECH_MS, "max_ms": MAX_CAPTURE_MS,
            "mode": ENDPOINT_MODE}


def percentile(values, pct: float) -> float:
    if not values:
        return DBFS_MIN
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(pct / 100 * len(ordered)) - 1))
    return ordered[index]


class Endpointer:
    """Feed PCM with :meth:`push`; it returns a stop reason once (``silence``, ``no_speech`` or
    ``max_duration``), else ``None``. :meth:`stats` gives the level and speech part of capture_stats."""

    def __init__(self, silence_ms: int = DEFAULT_SILENCE_MS, *, no_speech_ms: int = DEFAULT_NO_SPEECH_MS,
                 max_ms: int = MAX_CAPTURE_MS, margin_db: float = MARGIN_DB, abs_floor_dbfs: float = ABS_FLOOR_DBFS):
        self.silence_ms = validate_silence_ms(silence_ms)
        self.no_speech_ms, self.max_ms = no_speech_ms, max_ms
        self.margin_db, self.abs_floor_dbfs = margin_db, abs_floor_dbfs
        self._carry = b""
        self.audio_ms = 0
        self.floor: float | None = None
        self._init: list[float] = []
        self.speech_ms = 0
        self.first_speech_ms: int | None = None
        self.last_speech_ms: int | None = None
        self._before_run_last: int | None = None
        self._before_run_first: int | None = None
        self.run_ms = 0
        self.trailing_ms = 0
        self._window: deque = deque(maxlen=REESTIMATE_MS // SUBFRAME_MS)
        self.levels: list[float] = []
        self.peak = 0
        self.reestimates = 0
        self.stop_reason: str | None = None

    # ------------------------------------------------------------------ classification

    @property
    def threshold(self) -> float:
        floor = DBFS_MIN if self.floor is None else self.floor
        return max(floor + self.margin_db, self.abs_floor_dbfs)

    @property
    def heard_speech(self) -> bool:
        """At least 200 ms of speech (arms the silence rule; the batch upload rule)."""
        return self.speech_ms >= MIN_SPEECH_MS

    @property
    def any_speech(self) -> bool:
        return self.speech_ms > 0

    def push(self, pcm: bytes) -> str | None:
        data = self._carry + pcm
        whole = len(data) - len(data) % SUBFRAME_BYTES
        self._carry = data[whole:]
        reason = None
        for offset in range(0, whole, SUBFRAME_BYTES):
            samples = _samples(data[offset:offset + SUBFRAME_BYTES])
            self.peak = max(self.peak, max(samples), -min(samples))
            level = rms_dbfs(samples)
            self.levels.append(level)
            self.audio_ms += SUBFRAME_MS
            if self.floor is None:
                self._init.append(level)
                if self.audio_ms >= INIT_MS:
                    self.floor = min(INIT_FLOOR_MAX_DBFS, min(self._init))
                    start = self.audio_ms - SUBFRAME_MS * len(self._init)
                    for i, value in enumerate(self._init):
                        self._classify(value, start + i * SUBFRAME_MS)
                    self._init = []
            else:
                self._classify(level, self.audio_ms - SUBFRAME_MS)
            reason = reason or self._rules()
        if reason and self.stop_reason is None:
            self.stop_reason = reason
            return reason
        return None

    def _classify(self, level: float, start_ms: int) -> None:
        self._window.append(level)
        if level >= self.threshold:
            if self.run_ms == 0:
                self._before_run_last, self._before_run_first = self.last_speech_ms, self.first_speech_ms
            self.speech_ms += SUBFRAME_MS
            self.run_ms += SUBFRAME_MS
            self.trailing_ms = 0
            if self.first_speech_ms is None:
                self.first_speech_ms = start_ms
            self.last_speech_ms = start_ms + SUBFRAME_MS
            if self.run_ms >= REESTIMATE_MS and len(self._window) == self._window.maxlen \
                    and min(self._window) >= self.threshold:
                self._reestimate()
        else:
            self.run_ms = 0
            self.trailing_ms += SUBFRAME_MS
            weight = FLOOR_RISE if level > self.floor else FLOOR_FALL
            self.floor = min(MAX_FLOOR_DBFS, self.floor + weight * (level - self.floor))

    def _reestimate(self) -> None:
        """The last 2 s had no dip below the threshold: it was steady noise. The floor jumps to the
        quietest subframe of that window and the run is re-classified against the new threshold."""
        self.reestimates += 1
        self.floor = min(MAX_FLOOR_DBFS, min(self._window))
        run = self.levels[-(self.run_ms // SUBFRAME_MS):]
        run_start = self.audio_ms - self.run_ms
        self.speech_ms -= self.run_ms
        self.last_speech_ms, self.first_speech_ms = self._before_run_last, self._before_run_first
        self.run_ms = self.trailing_ms = 0
        threshold = self.threshold
        for i, level in enumerate(run):
            if level >= threshold:
                start = run_start + i * SUBFRAME_MS
                self.speech_ms += SUBFRAME_MS
                self.run_ms += SUBFRAME_MS
                self.trailing_ms = 0
                if self.first_speech_ms is None:
                    self.first_speech_ms = start
                self.last_speech_ms = start + SUBFRAME_MS
            else:
                self.run_ms = 0
                self.trailing_ms += SUBFRAME_MS
        self._before_run_last, self._before_run_first = self.last_speech_ms, self.first_speech_ms

    def _rules(self) -> str | None:
        if self.floor is None:
            return "max_duration" if self.audio_ms >= self.max_ms else None
        if self.heard_speech and self.trailing_ms >= self.silence_ms:
            return "silence"
        if not self.heard_speech and self.audio_ms >= self.no_speech_ms:
            return "no_speech"
        if self.audio_ms >= self.max_ms:
            return "max_duration"
        return None

    def finish(self) -> None:
        """End of input (a tap): classify a short capture that never filled the first 300 ms."""
        if self.floor is None and self._init:
            self.floor = min(INIT_FLOOR_MAX_DBFS, min(self._init))
            start = self.audio_ms - SUBFRAME_MS * len(self._init)
            for i, value in enumerate(self._init):
                self._classify(value, start + i * SUBFRAME_MS)
            self._init = []

    def stats(self) -> dict:
        levels = self.levels
        return {
            "rms_dbfs_p10": round(percentile(levels, 10), 1), "rms_dbfs_p50": round(percentile(levels, 50), 1),
            "rms_dbfs_p90": round(percentile(levels, 90), 1), "peak_dbfs_max": round(peak_dbfs(self.peak), 1),
            "noise_floor_dbfs": round(DBFS_MIN if self.floor is None else self.floor, 1),
            "speech_ms": self.speech_ms,
            "first_speech_ms": -1 if self.first_speech_ms is None else self.first_speech_ms,
            "last_speech_ms": -1 if self.last_speech_ms is None else self.last_speech_ms,
        }


def legacy_peak_speech(pcm: bytes) -> bool:
    """The M8 rule (any |sample| > 300), for ``legacy_peak_speech_frames`` only. Never decides anything."""
    samples = _samples(pcm[:len(pcm) - len(pcm) % 2])
    return bool(samples) and max(max(samples), -min(samples)) > LEGACY_PEAK_THRESHOLD
