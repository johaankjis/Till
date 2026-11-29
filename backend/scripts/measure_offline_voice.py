"""Reproducible offline voice instrumentation, NOT vendor recognition latency.
Run from root: backend/.venv/bin/python backend/scripts/measure_offline_voice.py
Uses in-process HTTP/WebSocket TestClient and temporary simulated state; no orders.
"""
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app.auth import Auth
from app.main import create_app
from app.orders import OrderEngine
from app.provision import provision_mock


def main(count=30):
    measurements = []
    with tempfile.TemporaryDirectory(prefix='till-voice-metrics-') as directory:
        database = str(Path(directory) / 'demo.db')
        with OrderEngine(database) as engine:
            provision_mock(engine)
            code = Auth(engine).issue_pairing_code()
        with TestClient(create_app(database_path=database, poll_interval=3600)) as client:
            token = client.post('/pair', json={'pairing_code': code}).json()['session_token']
            with client.websocket_connect('/ws') as ws:
                ws.send_json({'type': 'authenticate', 'token': token})
                ws.receive_json()
                for _ in range(count):
                    started = time.perf_counter()
                    ws.send_json({'type': 'listen_start', 'simulation': True,
                                  'simulation_text': 'Twelve gram to at Alex'})
                    while ws.receive_json()['type'] != 'listening':
                        pass
                    # Simulated PCM transport; no recognizer evaluates these samples.
                    ws.send_bytes(b'\x00\x04' * 320)
                    ws.send_json({'type': 'listen_stop'})
                    while True:
                        frame = ws.receive_json()
                        if frame['type'] == 'error':
                            raise RuntimeError('Offline voice benchmark failed')
                        if frame['type'] == 'voice_metrics':
                            break
                    measurements.append({**frame['metrics'], 'client_proposal_ms': (time.perf_counter()-started)*1000})
                assert not client.app.state.runtime.engine.snapshot(1)['open_orders']
    aggregate = {}
    for name in sorted(set.intersection(*(set(row) for row in measurements))):
        values = sorted(row[name] for row in measurements)
        aggregate[name] = {'p50_ms': round(statistics.median(values), 3),
                           'p95_ms': round(values[max(0, int(len(values)*0.95 + 0.999)-1)], 3)}
    implementation_commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).resolve().parents[2], text=True).strip()
    print(json.dumps({'implementation_commit': implementation_commit, 'simulation': True, 'valid_as_provider_performance': False,
                      'transport': 'in-process TestClient HTTP/WebSocket', 'samples': count,
                      'note': 'Scripted transcript and deterministic parser; not Deepgram or Claude latency',
                      'stages': aggregate}, indent=2))


if __name__ == '__main__':
    main()
