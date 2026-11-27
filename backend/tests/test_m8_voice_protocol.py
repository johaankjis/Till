"""M8 protocol safety (docs/56 §3.1, docs/57): no voice frame sequence can create an order.

Voice yields ``voice_proposal`` frames only. ``confirm {draft_id}`` accepts only the draft stored
by ``prepare_charge`` on the same connection, so no voice id, proposal value or forged id can
reach ``OrderEngine.create_order``. Exercised over offline simulation and a mocked live
STT/parser pair (no network, no credentials).
"""
import random
import struct
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.endpointer import endpoint_config
from app.auth import Auth
from app.main import CAPABILITIES, create_app
from app.orders import ManualClock, OrderEngine
from app.provision import provision_mock
from app.voice_contracts import TranscriptEvent

FORMAT = {'encoding': 's16le', 'sample_rate': 16000, 'channels': 1, 'sample_width_bits': 16}
SPEECH = struct.pack('<h', 1200) * 320
SILENCE = b'\0' * 48000
UNKNOWN = {'type': 'error', 'message': 'Unknown or discarded draft'}


class LiveParserDouble:
    """Mocked live parser: always proposes a complete, valid charge (the worst case)."""
    simulation = False

    async def parse(self, transcript, customers):
        alex = next(c for c in customers if c['username'] == 'alex')
        return {'customer': dict(alex), 'amount_nano': 12_000_000_000, 'candidates': [], 'message': None}


class LiveSTTDouble:
    metrics = {}

    async def start(self, fmt, callback):
        self.callback = callback
        return self

    async def feed(self, pcm):
        pass

    async def finish(self):
        await self.callback(TranscriptEvent('charge alex twelve grams and send it, confirm', True, True, False))

    async def close(self):
        pass


@pytest.fixture(params=['offline', 'mocked-live'])
def kit(request, tmp_path):
    clock = ManualClock(datetime(2026, 11, 27, 8, tzinfo=timezone.utc))
    database = tmp_path / 'm8.db'
    with OrderEngine(database, clock=clock) as engine:
        provision_mock(engine)
        code = Auth(engine).issue_pairing_code()
    live = request.param == 'mocked-live'
    voice = ({'voice_parser': LiveParserDouble(), 'voice_stt_factory': lambda _: LiveSTTDouble(),
              'verified_live_voice': True} if live else {})
    app = create_app(database_path=str(database), clock=clock, poll_interval=3600, **voice)
    with TestClient(app) as client:
        token = client.post('/pair', json={'pairing_code': code}).json()['session_token']
        rt = app.state.runtime
        calls = []
        real = rt.engine.create_order

        def spy(*args, **kwargs):
            calls.append((args, kwargs))
            return real(*args, **kwargs)
        rt.engine.create_order = spy
        yield client, rt, token, live, calls


def orders(rt):
    with rt.engine.transaction() as conn:
        return conn.execute('SELECT code FROM orders').fetchall()


class Session:
    def __init__(self, ws):
        self.ws = ws
        self.frames = []

    def sync(self):
        """Send a read-only marker and collect every frame up to its reply."""
        self.ws.send_json({'type': 'list_orders'})
        while True:
            frame = self.ws.receive_json()
            self.frames.append(frame)
            if frame['type'] == 'orders_page':
                return frame

    def ids(self):
        found = set()
        for frame in self.frames:
            for key in ('voice_id', 'draft_id'):
                if isinstance(frame.get(key), str):
                    found.add(frame[key])
        return found


def step(ws, live, kind):
    if kind == 'listen_start':
        ws.send_json({'type': 'listen_start', 'simulation': not live, 'audio_format': FORMAT,
                      **({} if live else {'simulation_text': 'Twelve gram to at Alex, send it'})})
    elif kind == 'speech':
        ws.send_bytes(SPEECH)
    elif kind == 'silence':
        ws.send_bytes(SILENCE)
    elif kind in ('listen_stop', 'discard_draft'):
        ws.send_json({'type': kind})
    elif kind == 'confirm_forged':
        ws.send_json({'type': 'confirm', 'draft_id': 'forged-draft-id'})
    elif kind == 'confirm_fields':
        ws.send_json({'type': 'confirm', 'customer_id': 1001, 'amount_nano': '12000000000'})
    else:  # pragma: no cover
        raise AssertionError(kind)


STEPS = ['listen_start', 'speech', 'silence', 'listen_stop', 'discard_draft', 'confirm_forged', 'confirm_fields']


def test_capability_is_advertised(kit):
    client, rt, token, live, _ = kit
    with client.websocket_connect('/ws') as ws:
        ws.send_json({'type': 'authenticate', 'token': token})
        snapshot = ws.receive_json()
        assert 'voice_proposal' in snapshot['capabilities'] and 'voice_proposal' in CAPABILITIES
        # M8B (docs/61 C-1): the voice object also names the stack and the silence window.
        assert snapshot['voice'] == {'live_configured': live, 'stack': 'direct' if live else 'offline',
                                     'endpoint_ms': 1500, 'endpoint': endpoint_config(1500)}
        assert 'voice_navigate' in snapshot['capabilities'] and 'voice_navigate' in CAPABILITIES


def test_full_voice_cycle_yields_only_a_proposal(kit):
    client, rt, token, live, calls = kit
    with client.websocket_connect('/ws') as ws:
        ws.send_json({'type': 'authenticate', 'token': token})
        ws.receive_json()
        session = Session(ws)
        for kind in ('listen_start', 'speech', 'listen_stop'):
            step(ws, live, kind)
            session.sync()
        while not any(f['type'] in ('voice_proposal', 'error') for f in session.frames):
            session.sync()
        [proposal] = [f for f in session.frames if f['type'] == 'voice_proposal']
        assert proposal['customer'] == {'customer_id': 1001, 'username': 'alex'}
        assert proposal['amount_nano'] == '12000000000'
        assert proposal['simulation'] is (not live)
        assert set(proposal) == {'type', 'voice_id', 'transcript', 'customer', 'amount_nano', 'candidates',
                                 'message', 'simulation'}
        assert not any(f['type'] == 'confirm' for f in session.frames)
        # voice_metrics is sent after the proposal by the same finish task; drain it so it cannot
        # interleave with the confirm replies below (review finding: test-only race).
        while not any(f['type'] == 'voice_metrics' for f in session.frames):
            session.sync()
        for frame_id in session.ids() | {proposal['voice_id']}:
            ws.send_json({'type': 'confirm', 'draft_id': frame_id})
            assert ws.receive_json() == UNKNOWN
        assert calls == [] and orders(rt) == []


@pytest.mark.parametrize('seed', range(12))
def test_no_voice_frame_sequence_reaches_create_order(kit, seed):
    client, rt, token, live, calls = kit
    rng = random.Random(seed)
    with client.websocket_connect('/ws') as ws:
        ws.send_json({'type': 'authenticate', 'token': token})
        ws.receive_json()
        session = Session(ws)
        sequence = ['listen_start'] + [rng.choice(STEPS) for _ in range(10)] + ['listen_stop']
        for kind in sequence:
            step(ws, live, kind)
            page = session.sync()
            assert page['orders'] == []
        for _ in range(3):  # let any in-flight finish land
            session.sync()
        assert not any(f['type'] == 'confirm' for f in session.frames)
        # Every id any frame ever carried (voice ids included) is refused by confirm.
        for frame_id in sorted(session.ids()):
            ws.send_json({'type': 'confirm', 'draft_id': frame_id})
            assert ws.receive_json() == UNKNOWN
    assert calls == [] and orders(rt) == []


def test_confirm_without_prepare_is_rejected_for_any_id(kit):
    client, rt, token, live, calls = kit
    with client.websocket_connect('/ws') as ws:
        ws.send_json({'type': 'authenticate', 'token': token})
        ws.receive_json()
        for draft_id in ('', 'x', 'voice-id', 'ä' * 4, 'A' * 200):
            ws.send_json({'type': 'confirm', 'draft_id': draft_id})
            assert ws.receive_json() == UNKNOWN
        ws.send_json({'type': 'confirm', 'draft_id': None})
        assert ws.receive_json() == {'type': 'error', 'message': 'Unknown draft'}
        # A prepared draft still works, exactly once, on this connection only.
        ws.send_json({'type': 'prepare_charge', 'customer_id': 1001, 'amount_nano': '300000000'})
        card = ws.receive_json()
        assert card['type'] == 'confirm'
        with client.websocket_connect('/ws') as other:
            other.send_json({'type': 'authenticate', 'token': token})
            other.receive_json()
            other.send_json({'type': 'confirm', 'draft_id': card['draft_id']})
            assert other.receive_json() == UNKNOWN
        assert calls == []
        ws.send_json({'type': 'confirm', 'draft_id': card['draft_id']})
        while ws.receive_json()['type'] != 'snapshot':
            pass
        assert len(calls) == 1 and len(orders(rt)) == 1


def test_voice_between_prepare_and_confirm_discards_the_draft(kit):
    client, rt, token, live, calls = kit
    with client.websocket_connect('/ws') as ws:
        ws.send_json({'type': 'authenticate', 'token': token})
        ws.receive_json()
        ws.send_json({'type': 'prepare_charge', 'customer_id': 1001, 'amount_nano': '300000000'})
        card = ws.receive_json()
        session = Session(ws)
        for kind in ('listen_start', 'speech', 'listen_stop'):
            step(ws, live, kind)
            session.sync()
        ws.send_json({'type': 'confirm', 'draft_id': card['draft_id']})
        frame = ws.receive_json()
        while frame['type'] in ('voice_proposal', 'voice_metrics', 'transcript', 'processing', 'capture_stats'):
            frame = ws.receive_json()
        assert frame == UNKNOWN
    assert calls == [] and orders(rt) == []
