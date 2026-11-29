"""Explicit live wiring tested with local doubles; no recognition/API/device evidence."""
import asyncio
import pytest
from app.main import create_app
from app.orders import OrderEngine
from app.provision import provision_mock
from app.voice_connection import VoiceConnection
from app.voice_contracts import TranscriptEvent, VoiceError

class LiveParserDouble:
    simulation = False
    def __init__(self): self.calls = 0
    async def parse(self, transcript, customers):
        self.calls += 1
        assert transcript == 'Twelve gram to at Alex'
        return {'customer': {'customer_id': 1001, 'username': 'alex'}, 'amount_nano': 12000000000,
                'candidates': [], 'message': None}

class LiveSTTDouble:
    async def start(self, fmt, callback):
        self.callback = callback
        return self
    async def feed(self, pcm): pass
    async def finish(self):
        await self.callback(TranscriptEvent('Twelve gram to at Alex', True, True, False))
    async def close(self): pass
    metrics = {}

@pytest.mark.parametrize('simulation', [True, False])
def test_explicit_live_wiring_and_isolated_offline_mode(tmp_path, simulation):
    async def scenario():
        with OrderEngine(tmp_path / 'voice.db') as engine:
            provision_mock(engine)
            parser = LiveParserDouble()
            starts, frames = [], []
            def factory(text):
                starts.append(True)
                assert text is None
                return LiveSTTDouble()
            async def send(frame): frames.append(frame)
            connection = VoiceConnection(engine, 1, send, parser=parser, stt_factory=factory, verified_live_voice=True)
            await connection.start({'simulation': simulation})
            await connection.stop()
            await connection.task
            assert not any(frame['type'] == 'confirm' for frame in frames)
            result = next(frame for frame in frames if frame['type'] == 'voice_proposal')
            assert result['simulation'] is simulation
            assert result['amount_nano'] == '12000000000'
            assert len(starts) == parser.calls == (0 if simulation else 1)
            assert not engine.snapshot(1)['open_orders']
            await connection.close()
    asyncio.run(scenario())


def test_live_voice_gate_requires_explicit_dependencies():
    with pytest.raises(ValueError): create_app(verified_live_voice=True)


def test_voice_capability_does_not_relabel_mock_payments(tmp_path):
    from fastapi.testclient import TestClient
    from app.auth import Auth
    database = str(tmp_path / 'capability.db')
    with OrderEngine(database) as engine:
        provision_mock(engine)
        code = Auth(engine).issue_pairing_code()
    app = create_app(database_path=database, voice_parser=LiveParserDouble(),
                     voice_stt_factory=lambda _: LiveSTTDouble(), verified_live_voice=True)
    with TestClient(app) as client:
        token = client.post('/pair', json={'pairing_code': code}).json()['session_token']
        with client.websocket_connect('/ws') as ws:
            ws.send_json({'type': 'authenticate', 'token': token})
            state = ws.receive_json()
            assert state['simulation'] is True  # fabricated chain and Telegram
            assert state['voice']['live_configured'] is True
