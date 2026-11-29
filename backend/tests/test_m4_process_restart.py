"""Real loopback Uvicorn processes; chain/Telegram remain explicit persistent mocks."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
from app.auth import Auth
from app.orders import OrderEngine
from app.provision import provision_mock


@contextmanager
def server(database):
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1',0))
        port=reservation.getsockname()[1]
    # Explicit public environment only; no discovery/passing of service credentials.
    environment={'PATH':str(Path(sys.executable).parent),'TILL_MODE':'mock','TON_NETWORK':'testnet',
                 'DATABASE_PATH':str(database),'PUBLIC_BASE_URL':f'http://127.0.0.1:{port}',
                 'ALLOWED_ORIGINS':'http://localhost:5173'}
    process=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1',
                              '--port',str(port),'--no-access-log','--log-level','error'],
                             cwd=Path(__file__).resolve().parents[1],env=environment,
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{port}',trust_env=False,timeout=2) as client:
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                if process.poll() is not None:
                    raise AssertionError('Local backend exited during startup')
                try:
                    if client.get('/health').status_code==200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(.05)
            else:
                raise AssertionError('Local backend startup timed out')
            yield client
    finally:
        process.terminate()
        try:process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill();process.wait(timeout=5)


def test_real_process_restart_preserves_underpayment_then_paid_and_session(tmp_path):
    database=tmp_path/'mock.db'
    with OrderEngine(database) as engine:
        provision_mock(engine)
        pairing=Auth(engine).issue_pairing_code()
        order=engine.create_order(1,1001,'alex',500_000_000,'restart-proof')
    with server(database) as client:
        paired=client.post('/pair',json={'pairing_code':pairing})
        assert paired.status_code==200
        token=paired.json()['session_token']
        headers={'Authorization':'Bearer '+token}
        assert client.post('/demo/transactions',headers=headers,
                           json={'code':order['code'],'amount_nano':'200000000'}).json()['order']['status']=='underpaid'
    with server(database) as client:
        assert client.get('/orders/'+order['code']).json()['received_nano']=='200000000'
        assert client.get('/seller/readiness',headers=headers).json()['ready']
        assert client.post('/demo/transactions',headers=headers,
                           json={'code':order['code'],'amount_nano':'300000000'}).json()['order']['status']=='paid'
    with server(database) as client:
        assert client.get('/orders/'+order['code']).json()['status']=='paid'
        assert client.get('/seller/today',headers=headers).json()['count']==1
    with OrderEngine(database) as engine:
        assert len(engine.list_payments(1))==2
        assert engine.get_checkpoint(1).tx_hash is not None
        assert engine.create_order(1,1001,'alex',500_000_000,'restart-proof')['code']==order['code']
