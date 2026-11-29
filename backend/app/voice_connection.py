"""Per-WebSocket bounded push-to-talk routing (M8): voice yields a form proposal, never a draft or order.

M8B (docs/61): a run ends with exactly one of ``voice_proposal``, ``voice_navigate`` or ``error``
(stage ``voice``); a result is followed by ``voice_metrics``. Stale results (after a discard, a new
start or close) are never sent.

M8C (docs/67, docs/68):

* The backend :class:`app.endpointer.Endpointer` is the ONLY automatic stop (silence after speech,
  no speech, maximum duration; the byte cap stops too). ``processing`` is sent the moment it, a tap
  or the deadline stops capture. ``endpoint_ms`` is its silence window (400-1500).
* Batch STT uploads when the endpointer heard any speech, or the seller tapped Stop after at least
  300 ms of audio (no fixed peak threshold, E-2).
* Frames that arrive after the server stopped a run (in flight while ``processing`` travelled to
  the client) are counted and ignored; before M8C they ended the run with "Audio interrupted" (E-7).
* Every run that produced a result or an error is followed by ``capture_stats`` (then
  ``voice_metrics`` after a result). ``capture_debug_dir`` writes the same stats as a mode-0600 JSON
  file per session (and, with ``capture_wav``, the session WAV). Off by default, never sent anywhere.
* ``listen_start`` with ``assistant: true`` (and an optional ``context``) runs Ask Till: the result
  may also be ``assistant_answer`` or ``assistant_clarify``. Without it, behaviour is M8B.
"""
import asyncio
import contextlib
import json
import math
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from .assistant_contracts import (CAPTURE_STAT_NAMES, FRAME_CAPTURE_STATS, MANUAL_STOP_MIN_AUDIO_MS,
                                  MAX_SILENCE_MS, MIN_SILENCE_MS, STOP_REASONS)
from .endpointer import Endpointer, endpoint_config, legacy_peak_speech, percentile
from .voice_contracts import (AudioFormat, VoiceError, MAX_AUDIO_BYTES,
                              MAX_AUDIO_FRAME_BYTES, MAX_TRANSCRIPT_CHARS, MAX_VOICE_SECONDS)

DEFAULT_ENDPOINT_MS = 1500  # M8's fixed silence window (create_app default; the kit passes 700)
MIN_ENDPOINT_MS, MAX_ENDPOINT_MS = MIN_SILENCE_MS, MAX_SILENCE_MS
PCM_BYTES_PER_MS = 32  # 16 kHz s16le mono


def validate_endpoint_ms(value):
    if type(value) is not int or not MIN_ENDPOINT_MS <= value <= MAX_ENDPOINT_MS:
        raise ValueError('Voice endpoint must be an integer from 400 to 1500 ms')
    return value


class CaptureLog:
    """Per-run capture facts for ``capture_stats`` (docs/67 §3.6). Numbers only; no audio unless
    ``keep_pcm`` (the operator's ``--capture-wav``)."""

    def __init__(self, keep_pcm=False):
        self.frames = 0
        self.bytes = 0
        self.frame_min = 0
        self.frame_max = 0
        self.arrivals = []
        self.legacy = 0
        self.pcm = bytearray() if keep_pcm else None

    def add(self, pcm, now):
        self.frames += 1
        self.bytes += len(pcm)
        self.frame_min = len(pcm) if self.frames == 1 else min(self.frame_min, len(pcm))
        self.frame_max = max(self.frame_max, len(pcm))
        self.arrivals.append(now)
        self.legacy += legacy_peak_speech(pcm)
        if self.pcm is not None:
            self.pcm += pcm

    def gaps(self):
        return [(b - a) * 1000 for a, b in zip(self.arrivals, self.arrivals[1:])]


class VoiceConnection:
    def __init__(self, engine, seller, send, *, parser=None, stt_factory=None, verified_live_voice=False,
                 endpoint_ms=DEFAULT_ENDPOINT_MS, stop_on_speech_final=False, assistant=None,
                 capture_debug_dir=None, capture_wav=False):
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
        # M8C: the endpointer is the only automatic stop. Kept for configuration compatibility only;
        # a provider's speech_final no longer ends capture (docs/68 C-3).
        self.stop_on_speech_final = stop_on_speech_final
        if type(capture_wav) is not bool or (capture_wav and capture_debug_dir is None):
            raise ValueError('capture_wav needs a capture debug directory')
        self.capture_debug_dir = None if capture_debug_dir is None else Path(capture_debug_dir)
        self.capture_wav = capture_wav
        self.simulation = True
        self.parser = parser
        self._offline_parser = parser if getattr(parser, 'simulation', False) is True else OfflineChargeParser()
        self._voice_type = VoiceSession
        self._offline_stt = OfflineSTTAdapter
        self.stt_factory = stt_factory
        self.voice = VoiceSession(self._offline_parser, self.customers)
        #: M8C Ask Till runtime (``app.assistant_runtime.AssistantRuntime``) or None (M8B only).
        self.assistant = assistant
        self.assistant_run = False
        self.session = None
        self.task = None
        self.timer = None
        self.voice_id = None
        self.generation = 0
        self.recording = False
        self.byte_count = 0
        self.started = None
        self.last_speech_ms = None
        self.endpointer = None
        self.capture = None
        self.stop_reason = None
        self.transcript_chars = 0
        self.had_run = False  # a listen has started on this connection (late frames are then ignored)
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

    def reset_assistant(self):
        """``assistant_reset`` (docs/67 §3.3): forget the assistant context."""
        if self.assistant is not None:
            self.assistant.reset()

    async def close(self):
        self.closed = True
        self.reset_assistant()
        await self.discard()

    async def error(self, message='Voice interrupted; repeat the charge'):
        vid = self.voice_id
        await self.discard()
        if not self.closed:
            await self.send({'type': 'error', 'stage': 'voice', 'voice_id': vid, 'message': message})

    def _assistant_opt_in(self, data):
        flag = data.get('assistant', False)
        if type(flag) is not bool:
            raise VoiceError('Invalid assistant request')
        if 'context' in data and (not flag or not (data['context'] is None or isinstance(data['context'], dict))):
            raise VoiceError('Invalid assistant context')
        if flag and self.assistant is None:
            raise VoiceError('Assistant is not available')
        return flag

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
        self.assistant_run = self._assistant_opt_in(data)
        if self.assistant is not None:
            if self.assistant_run:
                self.assistant.context.expire()
                self.assistant.context.set_client(data.get('context'), self.customers())
            else:
                self.assistant.reset()  # a non-assistant listen ends the conversation (docs/67 §3.3)
        self.voice_id = secrets.token_urlsafe(12)
        self.had_run = True
        self.voice = self._voice_type(self._offline_parser if simulation else self.parser, self.customers)
        self.voice.start(self.voice_id)
        generation = self.generation
        self.started = time.perf_counter()
        self.metrics = {}
        self.byte_count = 0
        self.last_speech_ms = None
        self.stop_reason = None
        self.transcript_chars = 0
        self.endpointer = Endpointer(self.endpoint_ms)
        self.capture = CaptureLog(keep_pcm=self.capture_wav)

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

        adapter = self._offline_stt(text) if simulation else self._live_adapter()
        self.session = await asyncio.wait_for(adapter.start(fmt, on_event), 5)
        self.recording = True
        await self.send({'type': 'listening', 'voice_id': self.voice_id, 'simulation': simulation,
                         'endpoint': endpoint_config(self.endpoint_ms)})

        async def deadline():
            await asyncio.sleep(MAX_VOICE_SECONDS)
            if generation == self.generation and self.recording:
                # A hard capture limit ends listening; the result is only a form proposal.
                await self.stop('max_duration')
        self.timer = asyncio.create_task(deadline())

    def _live_adapter(self):
        # A factory that opts in (``wants_keyterms``) receives bounded recognition hints derived
        # from this seller's roster; one that opts in with ``wants_roster`` (stack C) receives the
        # roster usernames for its prompt. Plain factories keep the M3 ``factory(None)`` contract.
        # M8C Ask Till runs add the seller's aliases to the keyterms and, for a factory that
        # ``supports_assistant``, the aliases and context for the v3 prompt.
        kwargs = {}
        wants_keyterms = getattr(self.stt_factory, 'wants_keyterms', False) is True
        wants_roster = getattr(self.stt_factory, 'wants_roster', False) is True
        assistant = self.assistant_run and getattr(self.stt_factory, 'supports_assistant', False) is True
        if wants_keyterms or wants_roster or assistant:
            customers = self.customers()
            names = [c['username'] for c in customers]
            aliases = self.assistant.aliases(customers) if self.assistant_run else {}
            if wants_keyterms:
                from .stt import roster_keyterms
                from .voice_aliases import alias_pseudo_usernames
                kwargs['keyterms'] = roster_keyterms(names + alias_pseudo_usernames(aliases))
            if wants_roster:
                kwargs['roster'] = tuple(names)
            if assistant:
                from .openrouter import assistant_roster_data
                kwargs['assistant'] = {'aliases': assistant_roster_data(customers, aliases)['aliases'],
                                       'context': self.assistant.context.model_data()}
        return self.stt_factory(None, **kwargs) if kwargs else self.stt_factory(None)

    def _late_frame(self):
        """A frame after a run ended (stopped, answered, failed or discarded) that was still in flight:
        counted and ignored, never an error frame. Audio before any listen is still refused."""
        return self.had_run

    async def feed(self, pcm):
        if not self.recording or self.session is None:
            if self._late_frame():
                self.metrics['late_frames'] = self.metrics.get('late_frames', 0) + 1
                return
            raise VoiceError('Audio is only accepted while listening')
        if type(pcm) is not bytes or not pcm or len(pcm) % 2 or len(pcm) > MAX_AUDIO_FRAME_BYTES:
            raise VoiceError('Invalid PCM frame')
        if self.byte_count + len(pcm) > MAX_AUDIO_BYTES:
            await self.stop('max_bytes')  # the byte cap ends capture like the deadline does
            return
        self.byte_count += len(pcm)
        now = time.perf_counter()
        self.capture.add(pcm, now)
        await asyncio.wait_for(self.session.feed(pcm), 3)
        before = self.endpointer.last_speech_ms
        reason = self.endpointer.push(pcm)
        if self.endpointer.last_speech_ms is not None and self.endpointer.last_speech_ms != before:
            # Wall clock of the frame that carried the latest speech (eos for eos_to_result_ms).
            self.last_speech_ms = (now - self.started) * 1000
        if reason is not None and self.recording:
            await self.stop(reason)

    def _upload_decision(self, reason):
        """docs/67 §3.5: upload when the endpointer heard any speech, or after a manual stop with at
        least 300 ms of audio. Never a fixed peak threshold."""
        if self.endpointer.any_speech:
            return True
        return reason == 'tap' and self.endpointer.audio_ms >= MANUAL_STOP_MIN_AUDIO_MS

    async def stop(self, reason='tap'):
        if not self.recording:
            if self.task is not None or self.voice.state == 'proposed':
                return  # duplicate stops must not reparse or replace a proposal
            raise VoiceError('No voice session is listening')
        if reason not in STOP_REASONS:
            reason = 'tap'
        self.recording = False
        self.stop_reason = reason
        if self.timer is not None and self.timer is not asyncio.current_task():
            self.timer.cancel()
        self.timer = None
        generation = self.generation
        session = self.session
        vid = self.voice_id
        stop_ms = (time.perf_counter() - self.started) * 1000
        self.metrics['capture_ms'] = stop_ms
        self.endpointer.finish()
        if hasattr(session, 'upload_audio'):
            session.upload_audio = self._upload_decision(reason)
        # No frame with speech (e.g. typed simulation): the stop stands in for the end of speech.
        last_speech_ms = self.last_speech_ms if self.last_speech_ms is not None else stop_ms
        await self.send({'type': 'processing', 'voice_id': vid})
        assistant_run = self.assistant_run

        async def finish():
            try:
                stt_start = time.perf_counter()
                await asyncio.wait_for(session.finish(), 8)
                stt_ms = (time.perf_counter() - stt_start) * 1000
                self.transcript_chars = len(self.voice.transcript)
                # Stack C: the audio session carries the model's (untrusted) intent fields.
                preparsed = getattr(session, 'intent_output', None)
                stt_cost = getattr(session, 'charged_nano', 0)
                stt_cost = stt_cost if type(stt_cost) is int and stt_cost >= 0 else 0
                parse_start = time.perf_counter()
                if assistant_run:
                    frame = await asyncio.wait_for(self.voice.finish_assistant(self.assistant, preparsed), 8)
                elif preparsed is not None:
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
                stats = self._stats_frame(vid, session)
                await self.send(frame)
                await self.send(stats)
                await self.send({'type': 'voice_metrics', 'voice_id': vid, 'simulation': self.voice.simulation, 'metrics': dict(self.metrics)})
            except asyncio.CancelledError:
                raise
            except VoiceError as exc:
                # VoiceError text is seller-safe by contract (no provider body, key or path).
                if generation == self.generation and not self.closed:
                    stats = self._stats_frame(vid, session)
                    await self.error(str(exc) or 'Could not resolve a charge; repeat the charge')
                    await self._send_quietly(stats)
            except Exception:
                if generation == self.generation and not self.closed:
                    stats = self._stats_frame(vid, session)
                    await self.error('Could not resolve a charge; repeat amount, GRAM and registered username')
                    await self._send_quietly(stats)
            finally:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(session.close(), 2)
                if self.session is session:
                    self.session = None
        self.task = asyncio.create_task(finish())

    async def _send_quietly(self, frame):
        if not self.closed:
            with contextlib.suppress(Exception):
                await self.send(frame)

    # ------------------------------------------------------------------ capture stats (docs/67 §3.6)

    def capture_stats(self, session=None):
        """All :data:`CAPTURE_STAT_NAMES`, numeric. Audio-time ms for speech/stop fields (``-1``: none)."""
        ep, log = self.endpointer, self.capture
        uploaded = getattr(session, 'uploaded', None)
        if type(uploaded) is not bool:  # streaming (direct) stacks send audio as it arrives
            uploaded = (not self.simulation) and log.bytes > 0
        gaps = log.gaps()
        stats = {
            'frames': log.frames, 'bytes': log.bytes, 'audio_ms': log.bytes // PCM_BYTES_PER_MS,
            'frame_bytes_min': log.frame_min, 'frame_bytes_max': log.frame_max,
            'gap_ms_p50': round(percentile(gaps, 50), 1) if gaps else 0,
            'gap_ms_max': round(max(gaps), 1) if gaps else 0,
            **ep.stats(),
            'stop_reason': STOP_REASONS.get(self.stop_reason or 'tap', 0),
            'stop_ms': ep.audio_ms,
            'uploaded': int(uploaded), 'transcript_chars': self.transcript_chars,
            'legacy_peak_speech_frames': log.legacy,
            'late_frames': self.metrics.get('late_frames', 0),
        }
        return {name: stats[name] for name in CAPTURE_STAT_NAMES}

    def _stats_frame(self, vid, session):
        stats = self.capture_stats(session)
        if self.capture_debug_dir is not None:
            with contextlib.suppress(Exception):  # diagnostics must never break a run
                self._write_debug(vid, stats)
        return {'type': FRAME_CAPTURE_STATS, 'voice_id': vid, 'stats': stats}

    def _write_debug(self, vid, stats):
        """``--capture-debug DIR``: one mode-0600 stats JSON per session (and WAV with --capture-wav)."""
        directory = self.capture_debug_dir
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
        base = f'capture-{stamp}-{vid}'
        record = {'voice_id': vid, 'endpoint': endpoint_config(self.endpoint_ms), 'stats': stats,
                  'stop_reason': self.stop_reason, 'reestimates': self.endpointer.reestimates,
                  'late_frames': self.metrics.get('late_frames', 0), 'simulation': self.simulation,
                  'assistant': self.assistant_run}
        _write_private(directory / f'{base}.json', json.dumps(record, indent=1, sort_keys=True).encode())
        if self.capture_wav and self.capture.pcm is not None:
            from .openrouter import wav_wrap
            _write_private(directory / f'{base}.wav', wav_wrap(bytes(self.capture.pcm)))


def _write_private(path, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    finally:
        os.close(fd)
