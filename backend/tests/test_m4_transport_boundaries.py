"""Live transport boundaries checked with local servers/fixtures, no service calls."""
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch
import urllib.request
import pytest
from app import live_checks, telegram
from app.watcher import ToncenterClient, row_identity, MockChainClient


@pytest.mark.parametrize('timeout',[float('inf'),float('nan'),-1,0,True,31])
def test_live_http_timeouts_are_finite_and_bounded(timeout):
    with pytest.raises(ValueError):ToncenterClient(timeout=timeout)
    with pytest.raises(ValueError):telegram.TelegramHTTPTransport('fixture',timeout=timeout)


def test_redirect_does_not_follow_token_bearing_request():
    visits=[]
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            visits.append(self.path)
            self.send_response(302);self.send_header('Location','/must-not-follow');self.end_headers()
        def do_GET(self):
            visits.append(self.path)
            self.send_response(200);self.end_headers()
        def log_message(self,*args):pass
    server=HTTPServer(('127.0.0.1',0),Handler)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        request=urllib.request.Request(f'http://127.0.0.1:{server.server_port}/fixture-only',data=b'{}')
        with pytest.raises(telegram.TelegramError,match='redirect'):
            telegram._telegram_urlopen(request,timeout=1)
        assert visits==['/fixture-only']
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2)


def test_telegram_opener_explicitly_disables_environment_proxy():
    with patch('app.telegram.urllib.request.ProxyHandler',wraps=urllib.request.ProxyHandler) as proxy, \
            patch('app.telegram.urllib.request.build_opener') as build:
        telegram._telegram_urlopen(urllib.request.Request('https://api.telegram.org/fixture'),timeout=1)
        proxy.assert_called_once_with({})
        assert any(isinstance(handler,telegram._RejectRedirect) for handler in build.call_args.args)


def test_malformed_head_becomes_failed_finding_without_keyerror():
    class Client:
        def fetch_page(self,*args):return [{'account':'0:'+'2'*64}]
    result=live_checks.check_ton_account(Client(),'0:'+'2'*64)
    assert result['status']=='failed'
    assert result['details']['head'] is None
    with pytest.raises(ValueError,match='malformed'):row_identity({})


def test_check_timeout_rejected_before_secret_and_transport(capsys):
    with patch('app.live_checks._read_token_file') as read, patch.object(ToncenterClient,'fetch_page') as fetch:
        assert live_checks.main(['--check','telegram-account','--authorize-network',
                                 '--telegram-token-file','unused','--timeout','nan'])==1
        read.assert_not_called();fetch.assert_not_called()
    assert 'finite' in capsys.readouterr().out
