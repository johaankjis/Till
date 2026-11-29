"""M8C E-1..E-7 (docs/67 §1, docs/68 §1) on synthetic profiles, through ``VoiceConnection``.

Commit f7bb6e4 ran these profiles against the M8B code and asserted the symptoms (recorded in
docs/68 §1). These tests assert the fixed behaviour; ``legacy_peak_speech_frames`` keeps the M8 rule
visible for comparison on a real microphone.
"""
import asyncio
import json
import os
import stat
import struct

import pytest

from app.assistant_contracts import CAPTURE_STAT_NAMES, STOP_REASONS
from app.capture_profiles import frames, legacy_peak_frames, profiles
from app.voice_connection import VoiceConnection
from m8c_capture_support import FORMAT, FakeRouter, engine_for, replay

P = profiles()
SILENCE, NO_SPEECH, MAX_DURATION, TAP = (STOP_REASONS[k] for k in ('silence', 'no_speech', 'max_duration', 'tap'))


def run(tmp_path, name, **kw):
    return asyncio.run(replay(tmp_path, P[name].pcm, **kw))


def assert_stops_after_speech(result, name, window=700):
    end = P[name].speech_end_ms
    assert result.stopped_at_ms is not None and end + window - 200 <= result.stopped_at_ms <= end + window + 300, \
        (name, end, result.stopped_at_ms)
    stats = result.stats()
    assert stats['stop_reason'] == SILENCE and stats['uploaded'] == 1
    assert result.result()['type'] == 'voice_proposal'


# ----------------------------------------------------------------- E-1: fixed single-sample peak rule

def test_e1_the_m8_peak_rule_misreads_both_level_extremes():
    assert legacy_peak_frames(P['quiet_mic'].pcm) == 0  # quiet mic: nothing is ever speech
    noisy = P['noisy_room']
    assert legacy_peak_frames(noisy.pcm) == len(frames(noisy.pcm))  # noisy room: everything is speech


def test_e1_quiet_mic_now_stops_after_the_silence_window(tmp_path):
    result = run(tmp_path, 'quiet_mic', pad_to_ms=31_000)
    assert_stops_after_speech(result, 'quiet_mic')
    assert result.stats()['legacy_peak_speech_frames'] == 0  # the M8 rule would never have armed


def test_e1_noisy_room_now_stops_after_the_silence_window(tmp_path):
    result = run(tmp_path, 'noisy_room', pad_to_ms=31_000)
    assert_stops_after_speech(result, 'noisy_room')
    stats = result.stats()
    assert stats['legacy_peak_speech_frames'] == stats['frames']  # the M8 rule: speech all the way
    assert -45 <= stats['noise_floor_dbfs'] <= -37


@pytest.mark.parametrize('name', ['clean_then_silence', 'speech_at_start', 'noisy_room_low_snr', 'zeros_then_hiss',
                                  'digital_silence_then_noise'])
def test_profiles_stop_after_speech(tmp_path, name):
    assert_stops_after_speech(run(tmp_path, name), name)


@pytest.mark.parametrize('window', [400, 1000, 1500])
def test_the_configured_window_is_what_the_seller_gets(tmp_path, window):
    assert_stops_after_speech(run(tmp_path, 'clean_then_silence', endpoint_ms=window), 'clean_then_silence', window)


# ----------------------------------------------------------------- E-2: no peak upload gate

def test_e2_manual_stop_with_soft_speech_is_uploaded(tmp_path):
    result = run(tmp_path, 'quiet_mic', manual_stop_ms=3000)
    assert result.uploads == 1
    assert result.result()['type'] == 'voice_proposal'
    assert result.stats()['stop_reason'] == TAP


def test_e2_manual_stop_mid_word_is_uploaded(tmp_path):
    result = run(tmp_path, 'manual_stop_mid_word', manual_stop_ms=700)
    assert result.uploads == 1 and result.result()['type'] == 'voice_proposal'


def test_manual_stop_needs_300_ms_without_speech(tmp_path):
    result = asyncio.run(replay(tmp_path, b'\0' * (32 * 200), manual_stop_ms=200))
    assert result.uploads == 0 and result.result()['message'] == 'No speech recognized'
    longer = asyncio.run(replay(tmp_path / 'b', b'\0' * (32 * 400), manual_stop_ms=400))
    assert longer.uploads == 1  # a manual stop with >= 300 ms of audio is uploaded even if quiet


def test_no_speech_stops_at_six_seconds_without_upload(tmp_path):
    result = run(tmp_path, 'noise_only')
    assert result.stopped_at_ms == 6000 and result.uploads == 0
    assert result.result()['message'] == 'No speech recognized'
    assert result.stats()['stop_reason'] == NO_SPEECH and result.stats()['uploaded'] == 0
    assert result.types()[-2:] == ['error', 'capture_stats']


def test_maximum_duration_stops_continuous_speech(tmp_path):
    speechy = P['clean_then_silence'].pcm[32 * 400:32 * 3400] * 12  # 36 s, gaps shorter than the window
    result = asyncio.run(replay(tmp_path, speechy))
    assert result.stopped_at_ms == 30_000 and result.stats()['stop_reason'] == MAX_DURATION


# ----------------------------------------------------------------- E-7 (new): frames in flight after a server stop

def test_e7_frames_in_flight_after_the_server_stop_are_ignored(tmp_path):
    result = run(tmp_path, 'clean_then_silence', frames_after_stop=3, router=FakeRouter(stt_delay=0.05))
    assert result.result()['type'] == 'voice_proposal'
    assert 'Audio interrupted' not in json.dumps(result.frames)
    metrics = [f for f in result.frames if f['type'] == 'voice_metrics'][-1]['metrics']
    assert metrics['late_frames'] == 3


def test_audio_without_any_run_is_still_refused(tmp_path):
    async def go():
        engine = engine_for(tmp_path)

        async def send(frame):
            pass
        voice = VoiceConnection(engine, 1, send)
        try:
            with pytest.raises(Exception):
                await voice.feed(b'\0\0')
        finally:
            engine.close()
    asyncio.run(go())


# ----------------------------------------------------------------- capture_stats (docs/67 §3.6)

def test_capture_stats_follow_the_result_and_precede_metrics(tmp_path):
    result = run(tmp_path, 'clean_then_silence')
    assert result.types()[-3:] == ['voice_proposal', 'capture_stats', 'voice_metrics']
    stats = result.stats()
    assert set(stats) == set(CAPTURE_STAT_NAMES)
    assert all(type(v) in (int, float) and not isinstance(v, bool) for v in stats.values())
    assert stats['frames'] == len(frames(P['clean_then_silence'].pcm[:32 * result.stopped_at_ms]))
    assert stats['frame_bytes_min'] == stats['frame_bytes_max'] == 3200
    assert stats['audio_ms'] == result.stopped_at_ms == stats['stop_ms']
    assert stats['first_speech_ms'] <= P['clean_then_silence'].speech_ms[0][0] + 60
    assert stats['transcript_chars'] == len('charge alex three grams')
    assert stats['rms_dbfs_p10'] <= stats['rms_dbfs_p50'] <= stats['rms_dbfs_p90'] <= stats['peak_dbfs_max']
    assert stats['speech_ms'] > 1000 and 0 <= stats['gap_ms_p50'] <= stats['gap_ms_max']


class _Streaming:
    """A direct-like streaming STT: audio flows as it arrives; the final transcript at finish."""
    metrics = {}

    async def start(self, fmt, callback):
        self.callback = callback
        return self

    async def feed(self, pcm):
        pass

    async def finish(self):
        from app.voice_contracts import TranscriptEvent
        await self.callback(TranscriptEvent('home', True, True, False))

    async def close(self):
        pass


class _NeverParser:
    simulation = False

    async def parse(self, transcript, customers):  # pragma: no cover - navigation is local
        raise AssertionError('navigation must not reach the parser')


class _GeminiRouter(FakeRouter):
    async def __call__(self, url, headers, body, timeout):
        schema = json.loads(body)['response_format']['json_schema']['schema']['properties']
        out = {k: None for k in schema}
        out.update(transcript='home', intent='navigate', target='HOME', customer_candidates=[], asset='GRAM')
        if 'refers_to_previous' in out:
            out['refers_to_previous'] = False
        return 200, json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(out)}}],
                                'usage': {'cost': 0.00001}}).encode()


def test_capture_stats_for_every_stack(tmp_path):
    """Offline simulation, a streaming (direct-like) STT and stack C all send capture_stats."""
    from app import openrouter as orr

    async def go(path, **kw):
        engine = engine_for(path)
        sent = []

        async def send(frame):
            sent.append(frame)
        voice = VoiceConnection(engine, 1, send, **kw)
        try:
            sim = not kw
            await voice.start({'simulation': sim, 'audio_format': FORMAT, **({'simulation_text': 'home'} if sim else {})})
            for chunk in frames(P['clean_then_silence'].pcm[:32 * 1000]):
                await voice.feed(chunk)
            await voice.stop()
            await voice.task
        finally:
            await voice.close()
            engine.close()
        return sent

    client = orr.OpenRouterClient('sk-or-test-not-a-real-key-c', transport=_GeminiRouter())
    stacks = [{}, {'parser': _NeverParser(), 'stt_factory': lambda _: _Streaming(), 'verified_live_voice': True},
              {'parser': orr.AudioIntentOnlyParser(), 'stt_factory': orr.GeminiAudioFactory(client),
               'verified_live_voice': True}]
    for index, kw in enumerate(stacks):
        (tmp_path / str(index)).mkdir()
        sent = asyncio.run(go(tmp_path / str(index), **kw))
        types = [f['type'] for f in sent]
        assert types[-3:] == ['voice_navigate', 'capture_stats', 'voice_metrics'], types
        stats = sent[-2]['stats']
        assert set(stats) == set(CAPTURE_STAT_NAMES) and stats['stop_reason'] == TAP
        assert stats['uploaded'] == (0 if not kw else 1)


def test_listening_ack_advertises_the_endpoint(tmp_path):
    result = run(tmp_path, 'clean_then_silence', endpoint_ms=900)
    ack = result.frames[0]
    assert ack['type'] == 'listening'
    assert ack['endpoint'] == {'silence_ms': 900, 'no_speech_ms': 6000, 'max_ms': 30000, 'mode': 'rms-adaptive'}


# ----------------------------------------------------------------- --capture-debug / --capture-wav

def test_capture_debug_writes_private_stats_and_optional_wav(tmp_path):
    debug = tmp_path / 'debug'
    (tmp_path / 'a').mkdir()
    run(tmp_path / 'a', 'clean_then_silence', connection_kwargs={'capture_debug_dir': debug})
    [only] = list(debug.iterdir())
    assert only.suffix == '.json' and stat.S_IMODE(only.stat().st_mode) == 0o600
    record = json.loads(only.read_text())
    assert set(record['stats']) == set(CAPTURE_STAT_NAMES)
    assert 'alex' not in only.read_text()  # numbers only: no words, no audio
    wav_dir = tmp_path / 'wav'
    (tmp_path / 'b').mkdir()
    run(tmp_path / 'b', 'clean_then_silence', connection_kwargs={'capture_debug_dir': wav_dir, 'capture_wav': True})
    files = sorted(wav_dir.iterdir(), key=lambda p: p.suffix)
    assert [p.suffix for p in files] == ['.json', '.wav']
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in files)
    from app.openrouter import read_wav_strict
    pcm = read_wav_strict(files[1].read_bytes())
    assert len(pcm) == json.loads(files[0].read_text())['stats']['bytes']


def test_capture_debug_is_off_by_default_and_wav_needs_a_directory(tmp_path):
    before = set(os.listdir(tmp_path))
    run(tmp_path, 'clean_then_silence')
    assert set(os.listdir(tmp_path)) - before <= {'capture.db', 'capture.db-wal', 'capture.db-shm'}
    with pytest.raises(ValueError):
        VoiceConnection(None, 1, None, capture_wav=True)


# ----------------------------------------------------------------- endpointer unit facts

def test_endpointer_is_deterministic_and_frame_size_independent():
    from app.endpointer import Endpointer
    results = []
    for size in (640, 3200, 4096, 64000):
        ep = Endpointer(700)
        reason = None
        for chunk in frames(P['noisy_room'].pcm, size):
            reason = ep.push(chunk)
            if reason:
                break
        results.append((reason, ep.speech_ms, ep.first_speech_ms))
    assert results[0][0] == 'silence' and len({r[1:] for r in results}) == 1


def test_endpointer_window_bounds_and_speech_from_the_first_sample():
    from app.endpointer import Endpointer
    for bad in (399, 1501, 700.0, True):
        with pytest.raises(ValueError):
            Endpointer(bad)
    ep = Endpointer(400)
    ep.push(struct.pack('<h', 3000) * 16000)  # 1 s of loud tone from the first sample
    assert ep.heard_speech


def test_steady_noise_louder_than_the_first_estimate_is_reestimated():
    from app.endpointer import Endpointer
    ep = Endpointer(700)
    ep.push(b'\0' * 32 * 500)  # digital zeros: floor -100
    reason = None
    for chunk in frames(P['noise_only'].pcm, 3200):  # -55 dBFS steady noise: above the -60 abs floor
        reason = ep.push(chunk)
        if reason:
            break
    assert ep.reestimates == 1 and reason == 'no_speech' and not ep.heard_speech


def test_late_frames_after_an_error_or_discard_send_nothing(tmp_path):
    """After a no-speech error (the run is gone) or a discard, in-flight frames are ignored quietly."""
    async def go():
        engine = engine_for(tmp_path)
        sent = []

        async def send(frame):
            sent.append(frame)
        voice = VoiceConnection(engine, 1, send)
        try:
            await voice.start({'simulation': True, 'simulation_text': 'home', 'audio_format': FORMAT})
            await voice.discard()
            before = len(sent)
            for _ in range(3):
                await voice.feed(b'\0' * 3200)
            assert len(sent) == before and voice.metrics['late_frames'] == 3
        finally:
            await voice.close()
            engine.close()
    asyncio.run(go())
    result = run(tmp_path / 'b', 'noise_only', frames_after_stop=4)
    assert [f['type'] for f in result.frames].count('error') == 1  # only "No speech recognized"
