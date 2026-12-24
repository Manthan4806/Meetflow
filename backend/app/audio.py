"""Audio storage and local speech-to-text (faster-whisper)."""
import os
import re
import shutil
import uuid
from functools import lru_cache
from pathlib import Path

ALLOWED = {".mp3", ".wav", ".m4a", ".mp4", ".ogg", ".webm", ".flac"}
MAX_BYTES = 100 * 1024 * 1024


def upload_dir() -> Path:
    path = Path(os.getenv("UPLOAD_DIR", "uploads"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def save(stream, filename: str) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise ValueError(f"Audio type must be one of {sorted(ALLOWED)}")
    name = f"{uuid.uuid4().hex}{suffix}"
    target = upload_dir() / name
    with open(target, "wb") as out:
        shutil.copyfileobj(stream, out)
    size = target.stat().st_size
    if size == 0 or size > MAX_BYTES:
        target.unlink()
        raise ValueError("Audio file is empty" if size == 0 else "Audio file is over 100 MB")
    return name


def remove(name: str | None) -> None:
    if name:
        (upload_dir() / name).unlink(missing_ok=True)


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel

    return WhisperModel(os.getenv("WHISPER_MODEL", "base"), device="cpu", compute_type="int8")


def transcribe(name: str) -> str:
    segments, _ = _model().transcribe(str(upload_dir() / name))
    text = " ".join(s.text.strip() for s in segments)
    # One sentence per line, which is what the offline extractor expects.
    return re.sub(r"(?<=[.!?])\s+", "\n", text).strip()
