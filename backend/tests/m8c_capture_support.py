"""M8C capture harness (docs/68): replay a synthetic profile through ``VoiceConnection`` exactly as
``app.main``'s websocket loop drives it (binary frame -> ``feed``; any exception -> ``voice.error``).

Stack B (OpenRouter Parakeet + text intent) over a fake transport: no network, no key.
"""
import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app import openrouter as orr
from app.capture_profiles import frames
from app.orders import ManualClock, OrderEngine
from app.provision import provision_mock
from app.voice_connection import VoiceConnection

FORMAT = {'encoding': 's16le', 'sample_rate': 16000, 'channels': 1, 'sample_width_bits': 16}
KEY = 'sk-or-test-not-a-real-key-capture'
INTENT = {'intent': 'charge', 'target': None, 'amount_decimal': '3', 'customer_username': 'alex',
          'customer_candidates': [], 'asset': 'GRAM', 'message': None}


class FakeRouter:
    def __init__(self, text='charge alex three grams', stt_delay=0.0):
        self.text, self.stt_delay = text, stt_delay
        self.uploads, self.chats = 0, 0

    async def __call__(self, url, headers, body, timeout):
        assert KEY.encode() not in body
        if url == orr.TRANSCRIPTIONS_URL:
            self.uploads += 1
            if self.stt_delay:
                await asyncio.sleep(self.stt_delay)
            return 200, json.dumps({'text': self.text, 'usage': {'seconds': 1, 'cost': 0.00001}}).encode()
        self.chats += 1
        request = json.loads(body)
        schema = request['response_format']['json_schema']['schema']
        output = {k: INTENT.get(k) for k in schema['properties']}
        output.update({k: v for k, v in INTENT.items() if k in output})
        for key in ('customer_candidates',):
            if key in output and output[key] is None:
                output[key] = []
        if 'refers_to_previous' in output:
            output['refers_to_previous'] = False
        if 'spoken_customer' in output:
            output['spoken_customer'] = 'alex'
        return 200, json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(output)}}],
                                'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'cost': 0.00001}}).encode()


@dataclass
class Run:
    frames: list = field(default_factory=list)
    stopped_at_ms: int | None = None  # audio fed when the server stopped capture by itself
    fed_ms: int = 0
    uploads: int = 0
    still_listening: bool = False

    def types(self):
        return [f['type'] for f in self.frames]

    def result(self):
        results = [f for f in self.frames if f['type'] in ('voice_proposal', 'voice_navigate', 'error',
                                                            'assistant_answer', 'assistant_clarify')]
        return results[-1] if results else None

    def stats(self):
        found = [f for f in self.frames if f['type'] == 'capture_stats']
        return found[-1]['stats'] if found else None


def engine_for(tmp_path):
    clock = ManualClock(datetime(2026, 11, 27, 8, tzinfo=timezone.utc))
    tmp_path.mkdir(parents=True, exist_ok=True)
    engine = OrderEngine(tmp_path / "capture.db", clock=clock)
    provision_mock(engine)
    return engine


async def replay(tmp_path, pcm, *, endpoint_ms=700, manual_stop_ms=None, frames_after_stop=0, pad_to_ms=None,
                 router=None, frame_bytes=3200, connection_kwargs=None):
    """Feed ``pcm`` in SDK-sized frames. ``manual_stop_ms``: send ``listen_stop`` once that much audio was fed.
    ``frames_after_stop``: frames still in flight after a stop (the client had not seen ``processing``).
    ``pad_to_ms``: keep repeating the last second until this much audio (to show a run reaches the maximum)."""
    engine = engine_for(tmp_path)
    router = router or FakeRouter()
    client = orr.OpenRouterClient(KEY, transport=router)
    sent = []

    async def send(frame):
        sent.append(frame)
    voice = VoiceConnection(engine, 1, send, parser=orr.OpenRouterIntentParser(client),
                            stt_factory=orr.OpenRouterSTTFactory(client, orr.PARAKEET), verified_live_voice=True,
                            endpoint_ms=endpoint_ms, **(connection_kwargs or {}))
    run = Run(frames=sent)
    try:
        await voice.start({'simulation': False, 'audio_format': FORMAT})
        chunks = frames(pcm, frame_bytes)
        if pad_to_ms is not None:
            last = frames(pcm[-32000:], frame_bytes)
            while sum(len(c) for c in chunks) < pad_to_ms * 32:
                chunks.extend(last)
        stopped = False
        for chunk in chunks:
            if stopped:
                if frames_after_stop <= 0:
                    break
                frames_after_stop -= 1
            elif manual_stop_ms is not None and run.fed_ms >= manual_stop_ms:
                await voice.stop()
                stopped = True
                if frames_after_stop <= 0:
                    break
                frames_after_stop -= 1
            try:  # app.main: any feed failure ends the run with this error
                await voice.feed(chunk)
            except Exception:
                await voice.error('Audio interrupted; repeat the charge')
                break
            if not stopped:
                run.fed_ms += len(chunk) // 32
            if not stopped and not voice.recording and voice.voice_id is not None:
                run.stopped_at_ms = run.fed_ms
                stopped = True
        if manual_stop_ms is not None and not stopped and voice.recording:
            await voice.stop()
        run.still_listening = voice.recording
        if voice.task is not None:
            try:
                await voice.task
            except asyncio.CancelledError:
                pass
        await asyncio.sleep(0)
    finally:
        await voice.close()
        engine.close()
    run.uploads = router.uploads
    return run
