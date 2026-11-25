"""Actual app/SQLite integration with explicitly mocked external HTTP transports."""
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient

from app.auth import Auth
from app.config import AppConfig
from app.main import create_app
from app.orders import OrderEngine, ManualClock
from app.payments import _encode_test_only
from app.provision import provision_testnet, provision_mock
from app.telegram import TelegramHTTPTransport, MockTelegramTransport
from app.watcher import ToncenterClient, MockChainClient

RECEIVER = '0:' + '2' * 64  # fabricated test address, never funded
HOOK = 'fixture-webhook-secret-not-a-live-value-1234'
ORIGIN = 'https://companion.example.org'


def empty_capture(config, clock):
    """M6D: testnet provisioning needs a complete audited capture; this one is an empty account."""
    from app.boundary import capture_boundary
    from app.watcher import MockChainClient
    return capture_boundary(MockChainClient(), config.canonical_receiver, clock=clock)


def config_for(tmp_path):
    return AppConfig(mode='testnet-demo', database_path=str(tmp_path/'live.db'),
                     public_base_url='https://checkout.example.org', allowed_origins=(ORIGIN,),
                     receiver_address=_encode_test_only(RECEIVER), receiver_owned=True, poll_interval=3600)


@contextmanager
def live_client(config, clock, chain, telegram):
    # M6D-R2: every live poll also reads the account state (no network: served by the fixture chain).
    with patch.object(ToncenterClient, 'fetch_page', side_effect=chain.fetch_page), \
         patch.object(ToncenterClient, 'fetch_account_state', side_effect=chain.fetch_account_state), \
         patch.object(ToncenterClient, 'fetch_page_ascending', side_effect=chain.fetch_page_ascending), \
         patch.object(ToncenterClient, 'watcher_min_interval', 0.0), \
         patch.object(TelegramHTTPTransport, 'send_message', side_effect=telegram.send_message), \
         patch.object(TelegramHTTPTransport, 'edit_message', side_effect=telegram.edit_message):
        app = create_app(config=config, clock=clock, chain_client=ToncenterClient(),
                         telegram_transport=TelegramHTTPTransport('fixture-not-a-real-token'),
                         webhook_secret=HOOK, live_services_authorized=True)
        with TestClient(app) as client:
            yield client, app.state.runtime


def pair(client, rt):
    code = rt.auth.issue_pairing_code()
    return client.post('/pair', json={'pairing_code':code}).json()['session_token']


def receive(ws, kind):
    for _ in range(10):
        result=ws.receive_json()
        if result['type']==kind:
            return result
    raise AssertionError(kind)


def test_live_composition_confirm_matching_restart_and_mode_isolation(tmp_path):
    config=config_for(tmp_path)
    clock=ManualClock(datetime(2026,11,23,8,tzinfo=timezone.utc))
    chain, telegram=MockChainClient(), MockTelegramTransport()
    with OrderEngine(config.database_path, clock=clock) as engine:
        provision_testnet(engine, config, empty_capture(config, clock))  # M6D: audited empty_account boundary
    with live_client(config, clock, chain, telegram) as (client,rt):
        token=pair(client,rt)
        assert client.get('/health').json()['mode']=='testnet-demo'
        assert client.get('/seller/readiness').status_code==401
        readiness=client.get('/seller/readiness',headers={'Authorization':'Bearer '+token}).json()
        assert readiness['ready'] and readiness['simulation'] is False and readiness['live_verified'] is False
        assert client.post('/demo/transactions',json={}).status_code==404
        assert client.get('/demo/messages').status_code==404
        update={'message':{'text':'/start s_1','from':{'id':5001,'username':'tilldemo'},'chat':{'id':5001,'type':'private'}}}
        assert client.post('/telegram/webhook',json=update).status_code==403
        assert client.post('/telegram/webhook',headers={'X-Telegram-Bot-Api-Secret-Token':HOOK},json=update).status_code==200
        # Duplicate delivery is idempotent; no fabricated customer is seeded.
        client.post('/telegram/webhook',headers={'X-Telegram-Bot-Api-Secret-Token':HOOK},json=update)
        with client.websocket_connect('/ws',headers={'origin':ORIGIN}) as ws:
            ws.send_json({'type':'authenticate','token':token})
            initial=receive(ws,'snapshot')
            assert initial['simulation'] is False and initial['voice']['live_configured'] is False
            ws.send_json({'type':'prepare_charge'})
            draft=receive(ws,'confirm')
            assert draft['customer']=='tilldemo'
            assert not rt.engine.snapshot(1)['open_orders']
            ws.send_json({'type':'confirm','draft_id':draft['draft_id']})
            order=receive(ws,'snapshot')['open_orders'][0]
            assert rt.engine.get_order(order['code'])['customer_id']==5001
            code=order['code']
            page=client.get('/pay/'+code)
            assert 'SIMULATION' not in page.text and 'TESTNET' in page.text.upper()
            assert client.get('/orders/'+code).json()['simulation'] is False
            chain.append_payment(RECEIVER,200_000_000,code,chain_time=int(clock().timestamp()))
        # Cycle via fresh application startup below: real restart path.
    with live_client(config, clock, chain, telegram) as (client,rt):
        assert rt.engine.get_order(code)['status']=='underpaid'
        chain.append_payment(RECEIVER,300_000_000,code,chain_time=int(clock().timestamp()))
    with live_client(config, clock, chain, telegram) as (client,rt):
        assert rt.engine.get_order(code)['status']=='paid'
        assert len(rt.engine.list_payments(1))==2
        # Session survives process restart and reconnect hydrates paid state.
        with client.websocket_connect('/ws',headers={'origin':ORIGIN}) as ws:
            ws.send_json({'type':'authenticate','token':token})
            restored=receive(ws,'snapshot')
            assert restored['recent_terminal_orders'][0]['status']=='paid'
            ws.send_json({'type':'confirm','draft_id':draft['draft_id']})
            assert receive(ws,'snapshot')['today']['count']==1
    assert not list(tmp_path.glob('*.mock-*.json'))


def test_live_prerequisites_reject_before_network_or_mock_seller_start(tmp_path):
    config=config_for(tmp_path)
    with pytest.raises(ValueError,match='authorization'):
        create_app(config=config)
    with pytest.raises(ValueError,match='transports'):
        create_app(config=config,live_services_authorized=True)
    with OrderEngine(config.database_path) as engine:
        provision_mock(engine)
    with patch.object(ToncenterClient,'fetch_page') as fetch:
        with pytest.raises(ValueError,match='mock'):
            with TestClient(create_app(config=config,chain_client=ToncenterClient(),
                    telegram_transport=TelegramHTTPTransport('fixture'),webhook_secret=HOOK,
                    live_services_authorized=True)):
                pass
        fetch.assert_not_called()


def test_mock_refuses_live_payment_transports(tmp_path):
    with pytest.raises(ValueError,match='Mock payment mode'):
        create_app(database_path=str(tmp_path/'mock.db'),chain_client=ToncenterClient())
