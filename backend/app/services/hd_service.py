"""
HD Radio (NRSC-5) service - manages an nrsc5 subprocess for digital FM radio.

Pipeline (mirrors the FM service):

    RTL-SDR -> nrsc5 (raw PCM on stdout, log on stderr) -> ffmpeg (MP3) -> consumers

Station name, slogan, ID3 track info, signal quality and (optionally) artwork are
taken from nrsc5's log output via ``HdLogParser``.

Both child processes use asyncio subprocesses so waiting for sync / first audio
never blocks the event loop and can be cancelled cleanly by ``stop()``.
"""

import asyncio
import base64
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

from app.models import (
    HD_MAX_MHZ,
    HD_MIN_MHZ,
    HdAudioInfo,
    HdMetadata,
    HdProbeResult,
    HdProgram,
    HdSignalQuality,
    HdStatus,
)
from app.services.hd_log_parser import HdLogParser

logger = logging.getLogger(__name__)

# nrsc5 raw audio output: interleaved signed 16-bit little-endian, 44.1 kHz, stereo.
PCM_SAMPLE_RATE = 44100
PCM_CHANNELS = 2

# Artwork safety limits
MAX_ARTWORK_BYTES = 1_000_000
_IMAGE_MAGIC = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
)
# Non-album-art image prefixes broadcast by some stations (traffic tiles, weather maps).
_IGNORED_ARTWORK_PREFIXES = ("TMT_", "DWRO_", "DWRI_", "WSA_")


def _env_float(name: str) -> Optional[float]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        logger.warning("Ignoring invalid %s=%r", name, raw)
        return None


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


class HdService:
    """Service for managing HD Radio reception via nrsc5."""

    def __init__(
        self,
        nrsc5_bin: Optional[str] = None,
        sync_timeout: float = 25.0,
        audio_timeout: float = 10.0,
    ):
        self._nrsc5_bin = nrsc5_bin or os.environ.get("NRSC5_BIN", "nrsc5")
        self._sync_timeout = sync_timeout
        self._audio_timeout = audio_timeout

        # Optional receiver settings from the environment
        self._default_gain = _env_float("HD_GAIN")
        self._ppm = _env_float("HD_PPM")
        # --dump-aas-files is flagged "insecure" by nrsc5 (file names come from the
        # broadcast), so artwork is opt-in.
        self._artwork_enabled = _env_bool("HD_ARTWORK", default=False)

        self._nrsc5_proc: Optional[asyncio.subprocess.Process] = None
        self._ffmpeg_proc: Optional[asyncio.subprocess.Process] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._frequency: Optional[float] = None
        self._program: Optional[int] = None
        self._gain: Optional[float] = None
        self._aas_dir: Optional[Path] = None
        self._parser = HdLogParser()
        self._prebuffer: bytes = b""
        self._artwork_cache: Tuple[Optional[Tuple[str, float]], Optional[Tuple[str, str]]] = (
            None,
            None,
        )

        self._lock = asyncio.Lock()
        self._read_lock = asyncio.Lock()
        self._cancel = asyncio.Event()
        self._stream_ready = False
        self.last_error: Optional[str] = None

    # ------------------------------------------------------------ properties
    @property
    def is_running(self) -> bool:
        return self._nrsc5_proc is not None and self._nrsc5_proc.returncode is None

    @property
    def is_stream_ready(self) -> bool:
        return self.is_running and self._stream_ready

    @property
    def frequency(self) -> Optional[float]:
        return self._frequency

    @property
    def program(self) -> Optional[int]:
        return self._program

    @property
    def artwork_enabled(self) -> bool:
        return self._artwork_enabled

    def get_status(self) -> HdStatus:
        snap = self._parser.snapshot()
        return HdStatus(
            frequency=self._frequency,
            program=self._program,
            station_name=snap["station_name"],
            synchronized=snap["synchronized"] and self.is_running,
            is_running=self.is_running,
        )

    def get_debug_log(self, limit: int = 100) -> List[str]:
        return self._parser.recent_lines(limit)

    # --------------------------------------------------------------- command
    def _build_nrsc5_args(self, frequency: float, program: int, gain: Optional[float]) -> List[str]:
        args = [self._nrsc5_bin, "-o", "-", "-t", "raw", "-l", "2"]
        effective_gain = gain if gain is not None else self._default_gain
        if effective_gain is not None:
            args += ["-g", str(effective_gain)]
        if self._ppm is not None:
            args += ["-p", str(int(self._ppm))]
        if self._artwork_enabled and self._aas_dir is not None:
            args += ["--dump-aas-files", str(self._aas_dir)]
        args += [f"{frequency:.1f}", str(program)]
        return args

    @staticmethod
    def _build_ffmpeg_args() -> List[str]:
        return [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "warning",
            "-f", "s16le",
            "-ar", str(PCM_SAMPLE_RATE),
            "-ac", str(PCM_CHANNELS),
            "-i", "pipe:0",
            "-c:a", "libmp3lame",
            "-b:a", "128k",
            "-f", "mp3",
            "pipe:1",
        ]

    # ----------------------------------------------------------------- tune
    async def tune(
        self,
        frequency: float,
        program: int = 0,
        gain: Optional[float] = None,
    ) -> bool:
        """
        Start nrsc5 on ``frequency`` MHz decoding HD program ``program`` (0=HD1).

        Returns True once nrsc5 has synchronised and audio is flowing. HD Radio
        acquisition is slow (typically 5-15 s), so this can take a while. On failure
        ``last_error`` explains why.
        """
        self._cancel.set()  # interrupt any tune already waiting on sync
        async with self._lock:
            self._cancel.clear()
            return await self._start_locked(frequency, program, gain, wait_for_audio=True)

    async def _start_locked(
        self,
        frequency: float,
        program: int,
        gain: Optional[float],
        wait_for_audio: bool,
    ) -> bool:
        self.last_error = None

        if not (HD_MIN_MHZ <= frequency <= HD_MAX_MHZ):
            self.last_error = f"Frequency {frequency} MHz is outside the FM band"
            return False
        if program not in (0, 1, 2, 3):
            self.last_error = f"Invalid HD program {program} (expected 0-3)"
            return False

        await self._stop_processes()

        self._frequency = frequency
        self._program = program
        self._gain = gain
        self._parser.reset()
        self._prebuffer = b""
        self._artwork_cache = (None, None)

        if self._artwork_enabled:
            self._aas_dir = Path(tempfile.mkdtemp(prefix="nrsc5-aas-"))

        logger.info("Tuning HD Radio %.1f MHz HD%d", frequency, program + 1)

        pcm_read = pcm_write = None
        try:
            pcm_read, pcm_write = os.pipe()

            nrsc5_args = self._build_nrsc5_args(frequency, program, gain)
            logger.debug("Starting nrsc5: %s", " ".join(nrsc5_args))
            self._nrsc5_proc = await asyncio.create_subprocess_exec(
                *nrsc5_args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=pcm_write,
                stderr=asyncio.subprocess.PIPE,
            )
            self._stderr_task = asyncio.create_task(self._consume_stderr(self._nrsc5_proc))

            ffmpeg_args = self._build_ffmpeg_args()
            logger.debug("Starting ffmpeg: %s", " ".join(ffmpeg_args))
            self._ffmpeg_proc = await asyncio.create_subprocess_exec(
                *ffmpeg_args,
                stdin=pcm_read,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except FileNotFoundError as e:
            self.last_error = f"Required binary not found: {e.filename or e}"
            logger.error(self.last_error)
            await self._stop_processes()
            return False
        except Exception as e:  # noqa: BLE001
            self.last_error = f"Failed to start HD Radio decoder: {e}"
            logger.error(self.last_error)
            await self._stop_processes()
            return False
        finally:
            # Parent no longer needs either end of the PCM pipe.
            for fd in (pcm_read, pcm_write):
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

        # 1) Wait for nrsc5 to lock onto the digital signal.
        if not await self._wait_for_sync():
            await self._stop_processes()
            return False

        # 2) Wait for the first encoded audio so consumers never block on an empty pipe.
        if wait_for_audio and not await self._wait_for_first_audio():
            await self._stop_processes()
            return False

        self._stream_ready = wait_for_audio
        logger.info("HD Radio ready: %.1f MHz HD%d", frequency, program + 1)
        return True

    async def _wait_for_sync(self) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._sync_timeout
        while loop.time() < deadline:
            if self._cancel.is_set():
                self.last_error = "Tuning cancelled"
                return False
            if not self.is_running:
                self.last_error = self._exit_reason()
                logger.error("nrsc5 exited during startup: %s", self.last_error)
                return False
            if self._parser.is_synchronized:
                return True
            await asyncio.sleep(0.25)

        snap = self._parser.snapshot()
        self.last_error = snap["device_error"] or (
            f"No HD Radio signal found on {self._frequency:.1f} MHz "
            f"(not synchronized after {int(self._sync_timeout)}s). "
            "Check the antenna, gain, and that the station broadcasts HD Radio."
        )
        logger.warning(self.last_error)
        return False

    async def _wait_for_first_audio(self) -> bool:
        if self._ffmpeg_proc is None or self._ffmpeg_proc.stdout is None:
            self.last_error = "Audio pipeline not running"
            return False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._audio_timeout
        while loop.time() < deadline:
            if self._cancel.is_set():
                self.last_error = "Tuning cancelled"
                return False
            if not self.is_running:
                self.last_error = self._exit_reason()
                return False
            try:
                chunk = await asyncio.wait_for(self._ffmpeg_proc.stdout.read(4096), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            if chunk:
                self._prebuffer = chunk
                return True
            # EOF: the pipeline died
            self.last_error = self._exit_reason()
            return False
        self.last_error = (
            f"Synchronized to {self._frequency:.1f} MHz but no audio for HD{self._program + 1}. "
            "That subchannel may not be broadcasting."
        )
        return False

    def _exit_reason(self) -> str:
        snap = self._parser.snapshot()
        if snap["device_error"]:
            return f"RTL-SDR error: {snap['device_error']}"
        tail = [l for l in self._parser.recent_lines(5) if l.strip()]
        code = self._nrsc5_proc.returncode if self._nrsc5_proc else None
        detail = f" Last output: {tail[-1]}" if tail else ""
        return f"nrsc5 exited unexpectedly (code {code}).{detail}"

    async def _consume_stderr(self, proc: asyncio.subprocess.Process) -> None:
        """
        Drain nrsc5's stderr into the log parser.

        stderr must always be read or nrsc5 can block on a full pipe, so this reads
        raw chunks and splits lines itself (StreamReader.readline() raises on very
        long lines, which would stop the draining).
        """
        if proc.stderr is None:
            return
        buffer = b""
        try:
            while True:
                chunk = await proc.stderr.read(4096)
                if not chunk:
                    break
                buffer += chunk
                # nrsc5 / librtlsdr use \n; some progress output uses \r
                parts = buffer.replace(b"\r", b"\n").split(b"\n")
                buffer = parts.pop()
                if len(buffer) > 65536:  # runaway line without a terminator
                    buffer = buffer[-4096:]
                for part in parts:
                    if part:
                        self._parser.feed(part.decode("utf-8", errors="replace"))
            if buffer:
                self._parser.feed(buffer.decode("utf-8", errors="replace"))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.debug("nrsc5 stderr reader stopped: %s", e)

    # ----------------------------------------------------------------- stop
    async def _terminate(self, proc: Optional[asyncio.subprocess.Process], name: str) -> None:
        if proc is None or proc.returncode is not None:
            return
        logger.debug("Stopping %s", name)
        try:
            proc.terminate()
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()

    async def _stop_processes(self) -> None:
        self._stream_ready = False
        # nrsc5 first so the RTL-SDR is released, then the encoder.
        await self._terminate(self._nrsc5_proc, "nrsc5")
        await self._terminate(self._ffmpeg_proc, "ffmpeg")

        if self._stderr_task is not None:
            self._stderr_task.cancel()
            try:
                await self._stderr_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._stderr_task = None

        self._nrsc5_proc = None
        self._ffmpeg_proc = None
        self._prebuffer = b""

        if self._aas_dir is not None:
            shutil.rmtree(self._aas_dir, ignore_errors=True)
            self._aas_dir = None

    async def stop(self) -> None:
        """Stop the HD Radio decoder (interrupts a tune in progress)."""
        self._cancel.set()
        async with self._lock:
            await self._stop_processes()
            self._frequency = None
            self._program = None
            self._cancel.clear()
            logger.info("HD Radio stopped")

    # ---------------------------------------------------------------- audio
    async def read_audio_chunk(self, chunk_size: int = 4096) -> Optional[bytes]:
        """Read a chunk of MP3 audio; returns None if nothing is available right now."""
        if not self._stream_ready or self._ffmpeg_proc is None or self._ffmpeg_proc.stdout is None:
            return None

        async with self._read_lock:
            if self._prebuffer:
                chunk, self._prebuffer = self._prebuffer, b""
                return chunk
            stdout = self._ffmpeg_proc.stdout if self._ffmpeg_proc else None
            if stdout is None:
                return None
            try:
                chunk = await asyncio.wait_for(stdout.read(chunk_size), timeout=1.0)
                return chunk if chunk else None
            except asyncio.TimeoutError:
                return None
            except Exception as e:  # noqa: BLE001
                logger.debug("Error reading HD audio: %s", e)
                return None

    # ------------------------------------------------------------- metadata
    async def get_metadata(self) -> HdMetadata:
        if not self.is_running:
            return HdMetadata(is_playing=False)

        snap = self._parser.snapshot()

        now_playing = None
        if snap["title"] and snap["artist"]:
            now_playing = f"{snap['artist']} - {snap['title']}"
        elif snap["title"]:
            now_playing = snap["title"]

        signal = None
        if snap["mer_avg"] is not None or snap["ber"] is not None:
            signal = HdSignalQuality(
                snr=round(snap["mer_avg"], 1) if snap["mer_avg"] is not None else None,
                quality=snap["signal_quality"],
                ber=snap["ber"],
            )

        audio = HdAudioInfo(
            mode="stereo",
            bitrate=int(round(snap["bitrate_kbps"])) if snap["bitrate_kbps"] else None,
            sample_rate=PCM_SAMPLE_RATE,
        )

        image_b64, image_type = self._current_artwork(snap)

        # Prefer the program-specific genre from the SIS audio program table.
        program_info = snap["programs"].get(self._program if self._program is not None else -1, {})
        genre = snap["genre"] or program_info.get("type")

        return HdMetadata(
            frequency=self._frequency,
            program=self._program,
            station_name=snap["station_name"],
            slogan=snap["slogan"],
            title=snap["title"],
            artist=snap["artist"],
            album=snap["album"],
            genre=genre,
            now_playing=now_playing,
            image=image_b64,
            image_content_type=image_type,
            signal=signal,
            audio=audio,
            synchronized=snap["synchronized"],
            is_playing=True,
        )

    def get_artwork_bytes(self) -> Tuple[Optional[bytes], Optional[str]]:
        """Return (bytes, mime) for the current artwork, for the /slide endpoint."""
        if not self.is_running:
            return None, None
        path = self._find_artwork_path(self._parser.snapshot())
        if path is None:
            return None, None
        return self._read_image(path)

    # -------------------------------------------------------------- artwork
    def _find_artwork_path(self, snap: dict) -> Optional[Path]:
        """Pick the best image in the AAS dump directory (cover art > station logo)."""
        if not self._artwork_enabled or self._aas_dir is None or not self._aas_dir.is_dir():
            return None

        try:
            files = [p for p in self._aas_dir.iterdir() if p.is_file()]
        except OSError:
            return None

        def match(name: Optional[str]) -> Optional[Path]:
            if not name:
                return None
            for p in files:
                if p.name == name or p.name.endswith(name):
                    return p
            return None

        # Preferred: names announced via LOT log lines with known image MIME types.
        for wanted in (snap.get("cover_name"), snap.get("logo_name")):
            found = match(wanted)
            if found:
                return found

        # Fallback: newest plausible image that isn't a traffic/weather tile.
        candidates = []
        for p in files:
            if p.name.upper().startswith(_IGNORED_ARTWORK_PREFIXES):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if 64 <= st.st_size <= MAX_ARTWORK_BYTES:
                candidates.append((st.st_mtime, p))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    @staticmethod
    def _read_image(path: Path) -> Tuple[Optional[bytes], Optional[str]]:
        """Read an image, validating size and magic bytes (never trust the file name)."""
        try:
            if path.stat().st_size > MAX_ARTWORK_BYTES:
                return None, None
            data = path.read_bytes()
        except OSError:
            return None, None
        for magic, mime in _IMAGE_MAGIC:
            if data.startswith(magic):
                return data, mime
        return None, None

    def _current_artwork(self, snap: dict) -> Tuple[Optional[str], Optional[str]]:
        path = self._find_artwork_path(snap)
        if path is None:
            return None, None
        try:
            key = (str(path), path.stat().st_mtime)
        except OSError:
            return None, None

        cached_key, cached_val = self._artwork_cache
        if cached_key == key and cached_val is not None:
            return cached_val

        data, mime = self._read_image(path)
        if not data:
            return None, None
        encoded = (base64.b64encode(data).decode("ascii"), mime)
        self._artwork_cache = (key, encoded)
        return encoded

    # ---------------------------------------------------------------- probe
    async def probe(self, frequency: float, settle_seconds: float = 8.0) -> HdProbeResult:
        """
        Tune to ``frequency`` briefly and report which HD programs it carries.

        nrsc5 cannot scan the band, so the UI lets the user enter a frequency and
        probes it. Any previous HD tuning is restored afterwards.
        """
        self._cancel.set()
        async with self._lock:
            self._cancel.clear()
            previous = (
                (self._frequency, self._program, self._gain) if self.is_running else None
            )

            ok = await self._start_locked(frequency, 0, None, wait_for_audio=False)
            result = HdProbeResult(frequency=frequency, synchronized=ok)

            if ok:
                # Station name / program table arrive a few seconds after sync.
                loop = asyncio.get_running_loop()
                deadline = loop.time() + settle_seconds
                while loop.time() < deadline and not self._cancel.is_set():
                    if self._parser.has_station_info:
                        await asyncio.sleep(1.0)  # let remaining program entries arrive
                        break
                    await asyncio.sleep(0.25)

                snap = self._parser.snapshot()
                result.station_name = snap["station_name"]
                result.slogan = snap["slogan"]
                result.programs = self._programs_from_snapshot(frequency, snap)
            else:
                result.error = self.last_error

            await self._stop_processes()
            self._frequency = None
            self._program = None

            if previous and previous[0] is not None and previous[1] is not None:
                await self._start_locked(previous[0], previous[1], previous[2], wait_for_audio=True)

            return result

    @staticmethod
    def _programs_from_snapshot(frequency: float, snap: dict) -> List[HdProgram]:
        base = snap["station_name"] or f"{frequency:.1f} FM"
        programs = snap["programs"] or {0: {"type": None}}
        out: List[HdProgram] = []
        for n in sorted(programs):
            if n not in (0, 1, 2, 3):
                continue
            out.append(
                HdProgram(
                    program=n,
                    name=base if n == 0 else f"{base} HD{n + 1}",
                    program_type=programs[n].get("type"),
                    frequency=frequency,
                )
            )
        return out
