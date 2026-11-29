"""M8B protocol (docs/61 C-1, C-2, C-5, C-6): voice_navigate, metrics, stacks A/C, stale results.

Everything runs through ``create_app`` and the websocket with mocked provider transports: no
network, no keys (throwaway strings), mock payments.
"""
import asyncio
import contextlib
import json
import struct
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import openrouter as orr
from app.auth import Auth
from app.main import CAPABILITIES, create_app
from app.orders import ManualClock, OrderEngine
from app.provision import provision_mock
from app.voice_connection import VoiceConnection
from app.voice_contracts import TranscriptEvent

FORMAT = {'encoding': 's16le', 'sample_rate': 16000, 'channels': 1, 'sample_width_bits': 16}
SPEECH = struct.pack('<h', 1500) * 1600  # 100 ms
KEY = 'sk-or-test-not-a-real-key-proto'
C6 = {'last_speech_ms', 'stop_ms', 'stt_ms', 'intent_ms', 'result_ms', 'eos_to_result_ms', 'path', 'cost_usd_micro'}
RESULTS = ('voice_proposal', 'voice_navigate', 'error')


class Router:
    """Fake OpenRouter: STT returns ``self.text``; chat returns ``self.intent`` (or audio output)."""

    def __init__(self, text='', intent=None, delays=()):
        self.text, self.intent, self.delays = text, intent, list(delays)
        self.calls, self.cancelled = [], 0

    async def __call__(self, url, headers, body, timeout):
        self.calls.append(url)
        assert KEY.encode() not in body and headers['Authorization'] == f'Bearer {KEY}'
        if self.delays:
            try:
                await asyncio.sleep(self.delays.pop(0))
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
        if url == orr.TRANSCRIPTIONS_URL:
            return 200, json.dumps({'text': self.text, 'usage': {'seconds': 0.2, 'cost': 0.0000144}}).encode()
        request = json.loads(body)
        output = dict(self.intent)
        if request['model'] == orr.GEMINI_AUDIO:
            output = {'transcript': self.text, **output}
        return 200, json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(output)}}],
                                'usage': {'prompt_tokens': 800, 'completion_tokens': 40, 'cost': 0.0001}}).encode()


def intent(**fields):
    base = {'intent': 'charge', 'target': None, 'amount_decimal': None, 'customer_username': None,
            'customer_candidates': [], 'asset': 'GRAM', 'message': None}
    base.update(fields)
    return base


def make_app(tmp_path, stack=None, router=None, endpoint_ms=700):
    clock = ManualClock(datetime(2026, 11, 27, 8, tzinfo=timezone.utc))
    tmp_path.mkdir(parents=True, exist_ok=True)
    database = tmp_path / 'm8b.db'
    with OrderEngine(database, clock=clock) as engine:
        provision_mock(engine)
        code = Auth(engine).issue_pairing_code()
    voice = {}
    if stack is not None:
        client = orr.OpenRouterClient(KEY, transport=router)
        if stack == 'or-gemini-audio':
            parser, factory = orr.AudioIntentOnlyParser(), orr.GeminiAudioFactory(client)
        else:
            parser = orr.OpenRouterIntentParser(client)
            factory = orr.OpenRouterSTTFactory(client, orr.NOVA3 if stack == 'or-nova3' else orr.PARAKEET)
        voice = {'voice_parser': parser, 'voice_stt_factory': factory, 'verified_live_voice': True,
                 'voice_stack': stack}
    app = create_app(database_path=str(database), clock=clock, poll_interval=3600, voice_endpoint_ms=endpoint_ms,
                     **voice)
    return app, code


class Conn:
    def __init__(self, ws):
        self.ws, self.frames = ws, []

    def sync(self):
        self.ws.send_json({'type': 'list_orders'})
        while True:
            frame = self.ws.receive_json()
            self.frames.append(frame)
            if frame['type'] == 'orders_page':
                return frame

    def until(self, predicate, rounds=200):
        for _ in range(rounds):
            if any(predicate(f) for f in self.frames):
                return [f for f in self.frames if predicate(f)]
            self.sync()
            time.sleep(0.01)
        raise AssertionError(f'frame not seen: {[f["type"] for f in self.frames]}')

    def of(self, kind):
        return [f for f in self.frames if f['type'] == kind]


def connect(client, code):
    token = client.post('/pair', json={'pairing_code': code}).json()['session_token']
    ws = client.websocket_connect('/ws')
    return token, ws


@contextlib.contextmanager
def opened(client, code):
    """Authenticated socket; always closed, so a failing assertion cannot block app shutdown."""
    token, ws = connect(client, code)
    with ws:
        ws.send_json({'type': 'authenticate', 'token': token})
        snapshot = ws.receive_json()
        yield ws, Conn(ws), snapshot


def simulate(conn, text):
    conn.ws.send_json({'type': 'listen_start', 'simulation': True, 'audio_format': FORMAT, 'simulation_text': text})
    conn.ws.send_json({'type': 'listen_stop'})
    [result] = conn.until(lambda f: f['type'] in RESULTS)
    if result['type'] != 'error':
        conn.until(lambda f: f['type'] == 'voice_metrics')
    return result


def speak(conn, silence_ms=700):
    conn.ws.send_json({'type': 'listen_start', 'simulation': False, 'audio_format': FORMAT})
    conn.until(lambda f: f['type'] == 'listening')
    for _ in range(5):
        conn.ws.send_bytes(SPEECH)
    conn.ws.send_bytes(b'\0' * (silence_ms * 32))


def test_capability_and_snapshot_voice_fields(tmp_path):
    endpoint = {'silence_ms': 700, 'no_speech_ms': 6000, 'max_ms': 30000, 'mode': 'rms-adaptive'}  # M8C
    for stack, expected in ((None, {'live_configured': False, 'stack': 'offline', 'endpoint_ms': 700,
                                    'endpoint': endpoint}),
                            ('or-nova3', {'live_configured': True, 'stack': 'or-nova3', 'endpoint_ms': 700,
                                          'endpoint': endpoint})):
        app, code = make_app(tmp_path / (stack or 'off'), stack, Router())
        with TestClient(app) as client:
            with opened(client, code) as (ws, conn, snapshot):
                assert snapshot['voice'] == expected
                assert snapshot['capabilities'][-4:] == ['voice_proposal', 'voice_navigate', 'assistant', 'merchants']  # M9
    assert 'voice_navigate' in CAPABILITIES


@pytest.mark.parametrize('text,target', [('show me pending payments', 'PENDING'), ("Today's sales", 'TODAY'),
                                         ('please go home', 'HOME'), ('open settings', 'STATUS')])
def test_offline_simulation_navigates_typed_phrases(tmp_path, text, target):
    app, code = make_app(tmp_path)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, _):
            frame = simulate(conn, text)
            assert frame == {'type': 'voice_navigate', 'voice_id': frame['voice_id'], 'transcript': text.strip(),
                             'target': target, 'simulation': True}
            [metrics] = conn.of('voice_metrics')
            assert metrics['voice_id'] == frame['voice_id'] and C6 <= set(metrics['metrics'])
            values = metrics['metrics']
            assert all(type(v) in (int, float) and v >= 0 for v in values.values())
            assert values['path'] == 0 and values['intent_ms'] == 0 and values['cost_usd_micro'] == 0
            assert values['last_speech_ms'] <= values['result_ms']
            assert abs(values['eos_to_result_ms'] - (values['result_ms'] - values['last_speech_ms'])) < 1e-6
            assert not conn.of('voice_proposal') and not conn.of('error')
            # The navigate id is not a draft.
            ws.send_json({'type': 'confirm', 'draft_id': frame['voice_id']})
            conn.until(lambda f: f.get('message') == 'Unknown or discarded draft')


@pytest.mark.parametrize('text', ['send it', 'cancel pending payments', 'confirm the pending payment',
                                  'refund the last payment', 'send today\'s sales', 'show me Bob\'s payment',
                                  'approve all pending payments', 'discard the queue'])
def test_action_phrasing_is_refused_never_navigation(tmp_path, text):
    app, code = make_app(tmp_path)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, _):
            frame = simulate(conn, text)
            assert frame['type'] == 'voice_proposal' and frame['customer'] is None and frame['amount_nano'] is None
            assert frame['candidates'] == [] and frame['message']
            assert not conn.of('voice_navigate')


def test_stack_a_local_navigation_skips_the_intent_model(tmp_path):
    router = Router(text='Take me to recent payments.')
    app, code = make_app(tmp_path, 'or-nova3', router)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, _):
            speak(conn)  # the 700 ms silence window ends listening
            [frame] = conn.until(lambda f: f['type'] in RESULTS)
            assert frame['type'] == 'voice_navigate' and frame['target'] == 'HISTORY' and frame['simulation'] is False
            assert router.calls == [orr.TRANSCRIPTIONS_URL]  # no chat request
            [metrics] = conn.until(lambda f: f['type'] == 'voice_metrics')
            values = metrics['metrics']
            assert values['path'] == 0 and values['intent_ms'] == 0 and values['cost_usd_micro'] == 15
            assert values['last_speech_ms'] <= values['stop_ms'] <= values['result_ms'] and values['stt_ms'] >= 0


def test_stack_a_charge_goes_through_the_intent_model(tmp_path):
    router = Router(text='charge alex two grams', intent=intent(amount_decimal='2', customer_username='alex'))
    app, code = make_app(tmp_path, 'or-nova3', router)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, _):
            speak(conn)
            [frame] = conn.until(lambda f: f['type'] in RESULTS)
            assert frame['type'] == 'voice_proposal' and frame['amount_nano'] == '2000000000'
            assert frame['customer'] == {'customer_id': 1001, 'username': 'alex'}
            assert router.calls == [orr.TRANSCRIPTIONS_URL, orr.CHAT_URL]
            [metrics] = conn.until(lambda f: f['type'] == 'voice_metrics')
            assert metrics['metrics']['path'] == 1 and metrics['metrics']['cost_usd_micro'] == 15 + 100
            assert metrics['metrics']['intent_ms'] > 0


def test_stack_a_hostile_navigation_and_unknown_target(tmp_path):
    router = Router(text='show five pending payments', intent=intent(intent='navigate', target='PENDING'))
    app, code = make_app(tmp_path, 'or-nova3', router)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, _):
            speak(conn)
            [frame] = conn.until(lambda f: f['type'] in RESULTS)
            assert frame['type'] == 'voice_proposal' and frame['customer'] is None and frame['message']
            router.text, router.intent = 'how am I doing', intent(intent='navigate', target='ORDERS')
            speak(conn)
            [error] = conn.until(lambda f: f['type'] == 'error')
            assert error == {'type': 'error', 'stage': 'voice', 'voice_id': error['voice_id'],
                             'message': 'Voice provider returned an invalid response'}
            assert not conn.of('voice_navigate')


@pytest.mark.parametrize('text,model,expected', [
    ('home', intent(intent='unclear'), ('voice_navigate', 'HOME')),  # matcher wins on C's transcript
    ('Alex zero point three', intent(amount_decimal='0.3', customer_username='alex'), ('voice_proposal', None)),
])
def test_stack_c_preparsed_intent(tmp_path, text, model, expected):
    router = Router(text=text, intent=model)
    app, code = make_app(tmp_path, 'or-gemini-audio', router)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, _):
            speak(conn)
            [frame] = conn.until(lambda f: f['type'] in RESULTS)
            assert frame['type'] == expected[0] and frame['transcript'] == text
            if expected[1]:
                assert frame['target'] == expected[1]
            else:
                assert frame['customer']['username'] == 'alex' and frame['amount_nano'] == '300000000'
            assert router.calls == [orr.CHAT_URL]
            [metrics] = conn.until(lambda f: f['type'] == 'voice_metrics')
            assert metrics['metrics']['path'] == 2 and metrics['metrics']['intent_ms'] == 0
            assert metrics['metrics']['cost_usd_micro'] == 100


@pytest.mark.parametrize('interrupt', ['discard_draft', 'listen_start', 'prepare_charge'])
def test_stale_results_are_never_sent(tmp_path, interrupt):
    router = Router(text='show me pending payments', delays=[0.4])
    app, code = make_app(tmp_path, 'or-nova3', router)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, _):
            speak(conn)
            [processing] = conn.until(lambda f: f['type'] == 'processing')
            old = processing['voice_id']
            if interrupt == 'listen_start':
                ws.send_json({'type': 'listen_start', 'simulation': False, 'audio_format': FORMAT})
            elif interrupt == 'prepare_charge':
                ws.send_json({'type': 'prepare_charge', 'customer_id': 1001, 'amount_nano': '300000000'})
            else:
                ws.send_json({'type': interrupt})
            time.sleep(0.7)
            conn.sync()
            conn.sync()
            assert not [f for f in conn.frames if f['type'] in RESULTS + ('voice_metrics',) and f.get('voice_id') == old]
            assert router.cancelled == 1


def test_close_during_processing_cancels_quietly(tmp_path):
    router = Router(text='home', delays=[5])
    app, code = make_app(tmp_path, 'or-nova3', router)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, _):
            speak(conn)
            conn.until(lambda f: f['type'] == 'processing')
        for _ in range(100):
            if router.cancelled:
                break
            time.sleep(0.02)
        assert router.cancelled == 1


def test_endpoint_window_is_configurable(tmp_path):
    router = Router(text='home')
    app, code = make_app(tmp_path, 'or-nova3', router, endpoint_ms=1000)
    with TestClient(app) as client:
        with opened(client, code) as (ws, conn, snapshot):
            assert snapshot['voice']['endpoint_ms'] == 1000
            speak(conn, silence_ms=900)
            conn.sync()
            time.sleep(0.1)
            conn.sync()
            assert not conn.of('processing')
            ws.send_bytes(b'\0' * (100 * 32))
            conn.until(lambda f: f['type'] == 'processing')
            conn.until(lambda f: f['type'] == 'voice_navigate')


def test_create_app_voice_configuration_is_validated(tmp_path):
    for kwargs in ({'voice_stack': 'or-nova3'}, {'voice_stack': 'whisper', 'verified_live_voice': True},
                   {'voice_endpoint_ms': 300}, {'voice_endpoint_ms': 1600}, {'voice_endpoint_ms': 700.0},
                   {'voice_stop_on_speech_final': True}):
        if kwargs.get('verified_live_voice'):
            kwargs = {**kwargs, 'voice_parser': orr.AudioIntentOnlyParser(), 'voice_stt_factory': lambda _: None}
        with pytest.raises(ValueError):
            create_app(database_path=str(tmp_path / 'x.db'), **kwargs)


class SpeechFinalSTT:
    """Emits a final ``speech_final`` result while audio is still being fed (Deepgram endpointing)."""
    metrics = {}

    async def start(self, fmt, callback):
        self.callback, self.fed = callback, 0
        return self

    async def feed(self, pcm):
        self.fed += 1
        if self.fed == 3:
            await self.callback(TranscriptEvent('show pending payments', True, True, False))

    async def finish(self):
        pass

    async def close(self):
        pass


class NeverParser:
    simulation = False

    async def parse(self, transcript, customers):  # pragma: no cover - navigation never parses
        raise AssertionError('navigation must not reach the parser')


def test_speech_final_no_longer_stops_capture(tmp_path):
    """M8C (docs/68 C-3): the backend endpointer is the only automatic stop; a provider's
    ``speech_final`` ends nothing, whatever ``stop_on_speech_final`` says."""
    sent = []

    async def send(frame):
        sent.append(frame)

    class Engine:
        def transaction(self):
            class Tx:
                def __enter__(self_):
                    class Conn_:
                        def execute(self__, *a):
                            return [{'customer_id': 1001, 'username': 'alex'}]
                    return Conn_()

                def __exit__(self_, *a):
                    return False
            return Tx()

    async def go(stop_on_speech_final):
        sent.clear()
        voice = VoiceConnection(Engine(), 1, send, parser=NeverParser(), stt_factory=lambda _: SpeechFinalSTT(),
                                verified_live_voice=True, endpoint_ms=1500, stop_on_speech_final=stop_on_speech_final)
        await voice.start({'simulation': False, 'audio_format': FORMAT})
        for _ in range(4):
            try:
                await voice.feed(SPEECH)
            except Exception:
                break
        if voice.task is not None:
            await voice.task
        await voice.close()
        return [f['type'] for f in sent]
    assert 'processing' not in asyncio.run(go(True))
    assert 'processing' not in asyncio.run(go(False))
