"""
Unit tests for the nrsc5 log parser.

The sample lines below are hand-written to match nrsc5's documented log shape
("HH:MM:SS LEVEL file.c:N: message"). If you see metadata not updating on real
hardware, compare these against GET /api/hd/debug/log and adjust the regexes in
app/services/hd_log_parser.py.

Run with:  cd backend && python -m pytest tests   (or: python tests/test_hd_log_parser.py)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services.hd_log_parser import HdLogParser  # noqa: E402


def feed(parser, text):
    for line in text.strip().splitlines():
        parser.feed(line)


def test_sync_and_loss():
    p = HdLogParser()
    feed(p, "02:27:15 INFO  sync.c:222: Synchronized!")
    assert p.is_synchronized
    feed(p, "02:30:00 INFO  sync.c:300: Lost synchronization!")
    assert not p.is_synchronized


def test_track_metadata_and_stale_clearing():
    p = HdLogParser()
    feed(p, """
12:00:01 INFO  main.c:210: Station name: WXYZ-FM
12:00:01 INFO  main.c:211: Slogan: Your Music
12:00:05 INFO  main.c:260: Title: Song One
12:00:05 INFO  main.c:261: Artist: Band A
12:00:05 INFO  main.c:262: Album: Album A
12:00:05 INFO  main.c:263: Genre: Rock
""")
    s = p.snapshot()
    assert s["station_name"] == "WXYZ-FM"
    assert s["slogan"] == "Your Music"
    assert (s["title"], s["artist"], s["album"], s["genre"]) == ("Song One", "Band A", "Album A", "Rock")

    # A new track without artist/album must not inherit the previous track's values
    feed(p, "12:04:00 INFO  main.c:260: Title: Station ID")
    s = p.snapshot()
    assert s["title"] == "Station ID"
    assert s["artist"] is None and s["album"] is None and s["genre"] is None


def test_sync_loss_clears_track():
    p = HdLogParser()
    feed(p, """
12:00:05 INFO  main.c:260: Title: Song One
12:00:05 INFO  main.c:261: Artist: Band A
12:01:00 INFO  sync.c:300: Lost synchronization!
""")
    s = p.snapshot()
    assert s["title"] is None and s["artist"] is None


def test_programs_table():
    p = HdLogParser()
    feed(p, """
12:00:02 INFO  main.c:300: Audio program 0: public, type: Classic Rock, sound experience 0
12:00:02 INFO  main.c:300: Audio program 1: public, type: Jazz, sound experience 0
""")
    s = p.snapshot()
    assert s["programs"][0]["type"] == "Classic Rock"
    assert s["programs"][1]["type"] == "Jazz"
    assert p.has_station_info


def test_signal_quality():
    p = HdLogParser()
    feed(p, """
12:00:06 INFO  main.c:340: BER: 0.000432, avg: 0.000500, min: 0.000100, max: 0.001000
12:00:06 INFO  main.c:341: MER: 12.0 dB (lower), 14.0 dB (upper)
12:00:06 INFO  main.c:342: Audio bit rate: 81.0 kbps
""")
    s = p.snapshot()
    assert abs(s["ber"] - 0.000432) < 1e-9
    assert s["mer_avg"] == 13.0
    assert s["signal_quality"] == 81  # 13 / 16 dB
    assert s["bitrate_kbps"] == 81.0


def test_signal_quality_is_clamped():
    p = HdLogParser()
    feed(p, "12:00:06 INFO  main.c:341: MER: 40.0 dB (lower), 40.0 dB (upper)")
    assert p.snapshot()["signal_quality"] == 100
    feed(p, "12:00:07 INFO  main.c:341: MER: -5.0 dB (lower), -5.0 dB (upper)")
    assert p.snapshot()["signal_quality"] == 0


def test_lot_artwork_names():
    p = HdLogParser()
    feed(p, """
12:00:08 INFO  main.c:400: LOT file: port=1002 lot=7 name=cover_7.jpg size=20000 mime=BE4B7536
12:00:08 INFO  main.c:400: LOT file: port=1003 lot=9 name=logo_9.png size=9000 mime=D9C72536
12:00:08 INFO  main.c:400: LOT file: port=1004 lot=3 name=TMT_1_2_3.png size=500 mime=4EB03469
""")
    s = p.snapshot()
    assert s["cover_name"] == "cover_7.jpg"
    assert s["logo_name"] == "logo_9.png"


def test_device_errors_are_captured():
    p = HdLogParser()
    feed(p, "No supported devices found.")
    assert p.snapshot()["device_error"] == "No supported devices found."


def test_unrecognised_and_blank_lines_are_ignored():
    p = HdLogParser()
    feed(p, """
Found Rafael Micro R820T tuner
12:00:01 INFO  main.c:65: Gain: 19.7 dB, CNR: 11.571646 dB
""")
    p.feed("")
    p.feed("   ")
    s = p.snapshot()
    assert s["title"] is None and not s["synchronized"]
    assert len(p.recent_lines()) == 2


def test_reset():
    p = HdLogParser()
    feed(p, "02:27:15 INFO  sync.c:222: Synchronized!")
    p.reset()
    assert not p.is_synchronized and p.recent_lines() == []


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS", t.__name__)
    print(f"{len(tests)} tests passed")
