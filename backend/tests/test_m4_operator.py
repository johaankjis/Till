"""Operator gates tested without real credential files or external requests."""
import json
from unittest.mock import patch
import pytest
from app.config import AppConfig
from app.contracts import Checkpoint
from app.live import main, secret_file
from app.boundary import CaptureRefused, capture_boundary
from datetime import datetime, timezone
from app.orders import OrderEngine
from app.provision import provision_testnet
from app.watcher import MockChainClient, ToncenterClient
from app.payments import _encode_test_only

ACCOUNT='0:'+'3'*64  # fabricated, never funded


def mapping(tmp_path):
    return {'TILL_MODE':'testnet-demo','TON_NETWORK':'testnet','DATABASE_PATH':str(tmp_path/'testnet.db'),
            'PUBLIC_BASE_URL':'https://checkout.example.org','ALLOWED_ORIGINS':'https://app.example.org',
            'TILL_RECEIVER_ADDRESS':_encode_test_only(ACCOUNT),'TILL_RECEIVER_OWNED':'true','TILL_POLL_INTERVAL':'2'}


@pytest.mark.parametrize('command',['serve','provision'])
def test_authorization_gate_precedes_all_file_and_network_access(command,capsys):
    with patch('app.live.load_config') as config, patch('app.live.secret_file') as secret, \
            patch.object(ToncenterClient,'fetch_page') as fetch:
        assert main([command,'--config','not-a-real-file'])==2
        config.assert_not_called();secret.assert_not_called();fetch.assert_not_called()
    assert 'BLOCKED' in capsys.readouterr().err


def test_paid_voice_requires_separate_authorization_before_files():
    with patch('app.live.load_config') as config:
        assert main(['serve','--config','unused','--authorize-live-services','--enable-live-voice'])==2
        config.assert_not_called()


def test_diagnose_reads_public_config_only(tmp_path,capsys):
    path=tmp_path/'public.json';path.write_text(json.dumps(mapping(tmp_path)))
    with patch('app.live.secret_file') as secret, patch.object(ToncenterClient,'fetch_page') as fetch:
        assert main(['diagnose','--config',str(path)])==0
        secret.assert_not_called();fetch.assert_not_called()
    result=json.loads(capsys.readouterr().out)
    assert result['mode']=='testnet-demo' and not result['ready'] and not result['live_verified']
    assert 'telegram_not_configured' in [r['id'] for r in result['requirements']]
    assert ACCOUNT not in json.dumps(result)


def test_secret_file_rejects_world_readable_symlinks_and_fifo(tmp_path):
    path=tmp_path/'fixture.txt';path.write_text('fixture-only-not-a-real-key')
    path.chmod(0o644)
    with pytest.raises(ValueError,match='private regular file'):secret_file(path,'provider key')
    path.chmod(0o600)
    assert secret_file(path,'provider key')=='fixture-only-not-a-real-key'
    link=tmp_path/'link';link.symlink_to(path)
    with pytest.raises(ValueError):secret_file(link,'provider key')
    import os
    fifo=tmp_path/'pipe';os.mkfifo(fifo,0o600)
    with pytest.raises(ValueError):secret_file(fifo,'provider key')


def test_initial_head_capture_and_provision_never_reset_checkpoint(tmp_path):
    # M6D adaptation: the single-row capture_checkpoint was replaced by the complete,
    # audited capture (docs/39 §3); provisioning still never resets a checkpoint.
    config=AppConfig.from_env(mapping(tmp_path))
    chain=MockChainClient()
    clock=lambda:datetime(2026,11,25,tzinfo=timezone.utc)
    empty=capture_boundary(chain,ACCOUNT,clock=clock)
    assert empty.checkpoint==Checkpoint(None,None) and empty.kind=='empty_account'
    row=chain.append_payment(ACCOUNT,100,'generic-history',chain_time=1795420800)
    capture=capture_boundary(chain,ACCOUNT,clock=clock)
    assert capture.checkpoint.tx_lt==row['lt'] and capture.kind=='captured_head'
    with OrderEngine(config.database_path) as engine:
        provision_testnet(engine,config,capture)
        with pytest.raises(ValueError,match='already provisioned'):
            provision_testnet(engine,config,empty)
        with pytest.raises(ValueError,match='complete audited boundary capture'):
            provision_testnet(engine,config,Checkpoint(None,None))
        assert engine.get_checkpoint(1)==capture.checkpoint
        assert engine.list_payments(1)==[]  # historical boundary is not a payment allocation
    with patch.object(chain,'fetch_page',return_value=[dict(row,account='0:'+'4'*64)]):
        with pytest.raises(CaptureRefused,match='account'):capture_boundary(chain,ACCOUNT,clock=clock)


def test_existing_database_provision_refused_before_service_or_secret_access(tmp_path):
    path=tmp_path/'public.json';values=mapping(tmp_path);path.write_text(json.dumps(values))
    (tmp_path/'testnet.db').touch()
    with patch('app.live.secret_file') as secret, patch.object(ToncenterClient,'fetch_page') as fetch:
        assert main(['provision','--config',str(path),'--authorize-live-services'])==2
        secret.assert_not_called();fetch.assert_not_called()


@pytest.mark.parametrize('command',['set-webhook','webhook-info'])
def test_webhook_admin_gates_before_any_file_or_network(command):
    with patch('app.live.load_config') as config, patch('app.live.webhook_admin') as admin:
        assert main([command,'--config','unused'])==2
        if command=='set-webhook':
            assert main([command,'--config','unused','--authorize-live-services'])==2
        config.assert_not_called();admin.assert_not_called()


def test_webhook_setup_fixed_host_and_private_summary(tmp_path):
    from app.live import webhook_admin
    config=AppConfig.from_env(mapping(tmp_path))
    class Response:
        def __init__(self,data):self.data=data
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,bound):return json.dumps(self.data).encode()
    with patch('app.telegram._telegram_urlopen',return_value=Response({'ok':True,'result':True})) as send:
        result=webhook_admin(config,'fixture-token',secret='fixture-secret-value-not-live-123456')
        request=send.call_args.args[0]
        assert request.full_url=='https://api.telegram.org/botfixture-token/setWebhook'
        assert json.loads(request.data)['allowed_updates']==['message']
        assert result['status']=='configured' and 'fixture-secret' not in json.dumps(result)
    with patch('app.telegram._telegram_urlopen',return_value=Response({'ok':True,'result':{
        'url':config.public_base_url+'/telegram/webhook','pending_update_count':1,
        'last_error_message':'fixture-provider-detail-must-not-appear'}})):
        result=webhook_admin(config,'fixture-token')
        assert result['url_matches_config'] and result['has_delivery_error']
        assert 'fixture-provider' not in json.dumps(result)
