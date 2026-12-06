#!/usr/bin/env python3
"""Telegram sender/login backend for VoiceDrop.

Commands:
    --list-targets               recent chats of the current account
    --whoami                     account info for a session
    --login-send-code <phone>    request a login code
    --login-code <code> [--login-send-code <phone>] [--phone-hash <hash>]
    --login-2fa                  complete 2FA with the password from VOICEDROP_2FA
    --login-password <password>  complete 2FA (manual CLI use; password on argv)
    <paths...>                   send files (needs --chat)

Credentials and tunables come from the environment so they stay out of argv:
    VOICEDROP_API_ID, VOICEDROP_API_HASH, VOICEDROP_2FA,
    VOICEDROP_UPLOAD_TIMEOUT (seconds, default 900, 0 disables),
    VOICEDROP_FFMPEG_TIMEOUT (seconds, default 300),
    VOICEDROP_LOCK_TIMEOUT (seconds, default 90).

Send mode prints one JSON progress object per line ({"event":"file",...}) and a
final {"ok":...,"results":[...]} summary. Every other mode prints exactly one
JSON object.
"""

import argparse
from array import array
import asyncio
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# The app pipes stdout with no console attached, so Python defaults to the
# ANSI code page and block buffering. Chat titles are Unicode and progress
# lines must stream immediately; force UTF-8, surrogate-safe replacement, and
# line buffering on both streams.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError, OSError):
            pass

DEFAULT_LOCK_TIMEOUT = 90.0
CONNECT_TIMEOUT = 30.0
DISCONNECT_TIMEOUT = 10.0
DEFAULT_UPLOAD_TIMEOUT = 900.0
DEFAULT_FFMPEG_TIMEOUT = 300.0
FFPROBE_TIMEOUT = 30.0
TEMP_PREFIX = "voicedrop-"

AUDIO_EXTENSIONS = {
    ".3gp",
    ".aac",
    ".aif",
    ".aiff",
    ".amr",
    ".caf",
    ".flac",
    ".m4a",
    ".m4b",
    ".mp3",
    ".oga",
    ".ogg",
    ".opus",
    ".wav",
    ".wma",
}
OPUS_EXTENSIONS = {".ogg", ".oga", ".opus"}
VIDEO_EXTENSIONS = {
    ".mp4",
    ".m4v",
    ".mov",
    ".mkv",
    ".webm",
    ".avi",
    ".flv",
    ".wmv",
    ".3gp",
    ".mpeg",
    ".mpg",
    ".ts",
}
VIDEO_NOTE_SECONDS = 59
VIDEO_NOTE_EDGE = 480
WAVEFORM_SAMPLES = 100
WAVEFORM_MAX_VALUE = 31

SECRET_ENV_VARS = frozenset({"VOICEDROP_API_ID", "VOICEDROP_API_HASH", "VOICEDROP_2FA"})
FATAL_SEND_ERROR_NAMES = frozenset(
    {
        "FloodWaitError",
        "PeerFloodError",
        "ChatWriteForbiddenError",
        "AuthKeyUnregisteredError",
        "UserDeactivatedBanError",
        "UserDeactivatedError",
        "SessionRevokedError",
        "SessionExpiredError",
    }
)
_NUMERIC_CHAT_RE = re.compile(r"-?[0-9]+")


class CLIError(ValueError):
    """CLI argument/usage error surfaced as JSON with exit code 2."""


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str):
        raise CLIError(message)


def normalize_session_path(session: str) -> Path:
    """Expand ~ and ensure the .session suffix matches Telethon's SQLite file."""
    path = Path(session).expanduser()
    if path.suffix != ".session":
        path = path.with_name(path.name + ".session")
    return path


def session_lock_path(session: str) -> Path:
    """Lock file that lives next to the session database it protects."""
    path = normalize_session_path(session)
    return path.with_name(path.name + ".lock")


def lock_timeout(environ=None) -> float:
    environment = os.environ if environ is None else environ
    raw = (environment.get("VOICEDROP_LOCK_TIMEOUT") or "").strip()
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_LOCK_TIMEOUT
    return value if math.isfinite(value) and value > 0 else DEFAULT_LOCK_TIMEOUT


def ffmpeg_timeout(environ=None) -> float:
    environment = os.environ if environ is None else environ
    raw = (environment.get("VOICEDROP_FFMPEG_TIMEOUT") or "").strip()
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_FFMPEG_TIMEOUT
    return value if math.isfinite(value) and value > 0 else DEFAULT_FFMPEG_TIMEOUT


def format_seconds(seconds: float) -> str:
    value = float(seconds)
    return str(int(value)) if value.is_integer() else f"{value:g}"


class SessionLock:
    """Serialize access to a Telethon SQLite session across processes.

    The same session file can be opened by the MCP server and by several app
    invocations; SQLite's default 5 s busy timeout is not enough when uploads
    overlap. Each session gets its own lock file so two accounts never block
    each other.
    """

    def __init__(self, session: str, timeout: float | None = None):
        self.path = session_lock_path(session)
        self.timeout = lock_timeout() if timeout is None else timeout
        self._handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
        fd = os.open(self.path, flags, 0o600)
        try:
            handle = os.fdopen(fd, "r+b")
        except BaseException:
            os.close(fd)
            raise

        try:
            if os.name != "nt":
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
            # Windows msvcrt.locking requires at least 1 byte at offset 0.
            # Write only when empty so the lock file never grows across runs.
            if os.fstat(handle.fileno()).st_size == 0:
                try:
                    handle.seek(0)
                    handle.write(b"0")
                    handle.flush()
                except OSError:
                    if os.fstat(handle.fileno()).st_size == 0:
                        raise

            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._handle = handle
                    return handle
                except OSError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"session busy: could not acquire {self.path.name} "
                            f"within {format_seconds(self.timeout)}s"
                        ) from None
                    time.sleep(min(0.2, remaining))
        except BaseException:
            handle.close()
            raise

    def __exit__(self, *_exc):
        handle, self._handle = self._handle, None
        if handle is None:
            return False
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
        return False


def emit(payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    safe = text.encode("utf-8", errors="replace").decode("utf-8")
    print(safe, flush=True)


def sanitized_subprocess_env(environ=None) -> dict[str, str]:
    """Return an environment dictionary without VoiceDrop secret variables."""
    source = os.environ if environ is None else environ
    return {k: v for k, v in source.items() if k.upper() not in SECRET_ENV_VARS}


def _subprocess_platform_kwargs() -> dict:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _run_subprocess(cmd: list[str], *, timeout: float) -> tuple[int, bytes, bytes]:
    process = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        env=sanitized_subprocess_env(),
        **_subprocess_platform_kwargs(),
    )
    return process.returncode, process.stdout or b"", process.stderr or b""


async def _run_subprocess_async(cmd: list[str], *, timeout: float) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=sanitized_subprocess_env(),
        **_subprocess_platform_kwargs(),
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except BaseException:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        try:
            await proc.wait()
        except BaseException:
            pass
        raise
    rc = proc.returncode if proc.returncode is not None else 1
    return rc, stdout or b"", stderr or b""


def _which_no_cwd(name: str) -> str:
    """Resolve an executable on PATH without Windows CWD hijacking."""
    found = shutil.which(name)
    if not found:
        return ""
    if os.name != "nt":
        return found
    candidate = Path(found)
    if candidate.is_absolute() or candidate.parent not in (Path("."), Path("")):
        return found
    path_env = os.environ.get("PATH", "")
    pathext = [
        ext.lower()
        for ext in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep)
        if ext
    ]
    name_path = Path(name)
    candidates = [name] if name_path.suffix else [name + ext for ext in pathext] + [name]
    for raw_dir in path_env.split(os.pathsep):
        cleaned = raw_dir.strip().strip('"')
        if not cleaned or cleaned in (".", ".\\"):
            continue
        directory = Path(cleaned)
        if not directory.is_dir():
            continue
        for filename in candidates:
            entry = directory / filename
            if entry.is_file():
                return str(entry)
    return ""


def _resolve_ffmpeg(ffmpeg_path: str = "") -> str:
    if ffmpeg_path:
        raw = Path(ffmpeg_path).expanduser()
        if raw.is_absolute() or len(raw.parts) > 1:
            return str(raw)
        return _which_no_cwd(ffmpeg_path)
    return _which_no_cwd("ffmpeg")


def unique_path(directory: Path, name: str) -> Path:
    """Return directory/name, suffixing -2, -3, ... until the path is free."""
    candidate = Path(directory) / name
    stem, suffix = candidate.stem, candidate.suffix
    counter = 2
    while candidate.exists():
        candidate = Path(directory) / f"{stem}-{counter}{suffix}"
        counter += 1
    return candidate


def converted_target(workdir: Path, kind: str, index: int) -> Path:
    """Private output path for a converted file: voice-<n>.ogg / circle-<n>.mp4."""
    suffix = ".ogg" if kind == "voice" else ".mp4"
    return unique_path(Path(workdir), f"{kind}-{index}{suffix}")


def find_ffprobe(ffmpeg_path: str = "") -> str:
    """Locate ffprobe next to the given ffmpeg first, then on PATH."""
    names = ("ffprobe.exe", "ffprobe") if os.name == "nt" else ("ffprobe", "ffprobe.exe")
    if ffmpeg_path:
        raw = Path(ffmpeg_path).expanduser()
        directory: Path | None = None
        if raw.is_absolute() or len(raw.parts) > 1:
            directory = raw.parent
        else:
            resolved = _which_no_cwd(ffmpeg_path)
            if resolved:
                directory = Path(resolved).parent
        if directory is not None:
            for name in names:
                candidate = directory / name
                if candidate.is_file():
                    return str(candidate)
    for name in names:
        found = _which_no_cwd(name)
        if found:
            return found
    return ""


def _parse_positive_float(value) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed > 0 else None


def _read_ogg_page(buf: bytes, offset: int) -> tuple[int, int, int, int, bytes, int] | None:
    """Parse one Ogg page header and its first packet at buf[offset:]."""
    if offset + 27 > len(buf) or buf[offset : offset + 4] != b"OggS":
        return None
    if buf[offset + 4] != 0:
        return None
    header_type = buf[offset + 5]
    if header_type & ~0x07:
        return None
    granule, serial, seq = struct.unpack_from("<qII", buf, offset + 6)
    n_segments = buf[offset + 26]
    table_end = offset + 27 + n_segments
    if table_end > len(buf):
        return None
    seg_table = buf[offset + 27 : table_end]
    body_len = sum(seg_table)
    next_offset = table_end + body_len
    if next_offset > len(buf):
        return None
    pkt_len = 0
    for lacing in seg_table:
        pkt_len += lacing
        if lacing < 255:
            break
    first_packet = buf[table_end : table_end + pkt_len]
    return header_type, granule, serial, seq, first_packet, next_offset


def inspect_ogg_opus(source: Path) -> dict | None:
    """Pure-Python RFC 3533 / RFC 7845 Ogg Opus validator and duration extractor.

    Returns {"codec": "opus", "duration": float | None} only when source is a
    valid single-stream Ogg container whose sole BOS page carries OpusHead.
    Rejects Vorbis, WebM/Matroska, and multiplexed Ogg containers (e.g. Theora).
    """
    try:
        path = Path(source).expanduser()
        file_size = path.stat().st_size
        if file_size < 47:
            return None
        with open(path, "rb") as handle:
            head = handle.read(min(file_size, 131072))
            page0 = _read_ogg_page(head, 0)
            if page0 is None:
                return None
            header_type, _granule0, serial0, _seq0, packet0, offset = page0
            # Must be BOS (0x02) and not a continuation packet (0x01).
            if not (header_type & 0x02) or (header_type & 0x01):
                return None
            # RFC 7845 Section 5.1: OpusHead >= 19 bytes, major version 0, channels >= 1.
            if len(packet0) < 19 or packet0[:8] != b"OpusHead":
                return None
            opus_version = packet0[8]
            channels = packet0[9]
            if (opus_version & 0xF0) != 0 or channels < 1:
                return None
            pre_skip = struct.unpack_from("<H", packet0, 10)[0]

            # All BOS pages in a multiplexed Ogg stream appear contiguously at offset 0.
            # Reject any additional BOS page (video/skeleton/extra stream) or invalid framing.
            if offset < file_size:
                if offset + 65307 > len(head) and len(head) < file_size:
                    handle.seek(offset)
                    next_buf = handle.read(65536)
                    next_page = _read_ogg_page(next_buf, 0)
                else:
                    next_page = _read_ogg_page(head, offset)
                if next_page is None:
                    return None
                if next_page[0] & 0x02:
                    return None

            tail_size = min(file_size, 131072)
            if tail_size == file_size and len(head) == file_size:
                tail = head
            else:
                handle.seek(file_size - tail_size)
                tail = handle.read(tail_size)
    except OSError:
        return None

    duration: float | None = None
    search_end = len(tail)
    while True:
        pos = tail.rfind(b"OggS", 0, search_end)
        if pos < 0:
            break
        page = _read_ogg_page(tail, pos)
        if page is not None:
            _ht, granule, serial, _seq, _pkt, next_off = page
            if (
                serial == serial0
                and granule >= 0
                and (next_off == len(tail) or tail[next_off : next_off + 4] == b"OggS")
            ):
                samples = max(0, granule - pre_skip)
                duration = samples / 48000.0
                break
        search_end = pos

    return {"codec": "opus", "duration": duration}


def _ffprobe_cmd(source: Path, ffprobe_path: str) -> list[str]:
    return [
        ffprobe_path,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-i",
        str(Path(source).expanduser().resolve()),
    ]


def _parse_ffprobe_output(stdout: bytes) -> dict | None:
    try:
        data = json.loads(stdout.decode("utf-8", "replace"))
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    fmt = data.get("format") or {}
    raw_fmt = (fmt.get("format_name") or "").lower()
    formats = {part.strip() for part in raw_fmt.split(",") if part.strip()}
    streams = data.get("streams") or []

    audio_codec: str | None = None
    has_audio = False
    has_video = False
    any_video = False
    stream_durations: list[float] = []

    for stream in streams:
        if not isinstance(stream, dict):
            continue
        ctype = (stream.get("codec_type") or "").lower()
        cname = (stream.get("codec_name") or "").strip().lower() or None
        disp = stream.get("disposition") or {}
        attached_pic = bool(disp.get("attached_pic")) if isinstance(disp, dict) else False
        sdur = _parse_positive_float(stream.get("duration"))
        if sdur is not None:
            stream_durations.append(sdur)
        if ctype == "audio":
            has_audio = True
            if audio_codec is None and cname:
                audio_codec = cname
        elif ctype == "video":
            any_video = True
            if not attached_pic:
                has_video = True

    duration = _parse_positive_float(fmt.get("duration"))
    if duration is None and stream_durations:
        duration = max(stream_durations)

    return {
        "formats": formats,
        "audio_codec": audio_codec,
        "has_audio": has_audio,
        "has_video": has_video,
        "any_video": any_video,
        "duration": duration,
    }


def probe_media(source: Path, ffprobe_path: str, *, timeout: float = FFPROBE_TIMEOUT) -> dict | None:
    """Probe container format, stream types, audio codec, and duration via ffprobe."""
    if not ffprobe_path:
        return None
    try:
        rc, stdout, _stderr = _run_subprocess(_ffprobe_cmd(source, ffprobe_path), timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if rc != 0:
        return None
    return _parse_ffprobe_output(stdout)


async def probe_media_async(
    source: Path, ffprobe_path: str, *, timeout: float = FFPROBE_TIMEOUT
) -> dict | None:
    """Async non-blocking variant of probe_media."""
    if not ffprobe_path:
        return None
    try:
        rc, stdout, _stderr = await _run_subprocess_async(
            _ffprobe_cmd(source, ffprobe_path), timeout=timeout
        )
    except (OSError, asyncio.TimeoutError, subprocess.SubprocessError):
        return None
    if rc != 0:
        return None
    return _parse_ffprobe_output(stdout)


def _codec_from_probe(source: Path, info: dict | None) -> str | None:
    if info is None:
        return None
    suffix = Path(source).suffix.lower()
    codec = info.get("audio_codec")
    if suffix in OPUS_EXTENSIONS:
        if "ogg" in info.get("formats", set()) and not info.get("any_video") and codec == "opus":
            return "opus"
        # Reject non-Ogg Opus (e.g. WebM named .opus) or Ogg containing video streams.
        if codec == "opus":
            return None
    return codec


def probe_audio_codec(
    source: Path, ffprobe_path: str = "", *, timeout: float = FFPROBE_TIMEOUT
) -> str | None:
    """Return a safe audio codec name, using ffprobe or pure-Python Ogg/Opus inspection."""
    suffix = Path(source).suffix.lower()
    if ffprobe_path:
        info = probe_media(source, ffprobe_path, timeout=timeout)
        if info is not None:
            return _codec_from_probe(source, info)
        return None
    if suffix in OPUS_EXTENSIONS:
        ogg = inspect_ogg_opus(source)
        if ogg is not None:
            return "opus"
    return None


async def probe_audio_codec_async(
    source: Path,
    ffprobe_path: str = "",
    *,
    timeout: float = FFPROBE_TIMEOUT,
    probed: dict | None = None,
) -> str | None:
    """Async variant of probe_audio_codec."""
    suffix = Path(source).suffix.lower()
    if probed is not None:
        return _codec_from_probe(source, probed)
    if ffprobe_path:
        info = await probe_media_async(source, ffprobe_path, timeout=timeout)
        if info is not None:
            return _codec_from_probe(source, info)
        return None
    if suffix in OPUS_EXTENSIONS:
        ogg = inspect_ogg_opus(source)
        if ogg is not None:
            return "opus"
    return None


def probe_duration(
    source: Path, ffprobe_path: str = "", *, timeout: float = FFPROBE_TIMEOUT
) -> float | None:
    """Probe media duration via ffprobe, with pure-Python Ogg/Opus fallback."""
    if ffprobe_path:
        info = probe_media(source, ffprobe_path, timeout=timeout)
        if info is not None and info.get("duration") is not None:
            return info["duration"]
    if Path(source).suffix.lower() in OPUS_EXTENSIONS:
        ogg = inspect_ogg_opus(source)
        if ogg is not None:
            return ogg.get("duration")
    return None


async def probe_duration_async(
    source: Path, ffprobe_path: str = "", *, timeout: float = FFPROBE_TIMEOUT
) -> float | None:
    """Async variant of probe_duration."""
    if ffprobe_path:
        info = await probe_media_async(source, ffprobe_path, timeout=timeout)
        if info is not None and info.get("duration") is not None:
            return info["duration"]
    if Path(source).suffix.lower() in OPUS_EXTENSIONS:
        ogg = inspect_ogg_opus(source)
        if ogg is not None:
            return ogg.get("duration")
    return None


def voice_plan(extension: str, codec: str | None, have_ffmpeg: bool) -> str:
    """Decide what a voice candidate needs: "send", "transcode", or "fail".

    Only a confirmed Opus stream inside an OGG container may go out as-is;
    everything else (Vorbis in .ogg, unprobeable files, other formats) is
    transcoded, and without ffmpeg there is no safe way to send it at all.
    """
    suffix = (extension or "").strip().lower()
    probed = (codec or "").strip().lower()
    if suffix in OPUS_EXTENSIONS and probed == "opus":
        return "send"
    return "transcode" if have_ffmpeg else "fail"


def _opus_ffmpeg_cmd(ffmpeg: str, source: Path, target: Path) -> list[str]:
    return [
        ffmpeg,
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        str(Path(source).expanduser().resolve()),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-c:a",
        "libopus",
        "-b:a",
        "48k",
        "-ar",
        "48000",
        "-ac",
        "1",
        "-application",
        "voip",
        "-f",
        "ogg",
        str(target),
    ]


def _video_note_ffmpeg_cmd(ffmpeg: str, source: Path, target: Path) -> list[str]:
    edge = VIDEO_NOTE_EDGE
    vf = (
        f"scale=trunc(iw*sar/2)*2:ih,"
        f"crop='min(iw,ih)':'min(iw,ih)',"
        f"scale={edge}:{edge}:flags=lanczos,"
        f"setsar=1"
    )
    return [
        ffmpeg,
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        str(Path(source).expanduser().resolve()),
        "-t",
        str(VIDEO_NOTE_SECONDS),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-sn",
        "-dn",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-profile:v",
        "baseline",
        "-level",
        "3.1",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-crf",
        "26",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-ac",
        "1",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(target),
    ]


def _waveform_ffmpeg_cmd(
    ffmpeg: str, source: Path, duration: float | None = None
) -> list[str]:
    if duration is not None and duration > 1800:
        sample_rate = 1000
    elif duration is not None and duration > 300:
        sample_rate = 2000
    else:
        sample_rate = 4000
    return [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(Path(source).expanduser().resolve()),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "s16le",
        "pipe:1",
    ]


def pack_waveform(samples: list[int]) -> bytes:
    """Pack 5-bit amplitude samples (0..31) into Telegram's little-endian bitstream."""
    bit_count = len(samples) * 5
    byte_count = (bit_count + 7) // 8
    out = bytearray(byte_count)
    for index, raw in enumerate(samples):
        value = max(0, min(WAVEFORM_MAX_VALUE, int(raw)))
        bit_pos = index * 5
        byte_idx = bit_pos // 8
        bit_offset = bit_pos % 8
        out[byte_idx] |= (value << bit_offset) & 0xFF
        if bit_offset > 3 and byte_idx + 1 < byte_count:
            out[byte_idx + 1] |= value >> (8 - bit_offset)
    return bytes(out)


def pcm_to_waveform(pcm_bytes: bytes, sample_count: int = WAVEFORM_SAMPLES) -> bytes | None:
    """Convert raw s16le mono PCM bytes into Telegram's packed 5-bit waveform."""
    n_samples = len(pcm_bytes) // 2
    if n_samples <= 0:
        return None
    samples = array("h")
    samples.frombytes(pcm_bytes[: n_samples * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    peaks: list[int] = []
    for i in range(sample_count):
        start = (i * n_samples) // sample_count
        end = ((i + 1) * n_samples) // sample_count
        if end <= start:
            end = min(n_samples, start + 1)
        bucket = samples[start:end]
        if not bucket:
            peaks.append(0)
        else:
            peaks.append(max(-min(bucket), max(bucket)))
    peak_max = max(peaks) if peaks else 0
    if peak_max <= 0:
        return pack_waveform([0] * sample_count)
    scaled = [
        min(WAVEFORM_MAX_VALUE, int(round((peak / peak_max) * WAVEFORM_MAX_VALUE)))
        for peak in peaks
    ]
    return pack_waveform(scaled)


def compute_voice_waveform(
    source: Path,
    ffmpeg_path: str = "",
    *,
    duration: float | None = None,
    timeout: float = FFPROBE_TIMEOUT,
) -> bytes | None:
    """Compute a 63-byte 5-bit Telegram voice waveform via ffmpeg raw PCM, or None."""
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        return None
    try:
        rc, stdout, _stderr = _run_subprocess(
            _waveform_ffmpeg_cmd(ffmpeg, source, duration=duration), timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if rc != 0 or not stdout:
        return None
    return pcm_to_waveform(stdout)


async def compute_voice_waveform_async(
    source: Path,
    ffmpeg_path: str = "",
    *,
    duration: float | None = None,
    timeout: float = FFPROBE_TIMEOUT,
) -> bytes | None:
    """Async non-blocking variant of compute_voice_waveform."""
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        return None
    try:
        rc, stdout, _stderr = await _run_subprocess_async(
            _waveform_ffmpeg_cmd(ffmpeg, source, duration=duration), timeout=timeout
        )
    except (OSError, asyncio.TimeoutError, subprocess.SubprocessError):
        return None
    if rc != 0 or not stdout:
        return None
    return pcm_to_waveform(stdout)


def _attribute_duration(duration: float | None) -> int:
    if duration is None or not math.isfinite(duration) or duration <= 0:
        return 0
    return max(1, int(round(duration)))


def build_media_attributes(
    *,
    voice_note: bool,
    video_note: bool,
    duration: float | None = None,
    waveform: bytes | None = None,
) -> list | None:
    """Build explicit Telethon media attributes for voice and video notes."""
    if not voice_note and not video_note:
        return None
    try:
        from telethon.tl.types import DocumentAttributeAudio, DocumentAttributeVideo
    except ImportError:
        return None
    dur = _attribute_duration(duration)
    if video_note:
        return [
            DocumentAttributeVideo(
                duration=dur,
                w=VIDEO_NOTE_EDGE,
                h=VIDEO_NOTE_EDGE,
                round_message=True,
                supports_streaming=True,
            )
        ]
    return [
        DocumentAttributeAudio(
            duration=dur,
            voice=True,
            waveform=waveform,
        )
    ]


def _prepare_output_dir(workdir: Path | None) -> tuple[Path, bool]:
    if workdir is not None:
        return Path(workdir), False
    return Path(tempfile.mkdtemp(prefix=TEMP_PREFIX)), True


def _cleanup_failed_target(target: Path, out_dir: Path, created_dir: bool) -> None:
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass
    if created_dir:
        shutil.rmtree(out_dir, ignore_errors=True)


def _target_is_valid(target: Path) -> bool:
    try:
        return target.is_file() and target.stat().st_size > 0
    except OSError:
        return False


def prepare_voice_source(
    source: Path,
    ffmpeg_path: str = "",
    workdir: Path | None = None,
    index: int = 0,
    *,
    timeout: float | None = None,
) -> Path:
    """Return a path safe to send with voice_note=True."""
    suffix = source.suffix.lower()
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    codec = None
    if suffix in OPUS_EXTENSIONS:
        codec = probe_audio_codec(source, find_ffprobe(ffmpeg_path))
    plan = voice_plan(suffix, codec, bool(ffmpeg))
    if plan == "send":
        return source
    if plan == "fail":
        if suffix in OPUS_EXTENSIONS:
            raise RuntimeError("ogg is not Opus and ffmpeg is missing")
        raise RuntimeError("ffmpeg not found on PATH; cannot build a voice note")
    return transcode_to_opus(source, ffmpeg_path, workdir, index, timeout=timeout)


async def prepare_voice_source_async(
    source: Path,
    ffmpeg_path: str = "",
    workdir: Path | None = None,
    index: int = 0,
    *,
    timeout: float | None = None,
    probed: dict | None = None,
) -> Path:
    """Async non-blocking variant of prepare_voice_source."""
    suffix = source.suffix.lower()
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    codec = None
    if suffix in OPUS_EXTENSIONS:
        codec = await probe_audio_codec_async(source, find_ffprobe(ffmpeg_path), probed=probed)
    plan = voice_plan(suffix, codec, bool(ffmpeg))
    if plan == "send":
        return source
    if plan == "fail":
        if suffix in OPUS_EXTENSIONS:
            raise RuntimeError("ogg is not Opus and ffmpeg is missing")
        raise RuntimeError("ffmpeg not found on PATH; cannot build a voice note")
    return await transcode_to_opus_async(source, ffmpeg_path, workdir, index, timeout=timeout)


def transcode_to_opus(
    source: Path,
    ffmpeg_path: str = "",
    workdir: Path | None = None,
    index: int = 0,
    *,
    timeout: float | None = None,
) -> Path:
    """Convert any audio ffmpeg understands into a 48 kHz mono Opus voice file."""
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH; cannot build a voice note")
    limit = ffmpeg_timeout() if timeout is None else timeout
    out_dir, created_dir = _prepare_output_dir(workdir)
    target = converted_target(out_dir, "voice", index)
    try:
        rc, _stdout, stderr = _run_subprocess(
            _opus_ffmpeg_cmd(ffmpeg, source, target), timeout=limit
        )
    except subprocess.TimeoutExpired:
        _cleanup_failed_target(target, out_dir, created_dir)
        raise RuntimeError(
            f"ffmpeg timed out after {format_seconds(limit)}s for {source.name}"
        ) from None
    except BaseException:
        _cleanup_failed_target(target, out_dir, created_dir)
        raise
    if rc != 0 or not _target_is_valid(target):
        _cleanup_failed_target(target, out_dir, created_dir)
        detail = stderr.decode("utf-8", "replace").strip()[-400:]
        raise RuntimeError(f"ffmpeg failed for {source.name}: {detail or 'unknown error'}")
    return target


async def transcode_to_opus_async(
    source: Path,
    ffmpeg_path: str = "",
    workdir: Path | None = None,
    index: int = 0,
    *,
    timeout: float | None = None,
) -> Path:
    """Async non-blocking variant of transcode_to_opus."""
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH; cannot build a voice note")
    limit = ffmpeg_timeout() if timeout is None else timeout
    out_dir, created_dir = _prepare_output_dir(workdir)
    target = converted_target(out_dir, "voice", index)
    try:
        rc, _stdout, stderr = await _run_subprocess_async(
            _opus_ffmpeg_cmd(ffmpeg, source, target), timeout=limit
        )
    except asyncio.TimeoutError:
        _cleanup_failed_target(target, out_dir, created_dir)
        raise RuntimeError(
            f"ffmpeg timed out after {format_seconds(limit)}s for {source.name}"
        ) from None
    except BaseException:
        _cleanup_failed_target(target, out_dir, created_dir)
        raise
    if rc != 0 or not _target_is_valid(target):
        _cleanup_failed_target(target, out_dir, created_dir)
        detail = stderr.decode("utf-8", "replace").strip()[-400:]
        raise RuntimeError(f"ffmpeg failed for {source.name}: {detail or 'unknown error'}")
    return target


def _video_note_error(source: Path, stderr: bytes) -> RuntimeError:
    detail = stderr.decode("utf-8", "replace").strip()[-400:]
    lower = detail.lower()
    if "matches no streams" in lower and "0:v" in lower:
        return RuntimeError(f"{source.name}: file has no video stream")
    return RuntimeError(
        f"ffmpeg failed to build a video note from {source.name}: {detail or 'unknown error'}"
    )


def to_video_note(
    source: Path,
    ffmpeg_path: str = "",
    workdir: Path | None = None,
    index: int = 0,
    *,
    timeout: float | None = None,
    probed: dict | None = None,
) -> Path:
    """Square-crop a video into an MP4 Telegram accepts as a round video note."""
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH; cannot build a video note")
    info = probed
    if info is None:
        ffprobe = find_ffprobe(ffmpeg_path)
        if ffprobe:
            info = probe_media(source, ffprobe)
    if info is not None and not info.get("has_video"):
        raise RuntimeError(f"{source.name}: file has no video stream")

    limit = ffmpeg_timeout() if timeout is None else timeout
    out_dir, created_dir = _prepare_output_dir(workdir)
    target = converted_target(out_dir, "circle", index)
    try:
        rc, _stdout, stderr = _run_subprocess(
            _video_note_ffmpeg_cmd(ffmpeg, source, target), timeout=limit
        )
    except subprocess.TimeoutExpired:
        _cleanup_failed_target(target, out_dir, created_dir)
        raise RuntimeError(
            f"ffmpeg timed out after {format_seconds(limit)}s for {source.name}"
        ) from None
    except BaseException:
        _cleanup_failed_target(target, out_dir, created_dir)
        raise
    if rc != 0 or not _target_is_valid(target):
        _cleanup_failed_target(target, out_dir, created_dir)
        raise _video_note_error(source, stderr)
    return target


async def to_video_note_async(
    source: Path,
    ffmpeg_path: str = "",
    workdir: Path | None = None,
    index: int = 0,
    *,
    timeout: float | None = None,
    probed: dict | None = None,
) -> Path:
    """Async non-blocking variant of to_video_note."""
    ffmpeg = _resolve_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH; cannot build a video note")
    info = probed
    if info is None:
        ffprobe = find_ffprobe(ffmpeg_path)
        if ffprobe:
            info = await probe_media_async(source, ffprobe)
    if info is not None and not info.get("has_video"):
        raise RuntimeError(f"{source.name}: file has no video stream")

    limit = ffmpeg_timeout() if timeout is None else timeout
    out_dir, created_dir = _prepare_output_dir(workdir)
    target = converted_target(out_dir, "circle", index)
    try:
        rc, _stdout, stderr = await _run_subprocess_async(
            _video_note_ffmpeg_cmd(ffmpeg, source, target), timeout=limit
        )
    except asyncio.TimeoutError:
        _cleanup_failed_target(target, out_dir, created_dir)
        raise RuntimeError(
            f"ffmpeg timed out after {format_seconds(limit)}s for {source.name}"
        ) from None
    except BaseException:
        _cleanup_failed_target(target, out_dir, created_dir)
        raise
    if rc != 0 or not _target_is_valid(target):
        _cleanup_failed_target(target, out_dir, created_dir)
        raise _video_note_error(source, stderr)
    return target


def target_value(entity, dialog_id: int) -> str:
    username = getattr(entity, "username", None)
    return f"@{username}" if username else str(dialog_id)


def target_kind(entity) -> str:
    from telethon.tl.types import Channel, Chat, User

    if getattr(entity, "bot", False):
        return "bot"
    if isinstance(entity, User):
        return "user"
    if isinstance(entity, Chat):
        return "group"
    if isinstance(entity, Channel):
        return "channel" if getattr(entity, "broadcast", False) else "group"
    return "unknown"


def chat_is_numeric(value: str | None) -> bool:
    """True for a (possibly negative) ASCII numeric chat id, e.g. "-1001234567890"."""
    text = (value or "").strip()
    return bool(_NUMERIC_CHAT_RE.fullmatch(text))


async def resolve_target(client, chat: str):
    """Resolve a username/link or a numeric id into a Telethon entity.

    Numeric ids must reach Telethon as ints: passing the string makes it look
    up a username and fails. If Telethon's cache does not know the id yet, the
    dialog list is scanned by marked dialog.id only (never unmarked entity.id,
    which collides across User, Chat, and Channel namespaces).
    """
    value = (chat or "").strip()
    if not value:
        raise ValueError("no chat/recipient configured")
    if not chat_is_numeric(value):
        return await client.get_entity(value)

    numeric = int(value)
    try:
        return await client.get_entity(numeric)
    except (ValueError, TypeError):
        pass
    async for dialog in client.iter_dialogs():
        if dialog.id == numeric:
            return getattr(dialog, "entity", None)
    raise ValueError(
        f"recipient {numeric} not found in this account's chats; "
        "open the chat once in Telegram and retry"
    )


def restrict_session_permissions(session: str) -> None:
    """Make the session database and SQLite sidecars private to the user."""
    if os.name == "nt":
        return
    session_path = normalize_session_path(session)
    for candidate in (
        session_path,
        Path(f"{session_path}-journal"),
        Path(f"{session_path}-wal"),
        Path(f"{session_path}-shm"),
        session_lock_path(session),
    ):
        try:
            os.chmod(candidate, 0o600)
        except OSError:
            pass


def _result_kind(voice: bool, circle: bool) -> str:
    if circle:
        return "circle"
    if voice:
        return "voice"
    return "document"


def file_event(
    path: Path | str,
    index: int,
    *,
    message_id: int | None = None,
    voice: bool = False,
    circle: bool = False,
    error: str | None = None,
) -> dict:
    """Progress line for one file, preserving the caller's original path string."""
    raw = str(path)
    payload = {
        "event": "file",
        "path": raw,
        "file": Path(raw).name,
        "index": index,
    }
    if error is None:
        payload["id"] = message_id
    else:
        payload["error"] = error
    payload["voice"] = bool(voice)
    payload["circle"] = bool(circle)
    return payload


def timed_out_text(timeout: float) -> str:
    return f"timed out after {format_seconds(timeout)}s"


def _is_error_named(error: BaseException, names: frozenset[str] | set[str]) -> bool:
    return any(cls.__name__ in names for cls in type(error).__mro__)


def is_fatal_send_error(error: BaseException) -> bool:
    """True for Telegram auth/permission/flood errors that should abort a batch."""
    return _is_error_named(error, FATAL_SEND_ERROR_NAMES)


async def send_file_with_timeout(
    client,
    entity,
    payload: Path,
    *,
    caption,
    voice_note: bool,
    video_note: bool,
    force_document: bool = False,
    attributes=None,
    timeout,
):
    kwargs = {
        "caption": caption,
        "voice_note": voice_note,
        "video_note": video_note,
        "force_document": force_document,
    }
    if attributes is not None:
        kwargs["attributes"] = attributes
    send = client.send_file(entity, str(payload), **kwargs)
    if timeout and timeout > 0:
        return await asyncio.wait_for(send, timeout=timeout)
    return await send


def user_payload(me) -> dict:
    name = " ".join(part for part in (me.first_name, me.last_name) if part) or (
        me.username or str(me.id)
    )
    return {"id": me.id, "name": name, "username": me.username or ""}


def make_client(args):
    from telethon import TelegramClient

    session_path = normalize_session_path(args.session)
    session_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt" and not session_path.exists():
        # Pre-create with 0o600 before SQLite opens it to avoid a world-readable window.
        try:
            fd = os.open(session_path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            os.close(fd)
        except OSError:
            pass
    return TelegramClient(str(session_path), args.api_id, args.api_hash)


async def _safe_disconnect(client, timeout: float = DISCONNECT_TIMEOUT) -> None:
    if client is None:
        return
    try:
        await asyncio.wait_for(client.disconnect(), timeout=timeout)
    except Exception:  # noqa: BLE001 - best-effort cleanup on failure path
        pass


async def connect_with_retry(
    client, attempts: int = 20, delay: float = 0.5, timeout: float = CONNECT_TIMEOUT
):
    async def connect_once():
        for attempt in range(attempts):
            try:
                await client.connect()
                return
            except Exception as error:  # noqa: BLE001 - only "database is locked" retries
                if "locked" not in str(error).lower() or attempt == attempts - 1:
                    raise
                await asyncio.sleep(delay)

    try:
        await asyncio.wait_for(connect_once(), timeout=timeout)
    except asyncio.TimeoutError:
        raise RuntimeError(f"connection timed out after {format_seconds(timeout)}s") from None


async def open_client(
    args, *, attempts: int = 20, delay: float = 0.5, timeout: float = CONNECT_TIMEOUT
):
    """Create and connect a Telethon client, retrying SQLite lock errors within timeout."""
    deadline = time.monotonic() + timeout
    client = None
    for attempt in range(attempts):
        try:
            client = make_client(args)
            break
        except Exception as error:  # noqa: BLE001 - only "database is locked" retries
            if "locked" not in str(error).lower() or attempt == attempts - 1:
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(
                    f"connection timed out after {format_seconds(timeout)}s"
                ) from None
            await asyncio.sleep(min(delay, remaining))

    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"connection timed out after {format_seconds(timeout)}s")
        await connect_with_retry(client, attempts=attempts, delay=delay, timeout=remaining)
    except BaseException:
        await _safe_disconnect(client)
        raise
    restrict_session_permissions(args.session)
    return client


async def whoami(args) -> int:
    payload: dict
    code = 0
    with SessionLock(args.session):
        client = await open_client(args)
        try:
            if not await client.is_user_authorized():
                payload = {"ok": False, "error": "not authorized"}
                code = 3
            else:
                me = await client.get_me()
                payload = {"ok": True, "user": user_payload(me), "session": args.session}
        finally:
            await asyncio.wait_for(client.disconnect(), timeout=DISCONNECT_TIMEOUT)
    emit(payload)
    return code


async def login_send_code(args) -> int:
    payload: dict
    code = 0
    with SessionLock(args.session):
        client = await open_client(args)
        try:
            sent = await client.send_code_request(args.login_send_code)
            payload = {
                "ok": True,
                "phone_hash": sent.phone_code_hash,
                "code_type": type(sent.type).__name__,
            }
        except Exception as error:  # noqa: BLE001 - surfaced to the UI
            payload = {"ok": False, "error": str(error)}
            code = 1
        finally:
            await asyncio.wait_for(client.disconnect(), timeout=DISCONNECT_TIMEOUT)
    emit(payload)
    return code


async def login_code(args) -> int:
    payload: dict
    code = 0
    with SessionLock(args.session):
        client = await open_client(args)
        try:
            await client.sign_in(
                phone=args.login_send_code,
                code=args.login_code,
                phone_code_hash=args.phone_hash,
            )
            me = await client.get_me()
            payload = {"ok": True, "user": user_payload(me)}
            code = 0
        except Exception as error:  # noqa: BLE001 - surfaced to the UI
            if _is_error_named(error, {"SessionPasswordNeededError"}):
                payload = {"ok": False, "needs_password": True}
                code = 0
            else:
                payload = {"ok": False, "error": str(error)}
                code = 1
        finally:
            await asyncio.wait_for(client.disconnect(), timeout=DISCONNECT_TIMEOUT)
    emit(payload)
    return code


async def login_password(args) -> int:
    payload: dict
    code = 0
    with SessionLock(args.session):
        client = await open_client(args)
        try:
            await client.sign_in(password=args.login_password)
            me = await client.get_me()
            payload = {"ok": True, "user": user_payload(me)}
            code = 0
        except Exception as error:  # noqa: BLE001 - surfaced to the UI
            payload = {"ok": False, "error": str(error)}
            code = 1
        finally:
            await asyncio.wait_for(client.disconnect(), timeout=DISCONNECT_TIMEOUT)
    emit(payload)
    return code


async def list_targets(args: argparse.Namespace) -> int:
    payload: dict
    code = 0
    with SessionLock(args.session):
        client = await open_client(args)
        try:
            if not await client.is_user_authorized():
                payload = {"ok": False, "error": "session is not authorized"}
                code = 3
            else:
                targets = []
                seen = set()
                async for dialog in client.iter_dialogs(limit=args.limit):
                    value = target_value(dialog.entity, dialog.id)
                    if value in seen:
                        continue
                    seen.add(value)
                    targets.append(
                        {
                            "value": value,
                            "name": dialog.name or value,
                            "kind": target_kind(dialog.entity),
                        }
                    )
                payload = {"ok": True, "targets": targets}
        finally:
            await asyncio.wait_for(client.disconnect(), timeout=DISCONNECT_TIMEOUT)

    emit(payload)
    return code


def _planned_flags(path: Path, args: argparse.Namespace) -> tuple[bool, bool]:
    """Quick extension-based (is_voice, is_circle) estimate without spawning ffprobe."""
    if args.document:
        return False, False
    if args.voice:
        return True, False
    suffix = path.suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        return (False, True) if args.circle else (suffix in AUDIO_EXTENSIONS, False)
    if suffix in AUDIO_EXTENSIONS:
        return True, False
    return False, False


def _abort_remaining(
    items: list[tuple[str, Path]],
    start_index: int,
    args: argparse.Namespace,
    detail: str,
    results: list[dict],
) -> None:
    for rem_index, (rem_raw, rem_path) in enumerate(items[start_index:], start=start_index):
        rem_voice, rem_circle = _planned_flags(rem_path, args)
        results.append(
            {
                "path": rem_raw,
                "file": rem_path.name,
                "index": rem_index,
                "kind": _result_kind(rem_voice, rem_circle),
                "error": detail,
                "voice": rem_voice,
                "circle": rem_circle,
            }
        )
        emit(
            file_event(
                rem_raw,
                rem_index,
                voice=rem_voice,
                circle=rem_circle,
                error=detail,
            )
        )


async def run(args: argparse.Namespace) -> int:
    items = [(raw, Path(raw).expanduser()) for raw in args.paths]
    missing = [raw for raw, path in items if not path.is_file()]
    if missing:
        emit({"ok": False, "error": f"file not found: {', '.join(missing)}"})
        return 2

    ffmpeg_arg = args.ffmpeg or ""
    ffprobe_path = find_ffprobe(ffmpeg_arg)
    ffmpeg_bin = _resolve_ffmpeg(ffmpeg_arg)

    results: list[dict] = []
    early_payload: dict | None = None
    early_code = 0
    workdir: Path | None = None

    with SessionLock(args.session):
        client = await open_client(args)
        try:
            if not await client.is_user_authorized():
                early_payload = {"ok": False, "error": "session is not authorized"}
                early_code = 3
            else:
                try:
                    entity = await resolve_target(client, args.chat)
                except Exception as error:  # noqa: BLE001 - surfaced to the UI
                    early_payload = {"ok": False, "error": str(error)}
                    early_code = 1

            if early_payload is None:
                workdir = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
                for index, (raw_path, path) in enumerate(items):
                    suffix = path.suffix.lower()
                    is_circle = False
                    is_voice = False
                    payload = path
                    probed_source: dict | None = None
                    try:
                        if args.document:
                            is_circle = False
                            is_voice = False
                        elif args.voice:
                            is_circle = False
                            is_voice = True
                        elif suffix in VIDEO_EXTENSIONS:
                            if ffprobe_path:
                                probed_source = await probe_media_async(path, ffprobe_path)
                            if probed_source is not None and not probed_source["has_video"]:
                                if probed_source["has_audio"]:
                                    is_voice = True
                                elif args.circle:
                                    raise RuntimeError(f"{path.name}: file has no video stream")
                            else:
                                if args.circle:
                                    is_circle = True
                                elif suffix in AUDIO_EXTENSIONS and probed_source is None:
                                    is_voice = True
                        elif suffix in AUDIO_EXTENSIONS:
                            is_voice = True

                        force_document = bool(args.document or (not is_voice and not is_circle))

                        if is_circle:
                            payload = await to_video_note_async(
                                path, ffmpeg_arg, workdir, index, probed=probed_source
                            )
                        elif is_voice:
                            payload = await prepare_voice_source_async(
                                path, ffmpeg_arg, workdir, index, probed=probed_source
                            )

                        attributes = None
                        if is_circle or is_voice:
                            duration = await probe_duration_async(payload, ffprobe_path)
                            waveform = None
                            if is_voice and ffmpeg_bin:
                                waveform = await compute_voice_waveform_async(
                                    payload, ffmpeg_arg, duration=duration
                                )
                            attributes = build_media_attributes(
                                voice_note=is_voice,
                                video_note=is_circle,
                                duration=duration,
                                waveform=waveform,
                            )

                        message = await send_file_with_timeout(
                            client,
                            entity,
                            payload,
                            caption=args.caption or None,
                            voice_note=is_voice,
                            video_note=is_circle,
                            force_document=force_document,
                            attributes=attributes,
                            timeout=args.timeout,
                        )
                        results.append(
                            {
                                "path": raw_path,
                                "file": path.name,
                                "index": index,
                                "kind": _result_kind(is_voice, is_circle),
                                "id": message.id,
                                "voice": is_voice,
                                "circle": is_circle,
                            }
                        )
                        emit(
                            file_event(
                                raw_path,
                                index,
                                message_id=message.id,
                                voice=is_voice,
                                circle=is_circle,
                            )
                        )
                    except asyncio.TimeoutError:
                        detail = timed_out_text(args.timeout)
                        results.append(
                            {
                                "path": raw_path,
                                "file": path.name,
                                "index": index,
                                "kind": _result_kind(is_voice, is_circle),
                                "error": detail,
                                "voice": is_voice,
                                "circle": is_circle,
                            }
                        )
                        emit(
                            file_event(
                                raw_path, index, voice=is_voice, circle=is_circle, error=detail
                            )
                        )
                        is_connected = getattr(client, "is_connected", None)
                        if callable(is_connected) and not is_connected():
                            _abort_remaining(items, index + 1, args, detail, results)
                            break
                    except Exception as error:  # noqa: BLE001 - report per file or abort if fatal
                        detail = str(error)
                        results.append(
                            {
                                "path": raw_path,
                                "file": path.name,
                                "index": index,
                                "kind": _result_kind(is_voice, is_circle),
                                "error": detail,
                                "voice": is_voice,
                                "circle": is_circle,
                            }
                        )
                        emit(
                            file_event(
                                raw_path, index, voice=is_voice, circle=is_circle, error=detail
                            )
                        )
                        if is_fatal_send_error(error):
                            _abort_remaining(items, index + 1, args, detail, results)
                            break
                    finally:
                        if payload != path:
                            try:
                                payload.unlink(missing_ok=True)
                            except OSError:
                                pass
        finally:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=DISCONNECT_TIMEOUT)
            finally:
                if workdir is not None:
                    shutil.rmtree(workdir, ignore_errors=True)

    if early_payload is not None:
        emit(early_payload)
        return early_code

    failed = [item for item in results if "error" in item]
    emit({"ok": not failed, "results": results})
    return 0 if not failed else 1


def _env_int(environ, name: str) -> int | None:
    raw = (environ.get(name) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _env_seconds(environ, name: str, default: float) -> float:
    raw = (environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default


def build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(description="VoiceDrop Telegram backend", allow_abbrev=False)
    parser.add_argument("--session", required=True, help="Telethon session path")
    parser.add_argument("--api-id", type=int, help="Telegram API id (or VOICEDROP_API_ID)")
    parser.add_argument("--api-hash", help="Telegram API hash (or VOICEDROP_API_HASH)")
    parser.add_argument("--chat", help="username, @username, phone invite link, or numeric id")
    parser.add_argument("--caption", default="")
    parser.add_argument("--ffmpeg", default="", help="explicit ffmpeg path")
    parser.add_argument("--voice", action="store_true", help="force voice note for every file")
    parser.add_argument("--document", action="store_true", help="force document for every file")
    parser.add_argument("--circle", action="store_true", help="send videos as round video notes")
    parser.add_argument("--list-targets", action="store_true", help="print recent chats as JSON")
    parser.add_argument("--whoami", action="store_true")
    parser.add_argument("--login-send-code", metavar="PHONE")
    parser.add_argument("--login-code", metavar="CODE")
    parser.add_argument("--phone-hash", metavar="HASH")
    parser.add_argument(
        "--login-2fa",
        action="store_true",
        help="complete 2FA using the password from VOICEDROP_2FA",
    )
    parser.add_argument("--login-password", metavar="PASSWORD", help="2FA password (manual use)")
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="per-file upload timeout; default from VOICEDROP_UPLOAD_TIMEOUT or 900, 0 disables",
    )
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("paths", nargs="*")
    return parser


def parse_args(argv=None, environ=None) -> argparse.Namespace:
    """Parse the CLI, filling credentials and timeouts from the environment."""
    environment = os.environ if environ is None else environ
    args = build_parser().parse_args(argv)
    if args.api_id is None:
        args.api_id = _env_int(environment, "VOICEDROP_API_ID")
    args.api_hash = (args.api_hash or environment.get("VOICEDROP_API_HASH") or "").strip() or None
    if args.timeout is None:
        args.timeout = _env_seconds(environment, "VOICEDROP_UPLOAD_TIMEOUT", DEFAULT_UPLOAD_TIMEOUT)
    elif not math.isfinite(args.timeout) or args.timeout < 0:
        raise CLIError("--timeout must be a non-negative number")
    if args.limit <= 0:
        raise CLIError("--limit must be positive")
    if args.login_2fa and args.login_password is None:
        pwd = environment.get("VOICEDROP_2FA")
        if pwd:
            args.login_password = pwd
    return args


async def dispatch(args: argparse.Namespace) -> int:
    if args.whoami:
        return await whoami(args)
    if args.login_code is not None:
        code = args.login_code.strip()
        if not code:
            emit({"ok": False, "error": "--login-code cannot be empty"})
            return 2
        if not args.login_send_code or not args.phone_hash:
            emit({"ok": False, "error": "--login-code needs --login-send-code and --phone-hash"})
            return 2
        args.login_code = code
        return await login_code(args)
    if args.login_send_code is not None:
        if not args.login_send_code.strip():
            emit({"ok": False, "error": "--login-send-code cannot be empty"})
            return 2
        return await login_send_code(args)
    if args.login_2fa or args.login_password is not None:
        if not args.login_password:
            emit({"ok": False, "error": "2FA password not provided; set VOICEDROP_2FA"})
            return 2
        return await login_password(args)
    if args.list_targets:
        return await list_targets(args)
    if not args.chat or not args.paths:
        emit(
            {
                "ok": False,
                "error": "--chat and at least one path are required unless a login/query mode is used",
            }
        )
        return 2
    return await run(args)


def main(argv=None) -> int:
    try:
        args = parse_args(argv)
    except CLIError as error:
        emit({"ok": False, "error": str(error)})
        return 2
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        if code == 0:
            return 0
        emit({"ok": False, "error": str(exc.code) if exc.code else "invalid arguments"})
        return 2

    if not args.api_id or args.api_id <= 0 or not args.api_hash:
        emit(
            {
                "ok": False,
                "error": "missing Telegram API credentials: pass --api-id/--api-hash "
                "or set VOICEDROP_API_ID/VOICEDROP_API_HASH",
            }
        )
        return 2
    try:
        return asyncio.run(dispatch(args))
    except Exception as error:  # noqa: BLE001 - the UI always expects one JSON object
        emit({"ok": False, "error": str(error)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
