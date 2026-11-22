"""Do not turn an unfinished STT tail into a payment proposal."""
import asyncio
import pytest
from app.voice_contracts import AudioFormat, VoiceError
from test_stt_deepgram import FakeServerConnection, FakeTransport, make_adapter, results_message


def test_finalize_waits_until_final_callback_completes():
    async def scenario():
        release = asyncio.Event()
        entered = asyncio.Event()
        delivered = []
        async def callback(event):
            entered.set()
            await release.wait()
            delivered.append(event.text)
        session = await make_adapter(FakeTransport()).start(AudioFormat(), callback)
        task = asyncio.create_task(session.finish())
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        await task
        assert delivered == ['final words']
        await session.close()
    asyncio.run(scenario())


def test_regular_final_does_not_ack_trailing_correction_flush():
    async def scenario():
        conn = FakeServerConnection(auto_finalize=False)
        events = []
        async def callback(event):
            events.append(event.text)
        session = await make_adapter(FakeTransport(conn)).start(AudioFormat(), callback)
        task = asyncio.create_task(session.finish())
        await asyncio.sleep(0)
        conn.push(results_message('twelve gram to at Alex', final=True))
        with pytest.raises(VoiceError):
            await task
        await session.close()
    asyncio.run(scenario())
