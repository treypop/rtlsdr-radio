"""
Parser for nrsc5 command-line log output.

nrsc5 writes its decoded station/track information to stderr as log lines, e.g.

    15:47:42 INFO  main.c:65: Gain: 19.7 dB, CNR: 11.571646 dB
    02:27:15 INFO  sync.c:222: Synchronized!

This module turns that text stream into a small, thread-safe state object.
It deliberately has no third-party dependencies so it can be unit-tested on its own.

The parser is intentionally tolerant: it ignores the "HH:MM:SS LEVEL file.c:NN:"
prefix, matches on the message text only, and silently skips anything it does not
recognise. If a future nrsc5 release changes a message, the worst outcome is that
one field stops updating - nothing raises. The most recent raw lines are kept
(see ``recent_lines``) so the format can be inspected via /api/hd/debug/log.
"""

import re
import threading
import time
from collections import deque
from typing import Deque, Dict, List, Optional

# "15:47:42 INFO  main.c:65: message"  (timestamp, level and source ref are all optional)
_PREFIX = re.compile(
    r"^\s*(?:\d{2}:\d{2}:\d{2}\s+)?"
    r"(?:(?P<level>DEBUG|INFO|WARN|ERROR)\s+)?"
    r"(?:[\w.\-]+\.c:\d+:\s+)?"
)

_KEY_VALUE = re.compile(
    r"^(?P<key>Title|Artist|Album|Genre|Station name|Slogan):\s*(?P<val>.*)$"
)
_PROGRAM = re.compile(
    r"^Audio program (?P<n>\d+):\s*(?P<access>[^,]*),\s*type:\s*(?P<type>[^,]*)",
    re.IGNORECASE,
)
_BITRATE = re.compile(r"Audio bit rate:\s*(?P<br>[\d.]+)\s*kbps", re.IGNORECASE)
_MER = re.compile(
    r"MER:\s*(?P<lo>-?[\d.]+)\s*dB\s*\(lower\),\s*(?P<hi>-?[\d.]+)\s*dB\s*\(upper\)"
)
_BER = re.compile(r"\bBER:\s*(?P<ber>[\d.]+(?:[eE][+-]?\d+)?)")
_LOT = re.compile(r"LOT file:.*?\bname=(?P<name>\S+).*?\bmime=(?P<mime>[0-9A-Fa-f]{8})")
_DEVICE_ERROR = re.compile(
    r"(no supported devices|usb_claim_interface|failed to open|open failed|lost device|"
    r"no rtl-sdr|device not found)",
    re.IGNORECASE,
)

# MIME hashes used by HD Radio LOT (large object transfer) files.
MIME_PRIMARY_IMAGE = "BE4B7536"  # per-track cover art
MIME_STATION_LOGO = "D9C72536"   # station logo

# Roughly the MER (dB) at which reception is considered excellent.
_MER_FULL_SCALE_DB = 16.0


class HdLogParser:
    """Accumulates state from nrsc5 log lines. Safe to feed from a different thread."""

    def __init__(self, max_lines: int = 300):
        self._lock = threading.Lock()
        self._lines: Deque[str] = deque(maxlen=max_lines)
        self._reset_unlocked()

    # ------------------------------------------------------------------ state
    def _reset_unlocked(self) -> None:
        self.synchronized = False
        self.station_name: Optional[str] = None
        self.slogan: Optional[str] = None
        self.title: Optional[str] = None
        self.artist: Optional[str] = None
        self.album: Optional[str] = None
        self.genre: Optional[str] = None
        self.bitrate_kbps: Optional[float] = None
        self.ber: Optional[float] = None
        self.mer_lower: Optional[float] = None
        self.mer_upper: Optional[float] = None
        self.programs: Dict[int, Dict[str, Optional[str]]] = {}
        self.device_error: Optional[str] = None
        self.last_error: Optional[str] = None
        self.cover_name: Optional[str] = None
        self.logo_name: Optional[str] = None
        self.updated_at = time.time()
        self._lines.clear()

    def reset(self) -> None:
        with self._lock:
            self._reset_unlocked()

    # ---------------------------------------------------------------- feeding
    def feed(self, raw_line: str) -> None:
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            return

        with self._lock:
            self._lines.append(line)

            match = _PREFIX.match(line)
            level = match.group("level") if match else None
            msg = line[match.end():].strip() if match else line.strip()

            if _DEVICE_ERROR.search(msg):
                self.device_error = msg
            if level == "ERROR":
                self.last_error = msg

            self._handle_message(msg)
            self.updated_at = time.time()

    def _handle_message(self, msg: str) -> None:
        lowered = msg.lower()

        # Sync state ("Synchronized!" / "Lost synchronization!")
        if lowered.startswith("lost synchronization"):
            self.synchronized = False
            self._clear_track_unlocked()
            return
        if lowered.startswith("synchronized"):
            self.synchronized = True
            return

        kv = _KEY_VALUE.match(msg)
        if kv:
            key, val = kv.group("key"), kv.group("val").strip() or None
            if key == "Title":
                # A new Title starts a new ID3 block; drop fields from the previous track
                # so a track that lacks an artist doesn't inherit the last one.
                self.artist = self.album = self.genre = None
                self.title = val
            elif key == "Artist":
                self.artist = val
            elif key == "Album":
                self.album = val
            elif key == "Genre":
                self.genre = val
            elif key == "Station name":
                self.station_name = val
            elif key == "Slogan":
                self.slogan = val
            return

        prog = _PROGRAM.match(msg)
        if prog:
            self.programs[int(prog.group("n"))] = {
                "access": prog.group("access").strip() or None,
                "type": prog.group("type").strip() or None,
            }
            return

        lot = _LOT.search(msg)
        if lot:
            name, mime = lot.group("name"), lot.group("mime").upper()
            if mime == MIME_PRIMARY_IMAGE:
                self.cover_name = name
            elif mime == MIME_STATION_LOGO:
                self.logo_name = name
            return

        bitrate = _BITRATE.search(msg)
        if bitrate:
            self.bitrate_kbps = float(bitrate.group("br"))

        mer = _MER.search(msg)
        if mer:
            self.mer_lower = float(mer.group("lo"))
            self.mer_upper = float(mer.group("hi"))

        ber = _BER.search(msg)
        if ber:
            try:
                self.ber = float(ber.group("ber"))
            except ValueError:
                pass

    def _clear_track_unlocked(self) -> None:
        self.title = self.artist = self.album = self.genre = None

    # --------------------------------------------------------------- read API
    @property
    def is_synchronized(self) -> bool:
        with self._lock:
            return self.synchronized

    @property
    def has_station_info(self) -> bool:
        with self._lock:
            return bool(self.station_name) or bool(self.programs)

    def recent_lines(self, limit: int = 100) -> List[str]:
        with self._lock:
            return list(self._lines)[-limit:]

    def snapshot(self) -> dict:
        """Return a plain-dict copy of the current state."""
        with self._lock:
            mers = [m for m in (self.mer_lower, self.mer_upper) if m is not None]
            mer_avg = sum(mers) / len(mers) if mers else None
            quality = None
            if mer_avg is not None:
                quality = max(0, min(100, round(mer_avg / _MER_FULL_SCALE_DB * 100)))
            return {
                "synchronized": self.synchronized,
                "station_name": self.station_name,
                "slogan": self.slogan,
                "title": self.title,
                "artist": self.artist,
                "album": self.album,
                "genre": self.genre,
                "bitrate_kbps": self.bitrate_kbps,
                "ber": self.ber,
                "mer_lower": self.mer_lower,
                "mer_upper": self.mer_upper,
                "mer_avg": mer_avg,
                "signal_quality": quality,
                "programs": {k: dict(v) for k, v in self.programs.items()},
                "cover_name": self.cover_name,
                "logo_name": self.logo_name,
                "device_error": self.device_error,
                "last_error": self.last_error,
                "updated_at": self.updated_at,
            }
