"""Authenticated voice -> form proposal only; orders only via prepare_charge + explicit confirm (M8)."""
import asyncio
import struct

import pytest

from test_application import demo, authenticate, receive_until, headers, prepare, confirm

FORMAT = {'encoding': 's16le', 'sample_rate': 16000, 'channels': 1, 'sample_width_bits': 16}


def listen(ws, text='Twelve gram to at Alex'):
    ws.send_json({'type': 'listen_start', 'simulation': True, 'simulation_text': text, 'audio_format': FORMAT})
    return receive_until(ws, lambda row: row['type'] == 'listening')


def proposal(ws, text='Twelve gram to at Alex'):
    listening = listen(ws, text)
    # Candidate 20ms PCM, explicitly simulated. It tests transport, not recognition.
    ws.send_bytes(struct.pack('<h', 1200) * 320)
    partial = receive_until(ws, lambda row: row['type'] == 'transcript')
    assert partial['voice_id'] == listening['voice_id'] and partial['simulation']
    ws.send_json({'type': 'listen_stop'})
    result = receive_until(ws, lambda row: row['type'] in ('voice_proposal', 'confirm', 'error'))
    assert result['type'] != 'confirm'  # M8: voice never yields a confirm card
    return result


def fields(result):
    return result['customer'], result['amount_nano'], result['candidates']


ALEX = {'customer_id': 1001, 'username': 'alex'}
UNKNOWN = {'type': 'error', 'message': 'Unknown or discarded draft'}


def test_simulated_voice_proposal_then_prepare_confirm_and_existing_payment(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        result = proposal(ws)
        assert result['type'] == 'voice_proposal'
        assert fields(result) == (ALEX, '12000000000', []) and result['message'] is None
        assert result['transcript'] == 'Twelve gram to at Alex' and result['simulation'] is True
        assert 'draft_id' not in result
        assert rt.engine.snapshot(1)['open_orders'] == [] and len(rt.transport.events) == 0
        # The voice id is not a draft: confirm cannot use it.
        ws.send_json({'type': 'confirm', 'draft_id': result['voice_id']})
        assert receive_until(ws, lambda row: row['type'] == 'error') == UNKNOWN
        assert rt.engine.snapshot(1)['open_orders'] == []
        # The client fills the form and takes the reviewed M7C path.
        ws.send_json({'type': 'prepare_charge', 'customer_id': result['customer']['customer_id'],
                      'amount_nano': result['amount_nano']})
        card = receive_until(ws, lambda row: row['type'] == 'confirm')
        assert (card['customer'], card['amount_nano']) == ('alex', '12000000000')
        assert rt.engine.snapshot(1)['open_orders'] == []
        ws.send_json({'type': 'confirm', 'draft_id': card['draft_id']})
        state = receive_until(ws, lambda row: row['type'] == 'snapshot' and row['open_orders'])
        code = state['open_orders'][0]['code']
        ws.send_json({'type': 'confirm', 'draft_id': card['draft_id']})
        again = receive_until(ws, lambda row: row['type'] == 'snapshot')
        assert len(again['open_orders']) == 1
        assert len(rt.transport.messages) == 1
        response = client.post('/demo/transactions', headers=headers(token), json={'code': code, 'amount_nano': '12000000000'})
        assert response.status_code == 200 and response.json()['order']['status'] == 'paid'
        paid = receive_until(ws, lambda row: row['type'] == 'snapshot' and row['today']['count'] == 1)
        assert paid['today']['total_nano'] == '12000000000'


@pytest.mark.parametrize('text,expected', [
    ('Twelve, no, fifteen gram to at Alex', (ALEX, '15000000000', [])),
    ('0.000000001 gram to at Alex', (ALEX, '1', [])),
    ('Twelve, no, fifteen gram', (None, '15000000000', [])),
    ('to @alex', (ALEX, None, [])),
])
def test_correction_exact_decimal_and_partial_proposals(demo, text, expected):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        result = proposal(ws, text)
        assert result['type'] == 'voice_proposal' and fields(result) == expected
        assert (result['message'] is None) == (None not in expected[:2])
        assert not rt.engine.snapshot(1)['open_orders']


@pytest.mark.parametrize('text', ['Twelve dollars to at Alex', 'pay someone', '0 gram to at Alex',
                                  '21 gram to at Alex', 'twelve or fifteen gram to at Alex',
                                  '12 gram to at stranger', 'cancel the last order', 'total today'])
def test_unusable_voice_is_a_null_proposal_and_never_creates_order(demo, text):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        result = proposal(ws, text)
        assert result['type'] == 'voice_proposal'
        assert fields(result) == (None, None, []) and result['message']
        assert not rt.engine.snapshot(1)['open_orders'] and not rt.transport.messages
        for forged in ('forged', result['voice_id']):
            ws.send_json({'type': 'confirm', 'draft_id': forged})
            assert receive_until(ws, lambda row: row['type'] == 'error') == UNKNOWN
        assert not rt.engine.snapshot(1)['open_orders']


def test_reconnect_and_new_listens_leave_nothing_confirmable(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        old = proposal(ws)
        newer = proposal(ws, 'Fifteen gram to at Alex')
        assert old['voice_id'] != newer['voice_id']
        ws.send_json({'type': 'confirm', 'draft_id': old['voice_id']})
        receive_until(ws, lambda row: row['type'] == 'error')
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        ws.send_json({'type': 'confirm', 'draft_id': newer['voice_id']})
        receive_until(ws, lambda row: row['type'] == 'error')
        assert not rt.engine.snapshot(1)['open_orders']
        # The original M2 fallback still works after interrupted voice.
        order = confirm(ws, prepare(ws))
        assert order['amount_nano'] == '500000000'


def test_audio_format_limits_and_native_refusal(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        ws.send_bytes(b'\0\0')
        receive_until(ws, lambda row: row['type'] == 'error')
        ws.send_json({'type': 'listen_start', 'simulation': False})
        receive_until(ws, lambda row: row['type'] == 'error')
        ws.send_json({'type': 'listen_start', 'simulation': True, 'audio_format': dict(FORMAT, sample_rate=48000)})
        receive_until(ws, lambda row: row['type'] == 'error')
        for frame in [b'', b'x', b'\0' * 64002]:
            listen(ws)
            ws.send_bytes(frame)
            receive_until(ws, lambda row: row['type'] == 'error')
        assert not rt.engine.snapshot(1)['open_orders']


def test_proposal_customer_is_revalidated_by_prepare(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        result = proposal(ws)
        rt.engine.upsert_customer(1, 1001, 1001, 'renamed')
        ws.send_json({'type': 'prepare_charge', 'customer_id': result['customer']['customer_id'],
                      'amount_nano': result['amount_nano']})
        card = receive_until(ws, lambda row: row['type'] == 'confirm')
        assert card['customer'] == 'renamed'  # the server roster, not the proposal, names the customer
        ws.send_json({'type': 'prepare_charge', 'customer_id': 4242, 'amount_nano': result['amount_nano']})
        assert receive_until(ws, lambda row: row['type'] == 'error')['message'] == 'Invalid customer'
        assert not rt.engine.snapshot(1)['open_orders']


def test_pcm_silence_stops_after_speech_and_metrics_are_labelled(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        listen(ws)
        # M8C endpointer: at least 200 ms of speech arms the silence rule (1500 ms window here).
        ws.send_bytes(struct.pack('<h', 1200) * 4800)
        ws.send_bytes(b'\0' * 48000)
        result = receive_until(ws, lambda row: row['type'] == 'voice_proposal')
        assert result['amount_nano'] == '12000000000'
        metrics = receive_until(ws, lambda row: row['type'] == 'voice_metrics')
        assert metrics['simulation'] is True
        assert metrics['metrics']['proposal_ms'] >= 0
        assert all(type(value) in (int, float) for value in metrics['metrics'].values())
        assert not rt.engine.snapshot(1)['open_orders']


def test_disconnect_cancels_inflight_parse_without_order(demo, monkeypatch):
    import threading
    from app.charge_parser import OfflineChargeParser
    started, cancelled = threading.Event(), threading.Event()

    async def blocked(self, transcript, customers):
        started.set()
        try:
            await asyncio.sleep(3600)
        finally:
            cancelled.set()

    monkeypatch.setattr(OfflineChargeParser, 'parse', blocked)
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        listen(ws)
        ws.send_json({'type': 'listen_stop'})
        receive_until(ws, lambda row: row['type'] == 'processing')
        assert started.wait(2)
    assert cancelled.wait(2)
    assert not rt.engine.snapshot(1)['open_orders'] and not rt.transport.messages


def test_voice_hard_deadline_stops_capture(demo, monkeypatch):
    import app.voice_connection as routing
    monkeypatch.setattr(routing, 'MAX_VOICE_SECONDS', 0.05)
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        listen(ws)
        result = receive_until(ws, lambda row: row['type'] == 'voice_proposal')
        assert result['simulation'] is True
        # Even automatic stop is only a form proposal; it never confirms for the seller.
        assert not rt.engine.snapshot(1)['open_orders']
        # M8C (E-7): a frame of the finished run that was still in flight is ignored, never accepted.
        ws.send_bytes(b'\0\0')
        ws.send_json({'type': 'confirm', 'draft_id': result['voice_id']})
        assert receive_until(ws, lambda row: row['type'] == 'error') == UNKNOWN


def test_discard_while_listening_and_total_audio_bound(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        listen(ws)
        ws.send_json({'type': 'discard_draft'})
        receive_until(ws, lambda row: row['type'] == 'snapshot')
        ws.send_json({'type': 'listen_stop'})
        receive_until(ws, lambda row: row['type'] == 'error')
        listen(ws)
        # Speech-like: 200 ms tone, 100 ms quiet (dips keep it speech; never 1.5 s of silence).
        frame = (struct.pack('<h', 1200) * 3200 + b'\0' * 3200) * 6 + struct.pack('<h', 1200) * 3200 + b'\0' * 1600
        frame = frame[:64000]
        for _ in range(16):
            ws.send_bytes(frame)
        # M8C: the 30 s / 960,000-byte bound ends capture (stop_reason max_duration); the 16th frame,
        # beyond the bound, is never accepted. The result is still only a form proposal.
        seen = []
        while not seen or seen[-1]['type'] != 'capture_stats':
            seen.append(ws.receive_json())
            assert len(seen) < 40
        assert 'processing' in [f['type'] for f in seen] and 'voice_proposal' in [f['type'] for f in seen]
        stats = seen[-1]['stats']
        assert stats['bytes'] == 960000 and stats['stop_reason'] == 3
        assert not rt.engine.snapshot(1)['open_orders']
