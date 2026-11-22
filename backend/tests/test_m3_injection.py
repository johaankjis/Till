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
        return {'amount_nano': 12000000000, 'customer_id': 1001, 'customer_username': 'alex'}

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
            result = next(frame for frame in frames if frame['type'] == 'confirm')
            assert result['simulation'] is simulation
            assert result['amount_nano'] == '12000000000'
            assert len(starts) == parser.calls == (0 if simulation else 1)
            assert not engine.snapshot(1)['open_orders']
            await connection.close()
    asyncio.run(scenario())


def test_live_voice_gate_requires_explicit_dependencies():
    with pytest.raises(ValueError): create_app(verified_live_voice=True)
