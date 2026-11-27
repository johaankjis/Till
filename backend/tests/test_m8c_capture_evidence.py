"""M8C E-1..E-5 (docs/67 §1) reproduced offline on synthetic profiles (docs/68 §1).

This file first ran against the M8B code (``75bdb74``) and asserted the symptoms; the results are
recorded in docs/68 §1. The backend reproductions now assert the fixed behaviour.
"""
import asyncio

import pytest

from app.capture_profiles import legacy_peak_frames, profiles
from m8c_capture_support import replay

P = profiles()


def run(tmp_path, name, **kw):
    return asyncio.run(replay(tmp_path, P[name].pcm, **kw))


# ----------------------------------------------------------------- E-1: fixed single-sample peak rule

def test_e1_legacy_peak_rule_on_profiles():
    """The M8 rule (any |sample| > 300 in a 100 ms frame) on the profiles."""
    assert legacy_peak_frames(P['quiet_mic'].pcm) == 0  # quiet mic: nothing is ever speech
    noisy = P['noisy_room']
    assert legacy_peak_frames(noisy.pcm) == len(noisy.pcm) // 3200 + (len(noisy.pcm) % 3200 > 0)  # all speech


def test_e1_quiet_mic_never_stops_by_itself_legacy(tmp_path):
    result = run(tmp_path, 'quiet_mic', pad_to_ms=31_000)
    assert result.stopped_at_ms is None and result.fed_ms >= 29_900  # silence never arms: runs to the limit
    assert result.result()['type'] == 'error'  # the byte cap: app.main shows "Audio interrupted"


def test_e1_noisy_room_never_stops_by_itself_legacy(tmp_path):
    result = run(tmp_path, 'noisy_room', pad_to_ms=31_000)
    assert result.stopped_at_ms is None and result.fed_ms >= 29_900  # the silence counter never runs
    assert result.result()['type'] == 'error'


# ----------------------------------------------------------------- E-2: peak upload gate

def test_e2_manual_stop_with_soft_speech_says_no_speech_legacy(tmp_path):
    result = run(tmp_path, 'quiet_mic', manual_stop_ms=3000)
    assert result.uploads == 0  # never uploaded: no sample above 300
    assert result.result() == {'type': 'error', 'stage': 'voice', 'voice_id': result.result()['voice_id'],
                               'message': 'No speech recognized'}


# ----------------------------------------------------------------- E-5 (backend half) / E-7

def test_clean_speech_stops_after_the_backend_window_legacy(tmp_path):
    result = run(tmp_path, 'clean_then_silence')
    end = P['clean_then_silence'].speech_end_ms
    assert result.stopped_at_ms is not None and end + 700 <= result.stopped_at_ms <= end + 900
    assert result.result()['type'] == 'voice_proposal'


def test_e7_a_frame_in_flight_after_the_server_stop_kills_the_run_legacy(tmp_path):
    """New finding (docs/68 E-7): frames still in flight when the server stops on silence reach ``feed``
    after ``recording`` is False; ``app.main`` turns that into ``voice.error``, which discards the run."""
    from m8c_capture_support import FakeRouter
    result = run(tmp_path, 'clean_then_silence', frames_after_stop=1, router=FakeRouter(stt_delay=0.05))
    assert result.result()['message'] == 'Audio interrupted; repeat the charge'
    assert 'voice_proposal' not in result.types()


@pytest.mark.parametrize('name', ['manual_stop_mid_word'])
def test_e4_backend_manual_stop_mid_word_legacy(tmp_path, name):
    """Soft short utterance stopped by tap: the peak gate decides whether anything is uploaded."""
    result = run(tmp_path, name, manual_stop_ms=700)
    assert result.uploads == 0 and result.result()['message'] == 'No speech recognized'
