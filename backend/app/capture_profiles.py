"""M8C synthetic capture profiles (docs/67 §1, §3.5; docs/68): deterministic 16 kHz s16le mono PCM.

Used by the E-1..E-5 reproduction tests and to tune the endpointer (``python -m
app.capture_profiles``). The audio is synthetic (harmonic "syllables" plus Gaussian noise from a
seeded PRNG): it reproduces *level* conditions (a quiet microphone, a noisy room), not real speech
recognition. Nothing here reads or writes files or contacts anything.
"""
from __future__ import annotations

import functools
import math
import random
import struct
from dataclasses import dataclass, field

SAMPLE_RATE = 16000
FULL_SCALE = 32767


def dbfs_to_amplitude(dbfs: float) -> float:
    return FULL_SCALE * 10 ** (dbfs / 20)


@dataclass
class Profile:
    """``pcm`` plus where speech really is (``speech_ms``: list of (start_ms, end_ms))."""

    name: str
    description: str
    pcm: bytes
    speech_ms: list = field(default_factory=list)

    @property
    def duration_ms(self) -> int:
        return len(self.pcm) * 1000 // (SAMPLE_RATE * 2)

    @property
    def speech_end_ms(self) -> int | None:
        return self.speech_ms[-1][1] if self.speech_ms else None


def _noise(rng: random.Random, n: int, rms_dbfs: float, *, mod_db: float = 0.0, mod_hz: float = 0.7) -> list[float]:
    """Gaussian noise at ``rms_dbfs``; ``mod_db`` adds a slow level wobble (babble-like non-stationarity)."""
    sigma = dbfs_to_amplitude(rms_dbfs)
    out = []
    phase = rng.random() * 2 * math.pi
    for i in range(n):
        gain = 10 ** (mod_db * math.sin(2 * math.pi * mod_hz * i / SAMPLE_RATE + phase) / 20) if mod_db else 1.0
        out.append(rng.gauss(0.0, sigma) * gain)
    return out


def _speech(rng: random.Random, words: int, peak_dbfs: float) -> tuple[list[float], list[tuple[int, int]]]:
    """Harmonic syllables with Hann envelopes, short in-word gaps and longer word gaps.

    Returns the samples (peak scaled to ``peak_dbfs``) and voiced spans in samples.
    """
    out: list[float] = []
    spans: list[tuple[int, int]] = []
    for w in range(words):
        for _ in range(rng.choice((1, 2, 2, 3))):
            dur = int(SAMPLE_RATE * rng.uniform(0.12, 0.22))
            f0 = rng.uniform(110, 190)
            start = len(out)
            for i in range(dur):
                env = math.sin(math.pi * i / dur) ** 2
                t = i / SAMPLE_RATE
                s = sum(math.sin(2 * math.pi * f0 * k * t + k) / k for k in range(1, 9))
                out.append(env * s)
            spans.append((start, len(out)))
            out.extend([0.0] * int(SAMPLE_RATE * rng.uniform(0.03, 0.07)))  # in-word gap
        if w < words - 1:
            out.extend([0.0] * int(SAMPLE_RATE * rng.uniform(0.12, 0.2)))  # word gap
    peak = max(abs(x) for x in out) or 1.0
    scale = dbfs_to_amplitude(peak_dbfs) / peak
    return [x * scale for x in out], spans


def _pack(samples: list[float]) -> bytes:
    return b"".join(struct.pack("<h", max(-32768, min(32767, int(round(x))))) for x in samples)


def build(name: str, description: str, *, seed: int, noise_dbfs: float | None, lead_ms: int, words: int,
          peak_dbfs: float, tail_ms: int, mod_db: float = 0.0, cut_ms: int | None = None) -> Profile:
    rng = random.Random(seed)
    lead = [0.0] * (SAMPLE_RATE * lead_ms // 1000)
    speech, spans = _speech(rng, words, peak_dbfs) if words else ([], [])
    tail = [0.0] * (SAMPLE_RATE * tail_ms // 1000)
    samples = lead + speech + tail
    if noise_dbfs is not None:
        noise = _noise(rng, len(samples), noise_dbfs, mod_db=mod_db)
        samples = [a + b for a, b in zip(samples, noise)]
    if cut_ms is not None:
        samples = samples[:SAMPLE_RATE * cut_ms // 1000]
    offset = len(lead)
    speech_ms = []
    for a, b in spans:
        start, end = (a + offset) * 1000 // SAMPLE_RATE, (b + offset) * 1000 // SAMPLE_RATE
        if cut_ms is not None:
            if start >= cut_ms:
                continue
            end = min(end, cut_ms)
        speech_ms.append((start, end))
    return Profile(name, description, _pack(samples), speech_ms)


@functools.lru_cache(maxsize=1)
def _profiles() -> dict[str, Profile]:
    return _build_profiles()


def profiles() -> dict[str, Profile]:
    """The docs/67 §7 profiles (deterministic; built once per process, copied per call)."""
    return dict(_profiles())


def _build_profiles() -> dict[str, Profile]:
    items = [
        build("quiet_mic", "Low-gain microphone: speech peaks about -45 dBFS over a -75 dBFS floor; 7 s quiet after.",
              seed=1, noise_dbfs=-75, lead_ms=400, words=4, peak_dbfs=-45, tail_ms=7000),
        build("noisy_room", "Noisy room: floor about -40 dBFS (+/-3 dB wobble), speech peaks -14 dBFS; 7 s noise after.",
              seed=2, noise_dbfs=-40, mod_db=3, lead_ms=400, words=4, peak_dbfs=-14, tail_ms=7000),
        build("clean_then_silence", "Clean speech (peaks -12 dBFS, floor -65 dBFS), then 3 s of silence.",
              seed=3, noise_dbfs=-65, lead_ms=400, words=4, peak_dbfs=-12, tail_ms=3000),
        build("speech_at_start", "Speech from the first sample (as when the pre-ACK buffer is flushed), floor "
              "-60 dBFS, then 3 s quiet.", seed=4, noise_dbfs=-60, lead_ms=0, words=4, peak_dbfs=-18, tail_ms=3000),
        build("manual_stop_mid_word", "Short soft utterance (peaks -46 dBFS, floor -70 dBFS) cut mid-word: "
              "the seller taps Stop while still speaking.", seed=5, noise_dbfs=-70, lead_ms=200, words=2,
              peak_dbfs=-46, tail_ms=0, cut_ms=700),
        build("noise_only", "No speech: room noise at -55 dBFS for 8 s.",
              seed=6, noise_dbfs=-55, lead_ms=8000, words=0, peak_dbfs=-20, tail_ms=0),
        build("noisy_room_low_snr", "Noisy room, quiet talker: floor -40 dBFS (+/-3 dB wobble), speech peaks "
              "-24 dBFS; 4 s noise after.", seed=8, noise_dbfs=-40, mod_db=3, lead_ms=400, words=4, peak_dbfs=-24,
              tail_ms=4000),
    ]
    out = {p.name: p for p in items}
    # Digital zeros, then low microphone hiss with soft speech: bounds abs_floor_dbfs from below.
    hiss = build("_hiss", "", seed=9, noise_dbfs=-66, lead_ms=400, words=4, peak_dbfs=-36, tail_ms=4000)
    out["zeros_then_hiss"] = Profile(
        "zeros_then_hiss", "500 ms of digital zeros, then -66 dBFS hiss and speech peaks -36 dBFS; 4 s hiss after.",
        b"\0" * SAMPLE_RATE + hiss.pcm, [(a + 500, b + 500) for a, b in hiss.speech_ms])
    # Digital zeros first (no floor estimate available), then loud noise with speech.
    loud = build("_loud", "", seed=7, noise_dbfs=-38, lead_ms=400, words=4, peak_dbfs=-12, tail_ms=4000)
    zeros = b"\0" * (SAMPLE_RATE * 2 // 2)  # 500 ms
    out["digital_silence_then_noise"] = Profile(
        "digital_silence_then_noise", "Mic warms up with 500 ms of digital zeros, then -38 dBFS noise and "
        "speech peaks -12 dBFS; 4 s noise after.", zeros + loud.pcm,
        [(a + 500, b + 500) for a, b in loud.speech_ms])
    return out


def frames(pcm: bytes, frame_bytes: int = 3200) -> list[bytes]:
    """Split into SDK-sized frames (100 ms at 16 kHz s16le by default)."""
    return [pcm[i:i + frame_bytes] for i in range(0, len(pcm), frame_bytes)]


def legacy_peak_frames(pcm: bytes, frame_bytes: int = 3200, threshold: int = 300) -> int:
    """How many frames the M8 single-sample peak rule (any |sample| > 300) calls speech (E-1)."""
    return sum(any(abs(s[0]) > threshold for s in struct.iter_unpack("<h", f)) for f in frames(pcm, frame_bytes))


if __name__ == "__main__":  # pragma: no cover - operator summary
    for p in profiles().values():
        print(f"{p.name:28s} {p.duration_ms:6d} ms  speech {p.speech_ms[:1]}..{p.speech_end_ms}  "
              f"legacy speech frames {legacy_peak_frames(p.pcm)}/{len(frames(p.pcm))}")


# --------------------------------------------------------------------------- tuning (docs/68 §2)

#: What the endpointer must do on each profile with the default 700 ms window.
EXPECTED_STOP = {"noisy_room_low_snr": "silence", "zeros_then_hiss": "silence", "quiet_mic": "silence", "noisy_room": "silence", "clean_then_silence": "silence",
                 "speech_at_start": "silence", "noise_only": "no_speech", "digital_silence_then_noise": "silence",
                 "manual_stop_mid_word": None}


def evaluate(margin_db: float, abs_floor_dbfs: float, silence_ms: int = 700) -> dict:
    """Replay every profile through an :class:`app.endpointer.Endpointer`; report pass/fail per profile.

    A speech profile passes when it stops on ``silence`` within -150..+250 ms of ``speech end +
    silence_ms`` and its first speech is within 100 ms of the real onset; ``noise_only`` must stop on
    ``no_speech`` at 6 s; ``manual_stop_mid_word`` (no automatic stop expected) must still hear speech."""
    from .endpointer import Endpointer
    out = {}
    for name, prof in profiles().items():
        ep = Endpointer(silence_ms, margin_db=margin_db, abs_floor_dbfs=abs_floor_dbfs)
        stop_at = None
        for chunk in frames(prof.pcm):
            if ep.push(chunk):
                stop_at = ep.audio_ms
                break
        ep.finish()
        want = EXPECTED_STOP[name]
        if want == "silence":
            target = prof.speech_end_ms + silence_ms
            ok = (ep.stop_reason == "silence" and target - 150 <= stop_at <= target + 250
                  and ep.first_speech_ms is not None and abs(ep.first_speech_ms - prof.speech_ms[0][0]) <= 100)
        elif want == "no_speech":
            ok = ep.stop_reason == "no_speech" and stop_at == 6000
        else:
            ok = ep.stop_reason is None and ep.speech_ms > 0
        out[name] = {"ok": ok, "reason": ep.stop_reason, "stop_ms": stop_at, "first": ep.first_speech_ms,
                     "speech_ms": ep.speech_ms, "floor": round(ep.floor, 1) if ep.floor is not None else None,
                     "reestimates": ep.reestimates}
    return out


def tune(margins=range(4, 17, 2), floors=range(-78, -47, 3)) -> list[tuple[float, float, int]]:
    """Grid search: (margin_db, abs_floor_dbfs, profiles passed)."""
    rows = []
    for margin in margins:
        for floor in floors:
            result = evaluate(float(margin), float(floor))
            rows.append((float(margin), float(floor), sum(r["ok"] for r in result.values())))
    return rows
