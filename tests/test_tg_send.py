"""Unit tests for tg_send.py (stdlib only; no network, no telethon required)."""

import asyncio
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tg_send  # noqa: E402 - needs the path fix above


def _make_ogg_page(
    payload: bytes,
    *,
    header_type: int = 0,
    granule: int = 0,
    serial: int = 0x11223344,
    seq: int = 0,
    version: int = 0,
) -> bytes:
    """Build a syntactically valid Ogg page for pure-Python parser tests."""
    segments = []
    remaining = len(payload)
    while remaining >= 255:
        segments.append(255)
        remaining -= 255
    segments.append(remaining)
    header = struct.pack(
        "<4sBBqIIIB",
        b"OggS",
        version,
        header_type,
        granule,
        serial,
        seq,
        0,  # CRC unused by structural parser
        len(segments),
    )
    return header + bytes(segments) + payload


def _make_opus_head(*, version: int = 1, channels: int = 1, pre_skip: int = 312) -> bytes:
    return struct.pack("<8sBBHIhB", b"OpusHead", version, channels, pre_skip, 48000, 0, 0)


def _make_valid_ogg_opus(
    *, duration_seconds: float = 2.5, pre_skip: int = 312, serial: int = 0x12345678
) -> bytes:
    head_page = _make_ogg_page(
        _make_opus_head(pre_skip=pre_skip),
        header_type=0x02,
        granule=0,
        serial=serial,
        seq=0,
    )
    tags_page = _make_ogg_page(
        b"OpusTags" + struct.pack("<I", 4) + b"test" + struct.pack("<I", 0),
        header_type=0x00,
        granule=0,
        serial=serial,
        seq=1,
    )
    granule = pre_skip + int(round(duration_seconds * 48000))
    audio_page = _make_ogg_page(
        b"\xf8\xff\xfe" + b"\x00" * 16,
        header_type=0x04,
        granule=granule,
        serial=serial,
        seq=2,
    )
    return head_page + tags_page + audio_page


def _fake_telethon_modules():
    """Return fake telethon.tl.types classes for attribute assertions without telethon."""
    telethon_mod = ModuleType("telethon")
    tl_mod = ModuleType("telethon.tl")
    types_mod = ModuleType("telethon.tl.types")

    class DocumentAttributeAudio:
        def __init__(self, duration, voice=None, title=None, performer=None, waveform=None):
            self.duration = duration
            self.voice = voice
            self.title = title
            self.performer = performer
            self.waveform = waveform

    class DocumentAttributeVideo:
        def __init__(self, duration, w, h, round_message=None, supports_streaming=None):
            self.duration = duration
            self.w = w
            self.h = h
            self.round_message = round_message
            self.supports_streaming = supports_streaming

    types_mod.DocumentAttributeAudio = DocumentAttributeAudio
    types_mod.DocumentAttributeVideo = DocumentAttributeVideo
    tl_mod.types = types_mod
    telethon_mod.tl = tl_mod
    return {
        "telethon": telethon_mod,
        "telethon.tl": tl_mod,
        "telethon.tl.types": types_mod,
    }


def _capture_json_lines(func, *args, **kwargs):
    buf = io.StringIO()
    with redirect_stdout(buf):
        result = func(*args, **kwargs)
    lines = [line for line in buf.getvalue().splitlines() if line.strip()]
    return result, [json.loads(line) for line in lines]


class ExtensionsCanonicalTest(unittest.TestCase):
    def test_canonical_audio_extensions(self):
        self.assertEqual(
            tg_send.AUDIO_EXTENSIONS,
            {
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
            },
        )

    def test_canonical_video_and_opus_extensions(self):
        self.assertEqual(
            tg_send.VIDEO_EXTENSIONS,
            {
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
            },
        )
        self.assertEqual(tg_send.OPUS_EXTENSIONS, {".ogg", ".oga", ".opus"})


class ChatIsNumericTest(unittest.TestCase):
    def test_numeric_ids(self):
        for value in ("123", " 123 ", "-1001234567890", "0", "-0"):
            self.assertTrue(tg_send.chat_is_numeric(value), value)

    def test_non_numeric_values(self):
        for value in (
            "@durov",
            "durov",
            "",
            "   ",
            "-",
            "--123",
            "+123",
            "12 34",
            "1.5",
            "12a",
            "²",
            "١٢٣",
            None,
        ):
            self.assertFalse(tg_send.chat_is_numeric(value), repr(value))


class VoicePlanTest(unittest.TestCase):
    def test_opus_in_ogg_container_is_sent_as_is(self):
        for extension in (".ogg", ".oga", ".opus", ".OGG"):
            self.assertEqual(tg_send.voice_plan(extension, "opus", False), "send", extension)
            self.assertEqual(tg_send.voice_plan(extension, "OPUS", True), "send", extension)

    def test_vorbis_ogg_is_transcoded(self):
        self.assertEqual(tg_send.voice_plan(".ogg", "vorbis", True), "transcode")

    def test_missing_probe_is_transcoded(self):
        self.assertEqual(tg_send.voice_plan(".ogg", None, True), "transcode")

    def test_other_audio_is_transcoded(self):
        for extension in (".mp3", ".wav", ".m4a", ".flac"):
            self.assertEqual(tg_send.voice_plan(extension, None, True), "transcode", extension)

    def test_without_ffmpeg_it_fails(self):
        self.assertEqual(tg_send.voice_plan(".ogg", "vorbis", False), "fail")
        self.assertEqual(tg_send.voice_plan(".ogg", None, False), "fail")
        self.assertEqual(tg_send.voice_plan(".mp3", None, False), "fail")


class OggOpusInspectionTest(unittest.TestCase):
    def test_valid_single_stream_ogg_opus_and_duration(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "voice.opus"
            path.write_bytes(_make_valid_ogg_opus(duration_seconds=3.25, pre_skip=312))
            info = tg_send.inspect_ogg_opus(path)
            self.assertIsNotNone(info)
            self.assertEqual(info["codec"], "opus")
            self.assertAlmostEqual(info["duration"], 3.25, places=4)
            self.assertEqual(tg_send.probe_audio_codec(path, ""), "opus")
            self.assertAlmostEqual(tg_send.probe_duration(path, ""), 3.25, places=4)

    def test_skips_minus_one_granule_eos_page_for_duration(self):
        serial = 0xABCDEF01
        data = (
            _make_ogg_page(_make_opus_head(pre_skip=480), header_type=0x02, granule=0, serial=serial, seq=0)
            + _make_ogg_page(b"OpusTags" + b"\x00" * 12, header_type=0x00, granule=0, serial=serial, seq=1)
            + _make_ogg_page(b"\xf8\xff\xfe", header_type=0x00, granule=480 + 96000, serial=serial, seq=2)
            + _make_ogg_page(b"\x00", header_type=0x04, granule=-1, serial=serial, seq=3)
        )
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "voice.ogg"
            path.write_bytes(data)
            info = tg_send.inspect_ogg_opus(path)
            self.assertIsNotNone(info)
            self.assertAlmostEqual(info["duration"], 2.0, places=4)

    def test_rejects_vorbis_webm_and_multiplexed_ogg(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)

            vorbis = d / "vorbis.ogg"
            vorbis.write_bytes(
                _make_ogg_page(b"\x01vorbis" + b"\x00" * 23, header_type=0x02, serial=1, seq=0)
                + _make_ogg_page(b"\x03vorbis" + b"\x00" * 16, header_type=0x04, serial=1, seq=1)
            )
            self.assertIsNone(tg_send.inspect_ogg_opus(vorbis))
            self.assertIsNone(tg_send.probe_audio_codec(vorbis, ""))

            webm = d / "fake.opus"
            webm.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 100)
            self.assertIsNone(tg_send.inspect_ogg_opus(webm))
            self.assertIsNone(tg_send.probe_audio_codec(webm, ""))

            # Multiplexed Ogg: OpusHead BOS followed by Theora BOS
            muxed = d / "muxed.ogg"
            muxed.write_bytes(
                _make_ogg_page(_make_opus_head(), header_type=0x02, serial=1, seq=0)
                + _make_ogg_page(b"\x80theora" + b"\x00" * 35, header_type=0x02, serial=2, seq=0)
                + _make_ogg_page(b"OpusTags" + b"\x00" * 8, header_type=0x04, serial=1, seq=1)
            )
            self.assertIsNone(tg_send.inspect_ogg_opus(muxed))

            # Trailing non-Ogg garbage after BOS page
            corrupt = d / "corrupt.ogg"
            corrupt.write_bytes(
                _make_ogg_page(_make_opus_head(), header_type=0x02, serial=1, seq=0)
                + b"NOT_AN_OGG_PAGE_AT_ALL" * 3
            )
            self.assertIsNone(tg_send.inspect_ogg_opus(corrupt))

            # Invalid OpusHead version (major nibble != 0) or 0 channels
            bad_ver = d / "badver.opus"
            bad_ver.write_bytes(
                _make_ogg_page(_make_opus_head(version=0x10), header_type=0x02, serial=1, seq=0)
            )
            self.assertIsNone(tg_send.inspect_ogg_opus(bad_ver))

            bad_ch = d / "badch.opus"
            bad_ch.write_bytes(
                _make_ogg_page(_make_opus_head(channels=0), header_type=0x02, serial=1, seq=0)
            )
            self.assertIsNone(tg_send.inspect_ogg_opus(bad_ch))

    def test_prepare_voice_source_passthrough_without_ffmpeg(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            opus = d / "ok.ogg"
            opus.write_bytes(_make_valid_ogg_opus(duration_seconds=1.5))
            vorbis = d / "v.ogg"
            vorbis.write_bytes(
                _make_ogg_page(b"\x01vorbis" + b"\x00" * 23, header_type=0x02, serial=1, seq=0)
            )
            with mock.patch.object(tg_send, "_which_no_cwd", return_value=""):
                self.assertEqual(tg_send.prepare_voice_source(opus, ""), opus)
                with self.assertRaises(RuntimeError) as raised:
                    tg_send.prepare_voice_source(vorbis, "")
                self.assertIn("not Opus", str(raised.exception))


class FindFfprobeAndProbeTest(unittest.TestCase):
    def test_find_ffprobe_bare_ffmpeg_does_not_hijack_cwd(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            cwd_dir = root / "cwd"
            bin_dir = root / "bin"
            cwd_dir.mkdir()
            bin_dir.mkdir()
            probe_name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
            ffmpeg_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"

            decoy = cwd_dir / probe_name
            decoy.write_bytes(b"decoy")
            real_ffmpeg = bin_dir / ffmpeg_name
            real_ffmpeg.write_bytes(b"ffmpeg")
            real_ffprobe = bin_dir / probe_name
            real_ffprobe.write_bytes(b"ffprobe")

            old_cwd = os.getcwd()
            try:
                os.chdir(cwd_dir)
                with mock.patch.object(
                    tg_send,
                    "_which_no_cwd",
                    side_effect=lambda name: str(real_ffmpeg) if "ffmpeg" in name else "",
                ):
                    found = tg_send.find_ffprobe("ffmpeg")
                self.assertEqual(Path(found).resolve(), real_ffprobe.resolve())
                self.assertNotEqual(Path(found).resolve(), decoy.resolve())
            finally:
                os.chdir(old_cwd)

    def test_find_ffprobe_explicit_path_checks_sibling_first(self):
        with tempfile.TemporaryDirectory() as raw:
            bin_dir = Path(raw) / "portable"
            bin_dir.mkdir()
            probe_name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
            sibling = bin_dir / probe_name
            sibling.write_bytes(b"probe")
            found = tg_send.find_ffprobe(str(bin_dir / "ffmpeg"))
            self.assertEqual(Path(found), sibling)

    def test_probe_audio_codec_rejects_non_ogg_and_ogg_with_video_and_uses_resolved_dash_path(self):
        with tempfile.TemporaryDirectory() as raw:
            source = Path(raw) / "-dash.opus"
            source.write_bytes(b"placeholder")
            captured = {}

            def fake_run(cmd, **kwargs):
                captured["cmd"] = cmd
                captured["kwargs"] = kwargs
                payload = {
                    "format": {"format_name": "matroska,webm", "duration": "4.2"},
                    "streams": [{"codec_type": "audio", "codec_name": "opus"}],
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload).encode(), stderr=b"")

            with mock.patch.dict(
                os.environ,
                {
                    "VOICEDROP_API_ID": "999",
                    "VOICEDROP_API_HASH": "secret-hash",
                    "VOICEDROP_2FA": "secret-2fa",
                },
            ):
                with mock.patch("subprocess.run", side_effect=fake_run):
                    codec = tg_send.probe_audio_codec(source, "/bin/ffprobe")

            self.assertIsNone(codec)
            self.assertIn("-i", captured["cmd"])
            self.assertEqual(
                captured["cmd"][captured["cmd"].index("-i") + 1],
                str(source.resolve()),
            )
            self.assertEqual(captured["kwargs"]["stdin"], subprocess.DEVNULL)
            self.assertEqual(captured["kwargs"]["timeout"], tg_send.FFPROBE_TIMEOUT)
            child_env_keys = {k.upper() for k in captured["kwargs"]["env"]}
            self.assertNotIn("VOICEDROP_API_ID", child_env_keys)
            self.assertNotIn("VOICEDROP_API_HASH", child_env_keys)
            self.assertNotIn("VOICEDROP_2FA", child_env_keys)
            if os.name == "nt":
                self.assertEqual(
                    captured["kwargs"].get("creationflags"), subprocess.CREATE_NO_WINDOW
                )

            # Ogg container with Opus + Theora video must also be rejected for passthrough
            def fake_ogg_with_video(cmd, **kwargs):
                payload = {
                    "format": {"format_name": "ogg", "duration": "4.2"},
                    "streams": [
                        {"codec_type": "video", "codec_name": "theora"},
                        {"codec_type": "audio", "codec_name": "opus"},
                    ],
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload).encode(), stderr=b"")

            with mock.patch("subprocess.run", side_effect=fake_ogg_with_video):
                self.assertIsNone(tg_send.probe_audio_codec(source, "/bin/ffprobe"))

            # Pure Ogg/Opus returns "opus"
            def fake_pure_ogg(cmd, **kwargs):
                payload = {
                    "format": {"format_name": "ogg", "duration": "4.2"},
                    "streams": [{"codec_type": "audio", "codec_name": "opus"}],
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload).encode(), stderr=b"")

            with mock.patch("subprocess.run", side_effect=fake_pure_ogg):
                self.assertEqual(tg_send.probe_audio_codec(source, "/bin/ffprobe"), "opus")

    def test_probe_media_distinguishes_attached_pic_from_real_video(self):
        payload = {
            "format": {"format_name": "mp3", "duration": "10.5"},
            "streams": [
                {"codec_type": "audio", "codec_name": "mp3"},
                {
                    "codec_type": "video",
                    "codec_name": "mjpeg",
                    "disposition": {"attached_pic": 1},
                },
            ],
        }
        fake = SimpleNamespace(returncode=0, stdout=json.dumps(payload).encode(), stderr=b"")
        with mock.patch("subprocess.run", return_value=fake):
            info = tg_send.probe_media(Path("song.mp3"), "/bin/ffprobe")
        self.assertIsNotNone(info)
        self.assertTrue(info["has_audio"])
        self.assertFalse(info["has_video"])
        self.assertTrue(info["any_video"])
        self.assertAlmostEqual(info["duration"], 10.5)


class TranscodeAndVideoNoteTest(unittest.TestCase):
    def test_transcode_to_opus_flags_and_cleanup_on_failure(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            src = d / "-song.mp3"
            src.write_bytes(b"mp3")
            seen = {}

            def fake_ok(cmd, **kwargs):
                seen["cmd"] = cmd
                seen["kwargs"] = kwargs
                Path(cmd[-1]).write_bytes(b"ogg-bytes")
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            with mock.patch.dict(os.environ, {"VOICEDROP_2FA": "top-secret"}):
                with mock.patch("subprocess.run", side_effect=fake_ok):
                    out = tg_send.transcode_to_opus(src, "/bin/ffmpeg", workdir=d, index=0)

            self.assertEqual(out.name, "voice-0.ogg")
            cmd = seen["cmd"]
            for flag in ("-nostdin", "-vn", "-sn", "-dn", "-f"):
                self.assertIn(flag, cmd)
            self.assertEqual(cmd[cmd.index("-map") + 1], "0:a:0")
            self.assertEqual(cmd[cmd.index("-f") + 1], "ogg")
            self.assertEqual(cmd[cmd.index("-i") + 1], str(src.resolve()))
            self.assertEqual(seen["kwargs"]["stdin"], subprocess.DEVNULL)
            self.assertNotIn("VOICEDROP_2FA", {k.upper() for k in seen["kwargs"]["env"]})

            # Non-zero exit unlinks partial target
            def fake_fail(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(b"partial")
                return SimpleNamespace(returncode=1, stdout=b"", stderr=b"encoder error")

            with mock.patch("subprocess.run", side_effect=fake_fail):
                with self.assertRaises(RuntimeError) as raised:
                    tg_send.transcode_to_opus(src, "/bin/ffmpeg", workdir=d, index=1)
            self.assertIn("encoder error", str(raised.exception))
            self.assertFalse((d / "voice-1.ogg").exists())

            # TimeoutExpired unlinks partial target
            def fake_timeout(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(b"partial")
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

            with mock.patch("subprocess.run", side_effect=fake_timeout):
                with self.assertRaises(RuntimeError) as raised:
                    tg_send.transcode_to_opus(src, "/bin/ffmpeg", workdir=d, index=2, timeout=5)
            self.assertIn("timed out after 5s", str(raised.exception))
            self.assertFalse((d / "voice-2.ogg").exists())

    def test_transcode_without_workdir_uses_private_subdir(self):
        with tempfile.TemporaryDirectory() as raw:
            src = Path(raw) / "a.wav"
            src.write_bytes(b"wav")

            def fake_ok(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(b"ogg")
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            with mock.patch("subprocess.run", side_effect=fake_ok):
                out = tg_send.transcode_to_opus(src, "/bin/ffmpeg", workdir=None, index=0)
            try:
                self.assertNotEqual(out.parent.resolve(), Path(tempfile.gettempdir()).resolve())
                self.assertTrue(out.parent.name.startswith(tg_send.TEMP_PREFIX))
            finally:
                out.unlink(missing_ok=True)
                out.parent.rmdir()

    def test_to_video_note_flags_sar_and_audio_only_rejection(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            vid = d / "clip.mp4"
            vid.write_bytes(b"mp4")
            seen = {}

            def fake_ok(cmd, **kwargs):
                seen["cmd"] = cmd
                Path(cmd[-1]).write_bytes(b"circle-bytes")
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            probed_video = {
                "formats": {"mp4"},
                "audio_codec": "aac",
                "has_audio": True,
                "has_video": True,
                "any_video": True,
                "duration": 5.0,
            }
            with mock.patch("subprocess.run", side_effect=fake_ok):
                out = tg_send.to_video_note(vid, "/bin/ffmpeg", workdir=d, index=0, probed=probed_video)

            self.assertEqual(out.name, "circle-0.mp4")
            cmd = seen["cmd"]
            self.assertIn("-nostdin", cmd)
            self.assertIn("-sn", cmd)
            self.assertIn("-dn", cmd)
            self.assertIn("0:v:0", cmd)
            self.assertIn("0:a:0?", cmd)
            vf = cmd[cmd.index("-vf") + 1]
            self.assertEqual(
                vf,
                "scale=trunc(iw*sar/2)*2:ih,crop='min(iw,ih)':'min(iw,ih)',scale=480:480:flags=lanczos,setsar=1",
            )

            # Audio-only probed input fails cleanly without invoking ffmpeg
            probed_audio_only = {
                "formats": {"webm"},
                "audio_codec": "opus",
                "has_audio": True,
                "has_video": False,
                "any_video": False,
                "duration": 5.0,
            }
            with mock.patch("subprocess.run") as run_mock:
                with self.assertRaises(RuntimeError) as raised:
                    tg_send.to_video_note(vid, "/bin/ffmpeg", workdir=d, index=1, probed=probed_audio_only)
            self.assertIn("file has no video stream", str(raised.exception))
            run_mock.assert_not_called()

    def test_async_subprocess_does_not_block_loop_and_kills_on_timeout(self):
        async def exercise():
            ticks = 0

            async def ticker():
                nonlocal ticks
                for _ in range(4):
                    await asyncio.sleep(0.03)
                    ticks += 1

            cmd = [sys.executable, "-c", "import time; time.sleep(10)"]
            t = asyncio.create_task(ticker())
            start = time.monotonic()
            with self.assertRaises(asyncio.TimeoutError):
                await tg_send._run_subprocess_async(cmd, timeout=0.18)
            elapsed = time.monotonic() - start
            await t
            return ticks, elapsed

        ticks, elapsed = asyncio.run(exercise())
        self.assertGreaterEqual(ticks, 2)
        self.assertLess(elapsed, 2.0)


class WaveformAndAttributesTest(unittest.TestCase):
    def test_pack_waveform_5bit_roundtrip(self):
        samples = [(i * 7) % 32 for i in range(100)]
        packed = tg_send.pack_waveform(samples)
        self.assertEqual(len(packed), 63)

        # Unpack and verify every 5-bit value
        unpacked = []
        for i in range(100):
            bit_pos = i * 5
            byte_idx = bit_pos // 8
            bit_offset = bit_pos % 8
            val = (packed[byte_idx] >> bit_offset) & 0x1F
            if bit_offset > 3:
                val |= (packed[byte_idx + 1] << (8 - bit_offset)) & 0x1F
            unpacked.append(val)
        self.assertEqual(unpacked, samples)

    def test_pcm_to_waveform_variants(self):
        self.assertIsNone(tg_send.pcm_to_waveform(b""))
        # Silence -> 63 zero bytes
        silence = struct.pack("<200h", *([0] * 200))
        wf_silent = tg_send.pcm_to_waveform(silence)
        self.assertEqual(wf_silent, b"\x00" * 63)
        # Ramp -> 63 non-zero bytes
        ramp = struct.pack("<200h", *[int((i / 199) * 30000) for i in range(200)])
        wf_ramp = tg_send.pcm_to_waveform(ramp)
        self.assertEqual(len(wf_ramp), 63)
        self.assertTrue(any(wf_ramp))
        # Short clip (<100 samples)
        short = struct.pack("<10h", *([10000] * 10))
        wf_short = tg_send.pcm_to_waveform(short)
        self.assertEqual(len(wf_short), 63)

    def test_build_media_attributes_voice_and_video(self):
        fake_mods = _fake_telethon_modules()
        with mock.patch.dict(sys.modules, fake_mods):
            wf = b"\x11" * 63
            voice_attrs = tg_send.build_media_attributes(
                voice_note=True, video_note=False, duration=12.6, waveform=wf
            )
            self.assertEqual(len(voice_attrs), 1)
            self.assertEqual(voice_attrs[0].duration, 13)
            self.assertIs(voice_attrs[0].voice, True)
            self.assertEqual(voice_attrs[0].waveform, wf)

            video_attrs = tg_send.build_media_attributes(
                voice_note=False, video_note=True, duration=0.4
            )
            self.assertEqual(len(video_attrs), 1)
            self.assertEqual(video_attrs[0].duration, 1)
            self.assertEqual(video_attrs[0].w, tg_send.VIDEO_NOTE_EDGE)
            self.assertEqual(video_attrs[0].h, tg_send.VIDEO_NOTE_EDGE)
            self.assertIs(video_attrs[0].round_message, True)
            self.assertIs(video_attrs[0].supports_streaming, True)

            self.assertIsNone(
                tg_send.build_media_attributes(voice_note=False, video_note=False, duration=5.0)
            )


class EmitAndStreamingTest(unittest.TestCase):
    def test_emit_handles_lone_surrogates_and_flushes(self):
        buf = io.StringIO()
        flushed = False
        orig_flush = buf.flush

        def tracking_flush():
            nonlocal flushed
            flushed = True
            orig_flush()

        buf.flush = tracking_flush
        with redirect_stdout(buf):
            tg_send.emit({"ok": True, "path": "bad\udcffname.mp3", "title": "Привет"})
        self.assertTrue(flushed)
        raw_out = buf.getvalue()
        # Must encode cleanly as UTF-8
        encoded = raw_out.encode("utf-8")
        parsed = json.loads(encoded.decode("utf-8"))
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["title"], "Привет")
        self.assertNotIn("\udcff", parsed["path"])
        self.assertEqual(parsed["path"], "bad?name.mp3")

    def test_emit_streams_immediately_over_pipe(self):
        code = (
            "import sys, time; "
            f"sys.path.insert(0, {str(ROOT)!r}); "
            "import tg_send; "
            "tg_send.emit({'event': 'file', 'index': 0}); "
            "time.sleep(0.45); "
            "tg_send.emit({'ok': True, 'results': []})"
        )
        with subprocess.Popen(
            [sys.executable, "-B", "-c", code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc:
            try:
                line1 = proc.stdout.readline()
                t1 = time.monotonic()
                line2 = proc.stdout.readline()
                t2 = time.monotonic()
                proc.wait(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

        self.assertEqual(json.loads(line1.decode("utf-8"))["event"], "file")
        self.assertTrue(json.loads(line2.decode("utf-8"))["ok"])
        # Line 1 must arrive well before line 2 (not buffered until process exit)
        self.assertGreater(t2 - t1, 0.2)


class FileEventTest(unittest.TestCase):
    def test_success_event_shape(self):
        path = ROOT / "tg_send.py"
        event = tg_send.file_event(path, 3, message_id=77, voice=True, circle=False)
        self.assertEqual(event["event"], "file")
        self.assertEqual(event["path"], str(path.resolve()))
        self.assertTrue(Path(event["path"]).is_absolute())
        self.assertEqual(event["file"], "tg_send.py")
        self.assertEqual(event["index"], 3)
        self.assertEqual(event["id"], 77)
        self.assertIs(event["voice"], True)
        self.assertIs(event["circle"], False)
        self.assertNotIn("error", event)
        self.assertEqual(
            set(event), {"event", "path", "file", "index", "id", "voice", "circle"}
        )

    def test_failure_event_has_error_instead_of_id(self):
        path = ROOT / "tg_send.py"
        event = tg_send.file_event(path, 0, voice=False, circle=True, error="boom")
        self.assertEqual(event["error"], "boom")
        self.assertNotIn("id", event)
        self.assertIs(event["circle"], True)
        self.assertEqual(
            set(event), {"event", "path", "file", "index", "error", "voice", "circle"}
        )

    def test_preserves_unnormalized_caller_path(self):
        raw_path = "relative/sub/../voice.ogg"
        event = tg_send.file_event(raw_path, 1, message_id=9, voice=True)
        self.assertEqual(event["path"], raw_path)
        self.assertEqual(event["file"], "voice.ogg")
        self.assertEqual(event["index"], 1)


class TempNameTest(unittest.TestCase):
    def test_converted_names_are_uniquified(self):
        with tempfile.TemporaryDirectory() as raw:
            workdir = Path(raw)
            first = tg_send.converted_target(workdir, "voice", 0)
            self.assertEqual(first.name, "voice-0.ogg")
            self.assertEqual(first.parent, workdir)
            first.write_bytes(b"x")

            second = tg_send.converted_target(workdir, "voice", 0)
            self.assertEqual(second.name, "voice-0-2.ogg")
            second.write_bytes(b"x")

            third = tg_send.converted_target(workdir, "voice", 0)
            self.assertEqual(third.name, "voice-0-3.ogg")

            circle = tg_send.converted_target(workdir, "circle", 4)
            self.assertEqual(circle.name, "circle-4.mp4")


class SessionLockPathTest(unittest.TestCase):
    def test_lock_sits_next_to_the_session(self):
        with tempfile.TemporaryDirectory() as raw:
            session = Path(raw) / "acct.session"
            self.assertEqual(
                tg_send.session_lock_path(str(session)), session.with_name("acct.session.lock")
            )
            # Without .session suffix, normalizes to the same .session.lock path
            session_no_ext = Path(raw) / "acct"
            self.assertEqual(
                tg_send.session_lock_path(str(session_no_ext)),
                session.with_name("acct.session.lock"),
            )

    def test_timeout_from_environment(self):
        self.assertEqual(tg_send.lock_timeout({}), tg_send.DEFAULT_LOCK_TIMEOUT)
        self.assertEqual(tg_send.lock_timeout({"VOICEDROP_LOCK_TIMEOUT": "12"}), 12.0)
        self.assertEqual(
            tg_send.lock_timeout({"VOICEDROP_LOCK_TIMEOUT": "junk"}),
            tg_send.DEFAULT_LOCK_TIMEOUT,
        )
        self.assertEqual(
            tg_send.lock_timeout({"VOICEDROP_LOCK_TIMEOUT": "nan"}),
            tg_send.DEFAULT_LOCK_TIMEOUT,
        )
        self.assertEqual(tg_send.ffmpeg_timeout({}), tg_send.DEFAULT_FFMPEG_TIMEOUT)
        self.assertEqual(tg_send.ffmpeg_timeout({"VOICEDROP_FFMPEG_TIMEOUT": "45"}), 45.0)
        self.assertEqual(
            tg_send.ffmpeg_timeout({"VOICEDROP_FFMPEG_TIMEOUT": "0"}),
            tg_send.DEFAULT_FFMPEG_TIMEOUT,
        )

    def test_lock_file_does_not_grow_and_times_out_under_contention(self):
        with tempfile.TemporaryDirectory() as raw:
            session = str(Path(raw) / "acct")
            lock_file = tg_send.session_lock_path(session)
            for _ in range(5):
                with tg_send.SessionLock(session, timeout=1.0):
                    pass
            self.assertEqual(lock_file.stat().st_size, 1)

            # Hold lock in a child process and confirm parent gets TimeoutError("session busy...")
            holder_code = (
                "import sys, time; "
                f"sys.path.insert(0, {str(ROOT)!r}); "
                "import tg_send; "
                f"lock = tg_send.SessionLock({session!r}, timeout=5.0); "
                "lock.__enter__(); "
                "print('LOCKED', flush=True); "
                "sys.stdin.readline(); "
                "lock.__exit__(None, None, None)"
            )
            with subprocess.Popen(
                [sys.executable, "-B", "-c", holder_code],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as proc:
                try:
                    ready = proc.stdout.readline().decode("utf-8", "replace").strip()
                    self.assertEqual(ready, "LOCKED")
                    with self.assertRaises(TimeoutError) as raised:
                        with tg_send.SessionLock(session, timeout=0.15):
                            pass
                    self.assertIn("session busy", str(raised.exception))
                finally:
                    try:
                        proc.stdin.write(b"\n")
                        proc.stdin.flush()
                        proc.wait(timeout=5)
                    except Exception:
                        proc.kill()
                        proc.wait()

            # After child releases lock, parent can re-acquire and file stays 1 byte
            with tg_send.SessionLock(session, timeout=1.0):
                pass
            self.assertEqual(lock_file.stat().st_size, 1)


class ConnectAndOpenClientTest(unittest.TestCase):
    def test_connect_with_retry_retries_locked_only(self):
        class FlakyClient:
            def __init__(self, failures):
                self.failures = list(failures)
                self.calls = 0

            async def connect(self):
                self.calls += 1
                if self.failures:
                    raise self.failures.pop(0)

        client = FlakyClient([RuntimeError("database is locked"), RuntimeError("database is locked")])
        asyncio.run(tg_send.connect_with_retry(client, attempts=5, delay=0.01, timeout=2.0))
        self.assertEqual(client.calls, 3)

        bad_client = FlakyClient([ValueError("other failure")])
        with self.assertRaises(ValueError):
            asyncio.run(tg_send.connect_with_retry(bad_client, attempts=5, delay=0.01, timeout=2.0))
        self.assertEqual(bad_client.calls, 1)

    def test_open_client_retries_make_client_and_disconnects_on_connect_error(self):
        args = SimpleNamespace(session="acct.session", api_id=1, api_hash="h")

        class FakeOpenClient:
            def __init__(self, connect_error=None):
                self.connect_error = connect_error
                self.disconnected = False

            async def connect(self):
                if self.connect_error:
                    raise self.connect_error

            async def disconnect(self):
                self.disconnected = True

        # Retry around make_client() when SQLite is locked
        attempts = {"n": 0}
        good_client = FakeOpenClient()

        def flaky_make(_args):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise RuntimeError("sqlite3.OperationalError: database is locked")
            return good_client

        with mock.patch.object(tg_send, "make_client", side_effect=flaky_make):
            with mock.patch.object(tg_send, "restrict_session_permissions"):
                opened = asyncio.run(tg_send.open_client(args, attempts=5, delay=0.01, timeout=2.0))
        self.assertIs(opened, good_client)
        self.assertEqual(attempts["n"], 3)

        # Disconnect is called when connect_with_retry fails
        failing_client = FakeOpenClient(connect_error=OSError("network unreachable"))
        with mock.patch.object(tg_send, "make_client", return_value=failing_client):
            with self.assertRaises(OSError):
                asyncio.run(tg_send.open_client(args, attempts=2, delay=0.01, timeout=2.0))
        self.assertTrue(failing_client.disconnected)


class ParseArgsTest(unittest.TestCase):
    def test_api_credentials_fall_back_to_env(self):
        args = tg_send.parse_args(
            ["--session", "acct.session"],
            environ={"VOICEDROP_API_ID": "12345", "VOICEDROP_API_HASH": "abc123"},
        )
        self.assertEqual(args.api_id, 12345)
        self.assertEqual(args.api_hash, "abc123")

    def test_cli_flags_win_over_env(self):
        args = tg_send.parse_args(
            ["--session", "acct.session", "--api-id", "7", "--api-hash", "cli"],
            environ={"VOICEDROP_API_ID": "12345", "VOICEDROP_API_HASH": "env"},
        )
        self.assertEqual(args.api_id, 7)
        self.assertEqual(args.api_hash, "cli")

    def test_credentials_missing_without_env(self):
        args = tg_send.parse_args(["--session", "acct.session"], environ={})
        self.assertIsNone(args.api_id)
        self.assertIsNone(args.api_hash)

    def test_upload_timeout_defaults_and_overrides(self):
        self.assertEqual(
            tg_send.parse_args(["--session", "s"], environ={}).timeout,
            tg_send.DEFAULT_UPLOAD_TIMEOUT,
        )
        self.assertEqual(
            tg_send.parse_args(
                ["--session", "s"], environ={"VOICEDROP_UPLOAD_TIMEOUT": "120"}
            ).timeout,
            120.0,
        )
        self.assertEqual(
            tg_send.parse_args(["--session", "s", "--timeout", "0"], environ={}).timeout, 0.0
        )
        self.assertEqual(
            tg_send.parse_args(
                ["--session", "s", "--timeout", "5"], environ={"VOICEDROP_UPLOAD_TIMEOUT": "120"}
            ).timeout,
            5.0,
        )

    def test_login_2fa_reads_password_from_env_without_stripping_whitespace(self):
        args = tg_send.parse_args(
            ["--session", "s", "--login-2fa"], environ={"VOICEDROP_2FA": "secret"}
        )
        self.assertTrue(args.login_2fa)
        self.assertEqual(args.login_password, "secret")

        padded = tg_send.parse_args(
            ["--session", "s", "--login-2fa"], environ={"VOICEDROP_2FA": "  sec ret  "}
        )
        self.assertEqual(padded.login_password, "  sec ret  ")

        spaces_only = tg_send.parse_args(
            ["--session", "s", "--login-2fa"], environ={"VOICEDROP_2FA": "   "}
        )
        self.assertEqual(spaces_only.login_password, "   ")

        empty = tg_send.parse_args(
            ["--session", "s", "--login-2fa"], environ={"VOICEDROP_2FA": ""}
        )
        self.assertIsNone(empty.login_password)

    def test_dash_prefixed_values_and_end_of_options_separator(self):
        args = tg_send.parse_args(
            [
                "--session=acct.session",
                "--chat=-1001234567890",
                "--caption=-hello",
                "--login-password=-secret",
                "--",
                "-a.mp3",
                "--document",
                "--whoami",
            ],
            environ={},
        )
        self.assertEqual(args.chat, "-1001234567890")
        self.assertEqual(args.caption, "-hello")
        self.assertEqual(args.login_password, "-secret")
        self.assertFalse(args.document)
        self.assertFalse(args.whoami)
        self.assertEqual(args.paths, ["-a.mp3", "--document", "--whoami"])

    def test_main_emits_json_and_exits_2_on_cli_errors_and_invalid_api_id(self):
        code, lines = _capture_json_lines(tg_send.main, ["--unknown-flag"])
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1)
        self.assertFalse(lines[0]["ok"])
        self.assertIn("error", lines[0])

        # Missing --session
        code, lines = _capture_json_lines(tg_send.main, ["--chat", "@u", "a.mp3"])
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1)
        self.assertFalse(lines[0]["ok"])

        # api_id <= 0 rejected
        for bad_id in ("0", "-5"):
            with mock.patch.dict(
                os.environ, {"VOICEDROP_API_ID": bad_id, "VOICEDROP_API_HASH": "abc"}, clear=False
            ):
                code, lines = _capture_json_lines(tg_send.main, ["--session", "s", "--whoami"])
            self.assertEqual(code, 2)
            self.assertEqual(len(lines), 1)
            self.assertFalse(lines[0]["ok"])


class FakeClient:
    def __init__(self, known=None, dialogs=()):
        self.known = dict(known or {})
        self.dialogs = list(dialogs)
        self.requested = []

    async def get_entity(self, value):
        self.requested.append(value)
        if value in self.known:
            return self.known[value]
        raise ValueError(f"no entity for {value!r}")

    async def iter_dialogs(self):
        for dialog in self.dialogs:
            yield dialog


class ResolveTargetTest(unittest.TestCase):
    def test_numeric_id_is_passed_as_int(self):
        client = FakeClient(known={42: "user-42"})
        entity = asyncio.run(tg_send.resolve_target(client, " 42 "))
        self.assertEqual(entity, "user-42")
        self.assertEqual(client.requested, [42])

    def test_username_is_passed_through(self):
        client = FakeClient(known={"@durov": "durov"})
        self.assertEqual(asyncio.run(tg_send.resolve_target(client, "@durov")), "durov")
        self.assertEqual(client.requested, ["@durov"])

    def test_unknown_numeric_id_scans_dialogs(self):
        entity = SimpleNamespace(id=99)
        client = FakeClient(
            dialogs=[SimpleNamespace(id=99, entity=entity)],
        )
        self.assertIs(asyncio.run(tg_send.resolve_target(client, "99")), entity)

    def test_dialog_scan_never_matches_unmarked_entity_id(self):
        channel_entity = SimpleNamespace(id=12345, name="public-channel")
        chat_entity = SimpleNamespace(id=12345, name="basic-group")
        user_entity = SimpleNamespace(id=12345, name="real-user")

        # Channel (-1000000012345) and basic Chat (-12345) must NOT match user lookup 12345
        only_wrong_chats = FakeClient(
            dialogs=[
                SimpleNamespace(id=-1000000012345, entity=channel_entity),
                SimpleNamespace(id=-12345, entity=chat_entity),
            ]
        )
        with self.assertRaises(ValueError):
            asyncio.run(tg_send.resolve_target(only_wrong_chats, "12345"))

        # When the real User (dialog.id == 12345) follows them, it matches the User only
        with_user = FakeClient(
            dialogs=[
                SimpleNamespace(id=-1000000012345, entity=channel_entity),
                SimpleNamespace(id=-12345, entity=chat_entity),
                SimpleNamespace(id=12345, entity=user_entity),
            ]
        )
        self.assertIs(asyncio.run(tg_send.resolve_target(with_user, "12345")), user_entity)
        # Marked channel/group IDs still resolve their exact dialogs
        self.assertIs(
            asyncio.run(tg_send.resolve_target(with_user, "-1000000012345")), channel_entity
        )
        self.assertIs(asyncio.run(tg_send.resolve_target(with_user, "-12345")), chat_entity)

    def test_unknown_numeric_id_reports_clear_error(self):
        client = FakeClient(dialogs=[SimpleNamespace(id=1, entity=SimpleNamespace(id=1))])
        with self.assertRaises(ValueError) as raised:
            asyncio.run(tg_send.resolve_target(client, "-100123"))
        self.assertIn("-100123 not found in this account's chats", str(raised.exception))


class DispatchAndLoginContractTest(unittest.TestCase):
    def test_empty_login_code_is_rejected_and_does_not_resend_code(self):
        args = tg_send.parse_args(
            [
                "--session=acct.session",
                "--login-send-code=+15550001111",
                "--login-code=",
                "--phone-hash=hash123",
            ],
            environ={"VOICEDROP_API_ID": "1", "VOICEDROP_API_HASH": "h"},
        )
        with mock.patch.object(tg_send, "login_send_code") as resend_mock:
            code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.dispatch(args)))
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1)
        self.assertFalse(lines[0]["ok"])
        self.assertIn("--login-code", lines[0]["error"])
        resend_mock.assert_not_called()

    def test_whoami_and_login_emit_only_after_disconnect(self):
        with tempfile.TemporaryDirectory() as raw:
            session = str(Path(raw) / "acct.session")
            order = []

            class DisconnectFailsClient:
                async def is_user_authorized(self):
                    return True

                async def get_me(self):
                    order.append("get_me")
                    return SimpleNamespace(id=7, first_name="Ada", last_name="", username="ada")

                async def disconnect(self):
                    order.append("disconnect")
                    raise RuntimeError("disconnect boom")

            with mock.patch.object(
                tg_send, "open_client", return_value=DisconnectFailsClient()
            ):
                with mock.patch.dict(
                    os.environ, {"VOICEDROP_API_ID": "1", "VOICEDROP_API_HASH": "h"}
                ):
                    code, lines = _capture_json_lines(
                        tg_send.main, ["--session", session, "--whoami"]
                    )

            # Single-JSON-object invariant: disconnect raised before emit, so main emits once
            self.assertEqual(code, 1)
            self.assertEqual(len(lines), 1)
            self.assertFalse(lines[0]["ok"])
            self.assertIn("disconnect boom", lines[0]["error"])
            self.assertEqual(order, ["get_me", "disconnect"])

    def test_login_code_needs_password_branch(self):
        with tempfile.TemporaryDirectory() as raw:
            session = str(Path(raw) / "acct.session")

            class SessionPasswordNeededError(Exception):
                pass

            class TwoFAClient:
                async def sign_in(self, **_kwargs):
                    raise SessionPasswordNeededError("2FA required")

                async def disconnect(self):
                    pass

            args = tg_send.parse_args(
                [
                    f"--session={session}",
                    "--login-send-code=+15550001111",
                    "--login-code=12345",
                    "--phone-hash=hash123",
                ],
                environ={"VOICEDROP_API_ID": "1", "VOICEDROP_API_HASH": "h"},
            )
            with mock.patch.object(tg_send, "open_client", return_value=TwoFAClient()):
                code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.dispatch(args)))
            self.assertEqual(code, 0)
            self.assertEqual(lines, [{"ok": False, "needs_password": True}])


class MockSendClient:
    def __init__(
        self,
        *,
        authorized: bool = True,
        send_side_effect=None,
        connected: bool = True,
        disconnect_error: Exception | None = None,
    ):
        self.authorized = authorized
        self.send_side_effect = send_side_effect
        self._connected = connected
        self.disconnect_error = disconnect_error
        self.sent = []
        self.disconnected = False
        self._next_id = 100

    async def is_user_authorized(self):
        return self.authorized

    async def get_entity(self, value):
        return SimpleNamespace(id=1, target=value)

    def is_connected(self):
        return self._connected

    async def send_file(self, entity, file_path, **kwargs):
        self.sent.append({"entity": entity, "file": file_path, **kwargs})
        if self.send_side_effect is not None:
            outcome = self.send_side_effect(len(self.sent) - 1, file_path, kwargs)
            if isinstance(outcome, BaseException):
                raise outcome
            if outcome is not None:
                return outcome
        self._next_id += 1
        return SimpleNamespace(id=self._next_id)

    async def disconnect(self):
        self.disconnected = True
        if self.disconnect_error is not None:
            raise self.disconnect_error


class RunEndToEndTest(unittest.TestCase):
    def _make_args(self, session: str, paths: list[str], extra: list[str] | None = None):
        argv = [f"--session={session}", "--chat=@dest", *(extra or []), "--", *paths]
        return tg_send.parse_args(
            argv, environ={"VOICEDROP_API_ID": "1", "VOICEDROP_API_HASH": "h"}
        )

    def test_missing_file_returns_2_without_opening_client(self):
        with tempfile.TemporaryDirectory() as raw:
            session = str(Path(raw) / "acct.session")
            args = self._make_args(session, [str(Path(raw) / "nope.mp3")])
            with mock.patch.object(tg_send, "open_client") as open_mock:
                code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.run(args)))
            self.assertEqual(code, 2)
            self.assertFalse(lines[0]["ok"])
            self.assertIn("file not found", lines[0]["error"])
            open_mock.assert_not_called()

    def test_unauthorized_session_returns_3(self):
        with tempfile.TemporaryDirectory() as raw:
            f = Path(raw) / "doc.txt"
            f.write_text("hi", encoding="utf-8")
            client = MockSendClient(authorized=False)
            args = self._make_args(str(Path(raw) / "acct.session"), [str(f)])
            with mock.patch.object(tg_send, "open_client", return_value=client):
                code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.run(args)))
            self.assertEqual(code, 3)
            self.assertEqual(lines, [{"ok": False, "error": "session is not authorized"}])
            self.assertTrue(client.disconnected)

    def test_image_sends_as_force_document_and_document_flag_overrides_voice_and_circle(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            img = d / "photo.jpg"
            mp3 = d / "voice.mp3"
            mp4 = d / "clip.mp4"
            img.write_bytes(b"jpg")
            mp3.write_bytes(b"mp3")
            mp4.write_bytes(b"mp4")

            # Default (--circle) sends image with force_document=True
            client = MockSendClient()
            args = self._make_args(str(d / "acct.session"), [str(img)], ["--circle"])
            with mock.patch.object(tg_send, "open_client", return_value=client):
                code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.run(args)))
            self.assertEqual(code, 0)
            self.assertEqual(len(client.sent), 1)
            self.assertIs(client.sent[0]["force_document"], True)
            self.assertIs(client.sent[0]["voice_note"], False)
            self.assertIs(client.sent[0]["video_note"], False)
            self.assertEqual(lines[-1]["results"][0]["kind"], "document")
            self.assertEqual(lines[-1]["results"][0]["path"], str(img))
            self.assertEqual(lines[-1]["results"][0]["index"], 0)

            # --document beats --voice and --circle
            client2 = MockSendClient()
            args2 = self._make_args(
                str(d / "acct.session"), [str(mp3), str(mp4)], ["--document", "--voice", "--circle"]
            )
            with mock.patch.object(tg_send, "open_client", return_value=client2):
                code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.run(args2)))
            self.assertEqual(code, 0)
            for call in client2.sent:
                self.assertIs(call["force_document"], True)
                self.assertIs(call["voice_note"], False)
                self.assertIs(call["video_note"], False)

    def test_audio_only_webm_routes_to_voice_and_explicit_attributes_attached(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            webm = d / "recording.webm"
            webm.write_bytes(b"webm")
            mp4 = d / "video.mp4"
            mp4.write_bytes(b"mp4")
            empty_mp4 = d / "empty.mp4"
            empty_mp4.write_bytes(b"empty")
            created_temps = []

            async def fake_probe(path, _ffprobe, **_kw):
                name = Path(path).name
                if name == "recording.webm":
                    return {
                        "formats": {"webm"},
                        "audio_codec": "opus",
                        "has_audio": True,
                        "has_video": False,
                        "any_video": False,
                        "duration": 6.4,
                    }
                if name == "video.mp4":
                    return {
                        "formats": {"mp4"},
                        "audio_codec": "aac",
                        "has_audio": True,
                        "has_video": True,
                        "any_video": True,
                        "duration": 15.2,
                    }
                if name == "empty.mp4":
                    return {
                        "formats": {"mp4"},
                        "audio_codec": None,
                        "has_audio": False,
                        "has_video": False,
                        "any_video": False,
                        "duration": None,
                    }
                return {
                    "formats": {"ogg" if name.endswith(".ogg") else "mp4"},
                    "audio_codec": "opus",
                    "has_audio": True,
                    "has_video": name.endswith(".mp4"),
                    "any_video": name.endswith(".mp4"),
                    "duration": 6.4 if name.endswith(".ogg") else 15.2,
                }

            async def fake_transcode(source, _ffmpeg, workdir, index, **_kw):
                out = tg_send.converted_target(workdir, "voice", index)
                out.write_bytes(_make_valid_ogg_opus(duration_seconds=6.4))
                created_temps.append(out)
                return out

            async def fake_circle(source, _ffmpeg, workdir, index, **_kw):
                out = tg_send.converted_target(workdir, "circle", index)
                out.write_bytes(b"circle-mp4")
                created_temps.append(out)
                return out

            async def fake_waveform(_source, _ffmpeg, **_kw):
                return b"\x22" * 63

            client = MockSendClient()
            args = self._make_args(
                str(d / "acct.session"), [str(webm), str(mp4), str(empty_mp4)], ["--circle"]
            )
            fake_mods = _fake_telethon_modules()
            with mock.patch.dict(sys.modules, fake_mods):
                with mock.patch.object(tg_send, "open_client", return_value=client):
                    with mock.patch.object(tg_send, "find_ffprobe", return_value="/bin/ffprobe"):
                        with mock.patch.object(tg_send, "_resolve_ffmpeg", return_value="/bin/ffmpeg"):
                            with mock.patch.object(tg_send, "probe_media_async", side_effect=fake_probe):
                                with mock.patch.object(
                                    tg_send, "transcode_to_opus_async", side_effect=fake_transcode
                                ):
                                    with mock.patch.object(
                                        tg_send, "to_video_note_async", side_effect=fake_circle
                                    ):
                                        with mock.patch.object(
                                            tg_send,
                                            "compute_voice_waveform_async",
                                            side_effect=fake_waveform,
                                        ):
                                            code, lines = _capture_json_lines(
                                                lambda: asyncio.run(tg_send.run(args))
                                            )

            self.assertEqual(code, 1)  # empty.mp4 failed
            self.assertEqual(len(client.sent), 2)

            # 0: audio-only .webm routed to voice with DocumentAttributeAudio + waveform
            s0 = client.sent[0]
            self.assertIs(s0["voice_note"], True)
            self.assertIs(s0["video_note"], False)
            self.assertIs(s0["force_document"], False)
            self.assertEqual(s0["attributes"][0].duration, 6)
            self.assertIs(s0["attributes"][0].voice, True)
            self.assertEqual(s0["attributes"][0].waveform, b"\x22" * 63)

            # 1: video.mp4 sent as circle with DocumentAttributeVideo
            s1 = client.sent[1]
            self.assertIs(s1["video_note"], True)
            self.assertIs(s1["voice_note"], False)
            self.assertIs(s1["force_document"], False)
            self.assertEqual(s1["attributes"][0].duration, 15)
            self.assertEqual(s1["attributes"][0].w, 480)
            self.assertEqual(s1["attributes"][0].h, 480)
            self.assertIs(s1["attributes"][0].round_message, True)
            self.assertIs(s1["attributes"][0].supports_streaming, True)

            # 2: empty.mp4 failed cleanly with "file has no video stream"
            final = lines[-1]
            self.assertEqual(len(final["results"]), 3)
            self.assertEqual(final["results"][0]["kind"], "voice")
            self.assertEqual(final["results"][1]["kind"], "circle")
            self.assertIn("file has no video stream", final["results"][2]["error"])

            # Converted temp files were unlinked right after each file
            for temp_path in created_temps:
                self.assertFalse(temp_path.exists())

    def test_pure_python_opus_passthrough_in_run_without_ffmpeg(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            opus = d / "memo.opus"
            opus.write_bytes(_make_valid_ogg_opus(duration_seconds=4.0))
            client = MockSendClient()
            args = self._make_args(str(d / "acct.session"), [str(opus)], ["--circle"])
            fake_mods = _fake_telethon_modules()
            with mock.patch.dict(sys.modules, fake_mods):
                with mock.patch.object(tg_send, "open_client", return_value=client):
                    with mock.patch.object(tg_send, "_which_no_cwd", return_value=""):
                        code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.run(args)))
            self.assertEqual(code, 0)
            self.assertEqual(len(client.sent), 1)
            self.assertEqual(client.sent[0]["file"], str(opus))
            self.assertIs(client.sent[0]["voice_note"], True)
            self.assertEqual(client.sent[0]["attributes"][0].duration, 4)
            self.assertIsNone(client.sent[0]["attributes"][0].waveform)
            self.assertEqual(lines[-1]["results"][0]["kind"], "voice")

    def test_fatal_error_short_circuits_remaining_files(self):
        class FloodWaitError(Exception):
            pass

        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            files = []
            for i in range(3):
                p = d / f"f{i}.txt"
                p.write_text("x", encoding="utf-8")
                files.append(str(p))

            client = MockSendClient(
                send_side_effect=lambda idx, _f, _kw: FloodWaitError("A wait of 120 seconds is required")
            )
            args = self._make_args(str(d / "acct.session"), files)
            with mock.patch.object(tg_send, "open_client", return_value=client):
                code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.run(args)))

            self.assertEqual(code, 1)
            # Only file 0 hit send_file; files 1 and 2 were aborted immediately
            self.assertEqual(len(client.sent), 1)
            events = [line for line in lines if line.get("event") == "file"]
            self.assertEqual([e["index"] for e in events], [0, 1, 2])
            self.assertTrue(all("120 seconds" in e["error"] for e in events))
            self.assertEqual(len(lines[-1]["results"]), 3)

    def test_timeout_when_disconnected_aborts_remaining_files(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            f0 = d / "a.txt"
            f1 = d / "b.txt"
            f0.write_text("a", encoding="utf-8")
            f1.write_text("b", encoding="utf-8")

            client = MockSendClient(
                connected=False,
                send_side_effect=lambda _idx, _f, _kw: asyncio.TimeoutError(),
            )
            args = self._make_args(str(d / "acct.session"), [str(f0), str(f1)], ["--timeout=5"])
            with mock.patch.object(tg_send, "open_client", return_value=client):
                code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.run(args)))

            self.assertEqual(code, 1)
            self.assertEqual(len(client.sent), 1)
            self.assertEqual(len(lines[-1]["results"]), 2)
            self.assertIn("timed out after 5s", lines[-1]["results"][1]["error"])

    def test_workdir_cleaned_even_when_disconnect_raises(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            f0 = d / "a.txt"
            f0.write_text("a", encoding="utf-8")
            created_dirs = []
            orig_mkdtemp = tempfile.mkdtemp

            def track_mkdtemp(**kwargs):
                created = orig_mkdtemp(**kwargs)
                created_dirs.append(Path(created))
                return created

            client = MockSendClient(disconnect_error=RuntimeError("socket broken"))
            args = self._make_args(str(d / "acct.session"), [str(f0)])
            with mock.patch.object(tg_send, "open_client", return_value=client):
                with mock.patch("tempfile.mkdtemp", side_effect=track_mkdtemp):
                    with redirect_stdout(io.StringIO()):
                        with self.assertRaises(RuntimeError):
                            asyncio.run(tg_send.run(args))

            self.assertEqual(len(created_dirs), 1)
            self.assertFalse(created_dirs[0].exists())

    def test_duplicate_basenames_preserve_distinct_paths_and_indices(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            a = d / "dir1" / "same.txt"
            b = d / "dir2" / "same.txt"
            a.parent.mkdir()
            b.parent.mkdir()
            a.write_text("1", encoding="utf-8")
            b.write_text("2", encoding="utf-8")

            client = MockSendClient()
            args = self._make_args(str(d / "acct.session"), [str(a), str(b)])
            with mock.patch.object(tg_send, "open_client", return_value=client):
                code, lines = _capture_json_lines(lambda: asyncio.run(tg_send.run(args)))

            self.assertEqual(code, 0)
            events = [line for line in lines if line.get("event") == "file"]
            self.assertEqual([e["path"] for e in events], [str(a), str(b)])
            self.assertEqual([e["index"] for e in events], [0, 1])
            results = lines[-1]["results"]
            self.assertEqual([r["path"] for r in results], [str(a), str(b)])
            self.assertEqual([r["index"] for r in results], [0, 1])


if __name__ == "__main__":
    unittest.main()
