"""M8C Ask Till contract constants (docs/67 §3). Manager-owned: change only through the manager.

Shared with ``g2-app/src/assistant-contract.ts``; both sides import these values instead of
re-declaring them. No logic here.
"""
from __future__ import annotations

CAPABILITY = "assistant"

#: Server frames added by M8C (assistant runs only; ``listen_start`` with ``assistant: true``).
FRAME_ANSWER = "assistant_answer"
FRAME_CLARIFY = "assistant_clarify"  # docs/70: carries amount_nano ("<digits>" or null)
FRAME_CAPTURE_STATS = "capture_stats"
#: Client command that clears the server-side assistant context.
COMMAND_RESET = "assistant_reset"

QUERY_KINDS = ("TODAY_SALES", "PENDING", "CUSTOMER_STATUS", "CUSTOMERS", "SYSTEM_STATUS", "PAYMENTS")
CLARIFY_REASONS = ("UNKNOWN_CUSTOMER", "AMBIGUOUS_CUSTOMER", "MISSING_CUSTOMER", "MISSING_AMOUNT", "UNCLEAR")

# Rendering budgets (ASCII; rendered as-is on the 576x288 lens).
MAX_TITLE_CHARS = 24
MAX_LINES = 4
MAX_LINE_CHARS = 44
MAX_ITEMS = 20
MAX_QUESTION_CHARS = 44
MAX_HEARD_CHARS = 32
MAX_CANDIDATES = 5

#: Server-side assistant context lifetime since the last assistant turn.
CONTEXT_TTL_S = 120

# Endpointing (docs/67 §3.5). The backend endpointer is the only automatic stop.
ENDPOINT_MODE = "rms-adaptive"
DEFAULT_SILENCE_MS = 700
MIN_SILENCE_MS, MAX_SILENCE_MS = 400, 1500
DEFAULT_NO_SPEECH_MS = 6000
MAX_CAPTURE_MS = 30_000
MIN_SPEECH_MS = 200
MANUAL_STOP_MIN_AUDIO_MS = 300

# Frontend capture (docs/67 §3.5).
PRE_ACK_BUFFER_MS = 1500
TAIL_GRACE_MS = 250

#: ``capture_stats.stats.stop_reason`` codes (numeric so the stats map stays numeric).
STOP_REASONS = {"tap": 0, "silence": 1, "no_speech": 2, "max_duration": 3, "max_bytes": 4}
#: Server-side ``capture_stats.stats`` names (all numbers).
CAPTURE_STAT_NAMES = (
    "frames", "bytes", "audio_ms", "frame_bytes_min", "frame_bytes_max", "gap_ms_p50", "gap_ms_max",
    "rms_dbfs_p10", "rms_dbfs_p50", "rms_dbfs_p90", "peak_dbfs_max", "noise_floor_dbfs", "speech_ms",
    "first_speech_ms", "last_speech_ms", "stop_reason", "stop_ms", "uploaded", "transcript_chars",
    "legacy_peak_speech_frames", "late_frames",
)
#: Client-side capture counters shown on the companion (never sent to the server).
CLIENT_CAPTURE_STAT_NAMES = (
    "pre_ack_frames_buffered", "pre_ack_frames_dropped", "tail_frames_sent", "post_stop_frames_dropped",
    "sdk_frames", "sdk_frame_bytes_min", "sdk_frame_bytes_max",
)
