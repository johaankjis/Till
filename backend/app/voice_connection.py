"""Per-WebSocket bounded push-to-talk routing (M8): voice yields a form proposal, never a draft or order.

M8B (docs/61): a run ends with exactly one of ``voice_proposal``, ``voice_navigate`` or ``error``
(stage ``voice``); a result is followed by ``voice_metrics``. The silence window is configurable
(``endpoint_ms``, 400-1500, default 1500 as in M8; the Mac kit passes 700). Stale results (after a
discard, a new start or close) are never sent.
"""
import asyncio
import contextlib
import math
import secrets
import struct
import time

from .voice_contracts import (AudioFormat, VoiceError, MAX_AUDIO_BYTES,
                              MAX_AUDIO_FRAME_BYTES, MAX_TRANSCRIPT_CHARS, MAX_VOICE_SECONDS)

DEFAULT_ENDPOINT_MS = 1500  # M8's fixed silence window
MIN_ENDPOINT_MS, MAX_ENDPOINT_MS = 400, 1500
PCM_BYTES_PER_MS = 32  # 16 kHz s16le mono


def validate_endpoint_ms(value):
    if type(value) is not int or not MIN_ENDPOINT_MS <= value <= MAX_ENDPOINT_MS:
        raise ValueError('Voice endpoint must be an integer from 400 to 1500 ms')
    return value


class VoiceConnection:
    def __init__(self, engine, seller, send, *, parser=None, stt_factory=None, verified_live_voice=False,
                 endpoint_ms=DEFAULT_ENDPOINT_MS, stop_on_speech_final=False):
        from .charge_parser import OfflineChargeParser
        from .stt import OfflineSTTAdapter
        from .voice import VoiceSession
        self.engine, self.seller, self.send = engine, seller, send
        if type(verified_live_voice) is not bool:
            raise ValueError('Live voice verification gate must be explicit')
        if verified_live_voice and (parser is None or stt_factory is None or getattr(parser, 'simulation', True) is not False):
            raise ValueError('Live voice needs explicit STT and non-simulated parser configuration')
        self.verified_live_voice = verified_live_voice
        self.endpoint_ms = validate_endpoint_ms(endpoint_ms)
        if type(stop_on_speech_final) is not bool:
            raise ValueError('speech_final stop must be explicit')
        # Stack D only: also stop on the provider's endpoint (``speech_final``) after speech.
        self.stop_on_speech_final = stop_on_speech_final
        self.simulation = True
        self.parser = parser
        self._offline_parser = parser if getattr(parser, 'simulation', False) is True else OfflineChargeParser()
        self._voice_type = VoiceSession
        self._offline_stt = OfflineSTTAdapter
        self.stt_factory = stt_factory
        self.voice = VoiceSession(self._offline_parser, self.customers)
        self.session = None
        self.task = None
        self.timer = None
        self.voice_id = None
        self.generation = 0
        self.recording = False
        self.byte_count = 0
        self.silence_bytes = 0
        self.heard_speech = False
        self.started = None
        self.last_speech_ms = None
        self.metrics = {}
        self.closed = False

    def customers(self):
        with self.engine.transaction() as conn:
            return [dict(row) for row in conn.execute(
                'SELECT c.telegram_id AS customer_id, c.username FROM customers c '
                'JOIN seller_customers sc ON sc.customer_id=c.telegram_id '
                'WHERE sc.seller_id=? AND c.username IS NOT NULL ORDER BY c.telegram_id', (self.seller,))]

    async def discard(self):
        self.generation += 1
        self.recording = False
        for task in (self.timer, self.task):
            if task is not None and task is not asyncio.current_task():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self.task = self.timer = None
        session, self.session = self.session, None
        if session is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(session.close(), 2)
        self.voice.discard()
        self.voice_id = None

    async def close(self):
        self.closed = True
        await self.discard()

    async def error(self, message='Voice interrupted; repeat the charge'):
        vid = self.voice_id
        await self.discard()
        if not self.closed:
            await self.send({'type': 'error', 'stage': 'voice', 'voice_id': vid, 'message': message})

    async def start(self, data):
        await self.discard()
        # Native capture needs explicit application injection and verified device
        # format. No environment key discovery or implicit live-mode activation.
        simulation = data.get('simulation')
        if type(simulation) is not bool or (not simulation and not self.verified_live_voice):
            raise VoiceError('Live voice is not configured; select offline voice simulation')
        self.simulation = simulation
        text = data.get('simulation_text', 'Twelve gram to at Alex') if simulation else None
        if simulation and (not isinstance(text, str) or not text.strip() or len(text) > MAX_TRANSCRIPT_CHARS):
            raise VoiceError('Supply a simulated utterance of 1 to 500 characters')
        if not simulation and 'simulation_text' in data:
            raise VoiceError('Simulated text cannot be used as native speech')
        fmt_data = data.get('audio_format', {})
        if not isinstance(fmt_data, dict) or set(fmt_data) - {'encoding', 'sample_rate', 'channels', 'sample_width_bits'}:
            raise VoiceError('Unknown audio format')
        try:
            fmt = AudioFormat(**fmt_data).validate()
        except TypeError:
            raise VoiceError('Unknown audio format') from None
        self.voice_id = secrets.token_urlsafe(12)
        self.voice = self._voice_type(self._offline_parser if simulation else self.parser, self.customers)
        self.voice.start(self.voice_id)
        generation = self.generation
        self.started = time.perf_counter()
        self.metrics = {}
        self.byte_count = self.silence_bytes = 0
        self.heard_speech = False
        self.last_speech_ms = None

        async def on_event(event):
            if generation != self.generation or self.closed:
                return
            if event.simulation is not simulation:
                raise VoiceError('Transcript source does not match capture mode')
            elapsed = (time.perf_counter() - self.started) * 1000
            self.metrics.setdefault('first_transcript_ms', elapsed)
            if event.final:
                self.metrics['final_transcript_ms'] = elapsed
            await self.send(self.voice.accept(event))
            if (self.stop_on_speech_final and not simulation and event.final and event.speech_final
                    and event.text.strip() and self.heard_speech and self.recording
                    and generation == self.generation):
                self.metrics['speech_final_stop'] = 1
                await self.stop()

        adapter = self._offline_stt(text) if simulation else self._live_adapter()
        self.session = await asyncio.wait_for(adapter.start(fmt, on_event), 5)
        self.recording = True
        await self.send({'type': 'listening', 'voice_id': self.voice_id, 'simulation': simulation})

        async def deadline():
            await asyncio.sleep(MAX_VOICE_SECONDS)
            if generation == self.generation and self.recording:
                # A hard capture limit ends listening; the result is only a form proposal.
                await self.stop()
        self.timer = asyncio.create_task(deadline())

    def _live_adapter(self):
        # A factory that opts in (``wants_keyterms``) receives bounded recognition hints derived
        # from this seller's roster; one that opts in with ``wants_roster`` (stack C) receives the
        # roster usernames for its prompt. Plain factories keep the M3 ``factory(None)`` contract.
        kwargs = {}
        wants_keyterms = getattr(self.stt_factory, 'wants_keyterms', False) is True
        wants_roster = getattr(self.stt_factory, 'wants_roster', False) is True
        if wants_keyterms or wants_roster:
            names = [c['username'] for c in self.customers()]
            if wants_keyterms:
                from .stt import roster_keyterms
                kwargs['keyterms'] = roster_keyterms(names)
            if wants_roster:
                kwargs['roster'] = tuple(names)
        return self.stt_factory(None, **kwargs) if kwargs else self.stt_factory(None)

    async def feed(self, pcm):
        if not self.recording or self.session is None:
            raise VoiceError('Audio is only accepted while listening')
        if type(pcm) is not bytes or not pcm or len(pcm) % 2 or len(pcm) > MAX_AUDIO_FRAME_BYTES:
            raise VoiceError('Invalid PCM frame')
        self.byte_count += len(pcm)
        if self.byte_count > MAX_AUDIO_BYTES:
            raise VoiceError('Voice capture limit reached; repeat a shorter charge')
        await asyncio.wait_for(self.session.feed(pcm), 3)
        # PCM s16le, mono: 32000 bytes/sec. Silence timer measures audio duration,
        # separate from provider endpointing. Do not accumulate silence before speech.
        speech = any(abs(sample[0]) > 300 for sample in struct.iter_unpack('<h', pcm))
        if speech:
            self.heard_speech = True
            self.silence_bytes = 0
            self.last_speech_ms = (time.perf_counter() - self.started) * 1000
        elif self.heard_speech:
            self.silence_bytes += len(pcm)
        if self.silence_bytes >= self.endpoint_ms * PCM_BYTES_PER_MS and self.recording:
            await self.stop()

    async def stop(self):
        if not self.recording:
            if self.task is not None or self.voice.state == 'proposed':
                return  # duplicate stops must not reparse or replace a proposal
            raise VoiceError('No voice session is listening')
        self.recording = False
        if self.timer is not None and self.timer is not asyncio.current_task():
            self.timer.cancel()
        self.timer = None
        generation = self.generation
        session = self.session
        vid = self.voice_id
        stop_ms = (time.perf_counter() - self.started) * 1000
        self.metrics['capture_ms'] = stop_ms
        # No frame above the speech threshold (e.g. typed simulation): the stop stands in for it.
        last_speech_ms = self.last_speech_ms if self.last_speech_ms is not None else stop_ms
        await self.send({'type': 'processing', 'voice_id': vid})

        async def finish():
            try:
                stt_start = time.perf_counter()
                await asyncio.wait_for(session.finish(), 8)
                stt_ms = (time.perf_counter() - stt_start) * 1000
                # Stack C: the audio session carries the model's (untrusted) intent fields.
                preparsed = getattr(session, 'intent_output', None)
                stt_cost = getattr(session, 'charged_nano', 0)
                stt_cost = stt_cost if type(stt_cost) is int and stt_cost >= 0 else 0
                parse_start = time.perf_counter()
                if preparsed is not None:
                    frame = await asyncio.wait_for(self.voice.finish(preparsed), 8)
                else:
                    frame = await asyncio.wait_for(self.voice.finish(), 8)
                if generation != self.generation or self.closed:
                    return
                self.metrics['parse_ms'] = (time.perf_counter() - parse_start) * 1000
                for key, value in getattr(session, 'metrics', {}).items():
                    if isinstance(key, str) and type(value) in (int, float) and value >= 0:
                        self.metrics['stt_' + key] = value
                details = self.voice.metrics
                result_ms = (time.perf_counter() - self.started) * 1000
                self.metrics['proposal_ms'] = result_ms
                parser_cost = details.get('cost_nano', 0)
                parser_cost = parser_cost if type(parser_cost) is int and parser_cost >= 0 else 0
                self.metrics.update({
                    'last_speech_ms': last_speech_ms, 'stop_ms': stop_ms, 'stt_ms': stt_ms,
                    'intent_ms': details.get('intent_ms', 0), 'result_ms': result_ms,
                    'eos_to_result_ms': max(0.0, result_ms - last_speech_ms), 'path': details.get('path', 0),
                    'cost_usd_micro': math.ceil((stt_cost + parser_cost) / 1000)})
                await self.send(frame)
                await self.send({'type': 'voice_metrics', 'voice_id': vid, 'simulation': self.voice.simulation, 'metrics': dict(self.metrics)})
            except asyncio.CancelledError:
                raise
            except VoiceError as exc:
                # VoiceError text is seller-safe by contract (no provider body, key or path).
                if generation == self.generation and not self.closed:
                    await self.error(str(exc) or 'Could not resolve a charge; repeat the charge')
            except Exception:
                if generation == self.generation and not self.closed:
                    await self.error('Could not resolve a charge; repeat amount, GRAM and registered username')
            finally:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(session.close(), 2)
                if self.session is session:
                    self.session = None
        self.task = asyncio.create_task(finish())
