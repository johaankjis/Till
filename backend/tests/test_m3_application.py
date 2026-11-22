"""Authenticated voice -> explicit confirmation -> existing simulated payment flow."""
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
    result = receive_until(ws, lambda row: row['type'] in ('confirm', 'error'))
    return result


def test_simulated_voice_confirm_once_and_existing_payment(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        draft = proposal(ws)
        assert draft['type'] == 'confirm'
        assert draft['amount_nano'] == '12000000000' and draft['customer'] == 'alex'
        assert rt.engine.snapshot(1)['open_orders'] == []
        assert len(rt.transport.events) == 0
        ws.send_json({'type': 'confirm', 'draft_id': draft['draft_id']})
        state = receive_until(ws, lambda row: row['type'] == 'snapshot' and row['open_orders'])
        code = state['open_orders'][0]['code']
        ws.send_json({'type': 'confirm', 'draft_id': draft['draft_id']})
        again = receive_until(ws, lambda row: row['type'] == 'snapshot')
        assert len(again['open_orders']) == 1
        assert len(rt.transport.messages) == 1
        response = client.post('/demo/transactions', headers=headers(token), json={'code': code, 'amount_nano': '12000000000'})
        assert response.status_code == 200 and response.json()['order']['status'] == 'paid'
        paid = receive_until(ws, lambda row: row['type'] == 'snapshot' and row['today']['count'] == 1)
        assert paid['today']['total_nano'] == '12000000000'


@pytest.mark.parametrize('text', ['Twelve, no, fifteen gram to at Alex', '0.000000001 gram to at Alex'])
def test_correction_and_exact_decimal_proposals(demo, text):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        draft = proposal(ws, text)
        assert draft['type'] == 'confirm'
        assert draft['amount_nano'] == ('15000000000' if 'fifteen' in text else '1')
        assert not rt.engine.snapshot(1)['open_orders']


@pytest.mark.parametrize('text', ['Twelve, no, fifteen gram', 'Twelve dollars to at Alex',
                                'pay someone', '0 gram to at Alex', '21 gram to at Alex',
                                'twelve or fifteen gram to at Alex', '12 gram to at stranger'])
def test_ambiguous_invalid_or_unregistered_voice_never_creates_order(demo, text):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        result = proposal(ws, text)
        assert result['type'] == 'error'
        assert not rt.engine.snapshot(1)['open_orders'] and not rt.transport.messages
        ws.send_json({'type': 'confirm', 'draft_id': 'forged'})
        assert receive_until(ws, lambda row: row['type'] == 'error')
        assert not rt.engine.snapshot(1)['open_orders']


def test_disconnect_and_correction_discard_old_drafts(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        old = proposal(ws)
        newer = proposal(ws, 'Fifteen gram to at Alex')
        assert old['draft_id'] != newer['draft_id']
        ws.send_json({'type': 'confirm', 'draft_id': old['draft_id']})
        receive_until(ws, lambda row: row['type'] == 'error')
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        ws.send_json({'type': 'confirm', 'draft_id': newer['draft_id']})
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


def test_confirmation_revalidates_membership_and_username(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        draft = proposal(ws)
        rt.engine.upsert_customer(1, 1001, 1001, 'renamed')
        ws.send_json({'type': 'confirm', 'draft_id': draft['draft_id']})
        receive_until(ws, lambda row: row['type'] == 'error')
        assert not rt.engine.snapshot(1)['open_orders']


def test_pcm_silence_stops_after_speech_and_metrics_are_labelled(demo):
    client, rt, token, _ = demo
    with client.websocket_connect('/ws') as ws:
        authenticate(ws, token)
        listen(ws)
        ws.send_bytes(struct.pack('<h', 1200) * 320)
        ws.send_bytes(b'\0' * 48000)
        result = receive_until(ws, lambda row: row['type'] == 'confirm')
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
        result = receive_until(ws, lambda row: row['type'] == 'confirm')
        assert result['simulation'] is True
        # Even automatic stop is only a proposal; it never confirms for the seller.
        assert not rt.engine.snapshot(1)['open_orders']
        ws.send_bytes(b'\0\0')
        receive_until(ws, lambda row: row['type'] == 'error')
        ws.send_json({'type': 'confirm', 'draft_id': result['draft_id']})
        receive_until(ws, lambda row: row['type'] == 'error')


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
        frame = struct.pack('<h', 1200) * 32000
        for _ in range(16):
            ws.send_bytes(frame)
        for _ in range(20):
            error = ws.receive_json()
            if error['type'] == 'error':
                break
        assert error['type'] == 'error'
        assert error['stage'] == 'voice'
        assert not rt.engine.snapshot(1)['open_orders']
