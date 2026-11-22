"""Manager-owned M3 interfaces; no provider discovery or financial side effects."""
from dataclasses import dataclass
from .contracts import DomainError

MAX_TRANSCRIPT_CHARS = 500
MAX_AUDIO_FRAME_BYTES = 64000
MAX_AUDIO_BYTES = 960000
MAX_VOICE_SECONDS = 30
MAX_ORDER_NANO = 20000000000

class VoiceError(DomainError):
    """Safe voice/provider failure suitable for seller display."""

@dataclass(frozen=True)
class AudioFormat:
    encoding: str = 's16le'
    sample_rate: int = 16000
    channels: int = 1
    sample_width_bits: int = 16

    def validate(self):
        if (self.encoding != 's16le' or type(self.sample_rate) is not int or self.sample_rate != 16000
                or type(self.channels) is not int or self.channels != 1
                or type(self.sample_width_bits) is not int or self.sample_width_bits != 16):
            raise VoiceError('Audio must be verified PCM s16le, 16000 Hz, mono, 16-bit')
        return self

@dataclass(frozen=True)
class TranscriptEvent:
    text: str
    final: bool
    speech_final: bool = False
    simulation: bool = False
