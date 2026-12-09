"""
Speech-to-text on the Pod with Whisper (faster-whisper). Audio never leaves the Pod.

Install once:  pip install faster-whisper
The model downloads on first use into /workspace/hf_cache.

Settings (environment variables):
    WHISPER_MODEL   default "large-v3-turbo" (good German + English); "small" is lighter
    WHISPER_DEVICE  default "cuda"; use "cpu" to keep all GPU memory for the LLMs
"""

import io
import os
from functools import lru_cache

MODEL = os.environ.get("WHISPER_MODEL", "large-v3-turbo")
DEVICE = os.environ.get("WHISPER_DEVICE", "cuda")
CACHE = "/workspace/hf_cache"

# Technical words Whisper should expect (improves spelling of domain terms)
VOCABULARY = ("NEMA 17, PLA, PETG, POM, CNC, DMG MORI, CMX 600 V, planetary gear, "
              "sun gear, ring gear, end mill, grooving insert, spindle speed, rpm, Ncm")


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel
    compute = "float16" if DEVICE == "cuda" else "int8"
    return WhisperModel(MODEL, device=DEVICE, compute_type=compute, download_root=CACHE)


def transcribe(audio_bytes: bytes) -> tuple[str, str]:
    """Return (text, detected language) for a recorded WAV clip."""
    segments, info = _model().transcribe(io.BytesIO(audio_bytes), vad_filter=True,
                                         initial_prompt=VOCABULARY)
    text = " ".join(s.text.strip() for s in segments).strip()
    return text, info.language
