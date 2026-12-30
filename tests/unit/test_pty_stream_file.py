"""Tests for PtyStreamFile — framed rolling buffer for PTY output + resizes."""

import base64
import json
from pathlib import Path

from flow_sdk.compute.providers.desktop.pty_stream_file import PtyStreamFile


def test_write_and_read(tmp_path: Path):
    """Write 3 chunks, read_all() returns concatenation; frames preserved."""
    f = PtyStreamFile(tmp_path / "session.pty", cols=100, rows=30)
    f.write(b"chunk1")
    f.write(b"chunk2")
    f.write(b"chunk3")
    assert f.read_all() == b"chunk1chunk2chunk3"

    frames = f.read_frames()
    assert frames["v"] == 1
    assert (frames["cols"], frames["rows"]) == (100, 30)
    assert [e[0] for e in frames["events"]] == ["o", "o", "o"]
    assert base64.b64decode(frames["events"][0][1]) == b"chunk1"


def test_generation_scoped_read_excludes_stale_composer_history(tmp_path: Path):
    f = PtyStreamFile(tmp_path / "session.pty")
    f.write(b"old composer marker", seq=1)
    f.write(b"current boot interstitial", seq=2)

    assert f.read_output_after_seq(1) == b"current boot interstitial"

    f.write(b"current composer marker", seq=3)
    assert f.read_output_after_seq(1) == (
        b"current boot interstitialcurrent composer marker"
    )


def test_output_snapshot_reports_upper_sequence(tmp_path: Path):
    f = PtyStreamFile(tmp_path / "snapshot.pty")
    f.write(b"old generation", seq=4)
    f.write(b"current A", seq=5)
    f.write(b"current B", seq=6)

    assert f.read_output_snapshot_after_seq(4) == (b"current Acurrent B", 6)


def test_resize_frames_interleave(tmp_path: Path):
    """Resize frames land at their exact positions between output frames."""
    f = PtyStreamFile(tmp_path / "session.pty", cols=100, rows=30)
    f.write(b"before")
    f.write_resize(80, 24)
    f.write(b"after")
    f.write_resize(60, 20)

    events = f.read_frames()["events"]
    assert events == [
        ["o", base64.b64encode(b"before").decode()],
        ["r", [80, 24]],
        ["o", base64.b64encode(b"after").decode()],
        ["r", [60, 20]],
    ]
    # resize frames are excluded from raw concatenation
    assert f.read_all() == b"beforeafter"


def test_creates_parent_dirs(tmp_path: Path):
    """Write to nested path, parent directories created."""
    nested = tmp_path / "a" / "b" / "c" / "session.pty"
    f = PtyStreamFile(nested)
    f.write(b"hello")
    assert nested.exists()
    assert f.read_all() == b"hello"


def test_rolling_truncation_at_frame_boundaries(tmp_path: Path):
    """Exceeding the cap drops whole frames from the front; file stays valid
    JSONL and the surviving content is a suffix of what was written."""
    max_size = 64 * 1024
    f = PtyStreamFile(tmp_path / "session.pty", cols=100, rows=30, max_size_bytes=max_size)

    all_data = b""
    for i in range(120):
        chunk = (f"line-{i:04d}-".encode() + bytes([65 + i % 26]) * 1024)
        f.write(chunk)
        all_data += chunk

    assert f.size <= max_size
    survived = f.read_all()
    assert survived  # something retained
    assert all_data.endswith(survived)  # exact frame-suffix, nothing torn
    # every line in the file is valid JSON (no mid-frame cuts)
    raw_lines = (tmp_path / "session.pty").read_bytes().split(b"\n")
    for line in raw_lines:
        if line:
            json.loads(line)


def test_truncation_rewrites_header_to_effective_size(tmp_path: Path):
    """Dropping a resize frame folds its size into the rewritten header."""
    max_size = 8 * 1024
    f = PtyStreamFile(tmp_path / "session.pty", cols=100, rows=30, max_size_bytes=max_size)
    f.write(b"x" * 1024)
    f.write_resize(64, 18)  # this frame will be dropped by truncation
    for _ in range(20):
        f.write(b"y" * 1024)

    frames = f.read_frames()
    assert f.size <= max_size
    # the dropped resize must now be the header size
    assert (frames["cols"], frames["rows"]) == (64, 18)
    assert all(e[0] == "o" for e in frames["events"])


def test_legacy_raw_file_detected(tmp_path: Path):
    """Pre-framing raw .pty files surface as v0 with one output frame."""
    p = tmp_path / "legacy.pty"
    p.write_bytes(b"\x1b[31mlegacy raw bytes\x1b[0m")
    f = PtyStreamFile(p)
    frames = f.read_frames()
    assert frames["v"] == 0
    assert frames["cols"] is None and frames["rows"] is None
    assert base64.b64decode(frames["events"][0][1]) == b"\x1b[31mlegacy raw bytes\x1b[0m"
    assert f.read_all() == b"\x1b[31mlegacy raw bytes\x1b[0m"


def _make_chimera(p: Path, raw: bytes, frames: list) -> None:
    """Simulate a pre-upgrade-path build: framed lines appended headerless
    onto a legacy raw file (the chimera that used to taint replay as v0)."""
    p.write_bytes(raw)
    with open(p, "ab") as fh:
        for frame in frames:
            fh.write(json.dumps(frame).encode() + b"\n")


def test_chimera_read_salvages_framed_tail(tmp_path: Path):
    """Raw legacy prefix + framed tail: read_frames surfaces the tail as v1
    from its first resize frame (where size becomes known), not v0."""
    p = tmp_path / "chimera.pty"
    b64 = base64.b64encode(b"post-upgrade output").decode()
    _make_chimera(
        p,
        b"\x1b7\x1b[r\x1b[?25h raw legacy bytes \x1b[H\nmore raw\n",
        [["o", b64, 7], ["r", [120, 40]], ["o", b64, 8], ["o", b64, 9]],
    )
    f = PtyStreamFile(p)
    frames = f.read_frames()
    assert frames["v"] == 1
    assert (frames["cols"], frames["rows"]) == (120, 40)
    # retained from the first resize frame onward — the sizeless "o" dropped
    assert frames["events"] == [["r", [120, 40]], ["o", b64, 8], ["o", b64, 9]]
    assert f.max_seq() == 9  # seq epoch continues across the salvage


def test_chimera_write_upgrades_in_place(tmp_path: Path):
    """First append to a chimera rewrites it as a proper v1 file: header +
    salvaged tail + the new frame; the raw legacy prefix is dropped.

    The old writer glued its FIRST appended line onto the raw bytes (no
    leading newline) — that frame is unparseable and sacrificed; salvage
    starts at the first clean resize frame.
    """
    p = tmp_path / "chimera.pty"
    b64 = base64.b64encode(b"tail").decode()
    _make_chimera(
        p,
        b"raw legacy \x1b[31mbytes\x1b[0m",  # no trailing newline — glues next line
        [["o", b64, 2], ["r", [90, 25]], ["o", b64, 3]],
    )
    f = PtyStreamFile(p, cols=100, rows=30)
    f.write(b"fresh", seq=4)
    assert p.read_bytes().startswith(b'{"v": 1')
    frames = f.read_frames()
    assert frames["v"] == 1
    assert (frames["cols"], frames["rows"]) == (90, 25)
    assert frames["events"] == [
        ["r", [90, 25]],
        ["o", b64, 3],
        ["o", base64.b64encode(b"fresh").decode(), 4],
    ]
    assert f.read_all() == b"tailfresh"


def test_pure_legacy_write_upgrade_starts_fresh(tmp_path: Path):
    """First append to a pure pre-framing file (no salvageable tail) starts a
    fresh v1 file at the constructor size; the raw bytes are dropped."""
    p = tmp_path / "legacy.pty"
    p.write_bytes(b"\x1b[31mold raw output\x1b[0m")
    f = PtyStreamFile(p, cols=100, rows=30)
    f.write(b"fresh", seq=1)
    frames = f.read_frames()
    assert frames["v"] == 1
    assert (frames["cols"], frames["rows"]) == (100, 30)
    assert frames["events"] == [["o", base64.b64encode(b"fresh").decode(), 1]]


def test_chimera_without_resize_frame_stays_v0(tmp_path: Path):
    """A framed tail with no resize frame has no known size — replaying it at
    a guessed width garbles, so the whole file stays legacy v0."""
    p = tmp_path / "chimera.pty"
    b64 = base64.b64encode(b"tail").decode()
    _make_chimera(p, b"raw legacy bytes", [["o", b64, 1], ["o", b64, 2]])
    frames = PtyStreamFile(p).read_frames()
    assert frames["v"] == 0
    assert frames["cols"] is None and frames["rows"] is None
    assert len(frames["events"]) == 1  # whole blob as one legacy frame


def test_chimera_torn_tail_still_salvaged(tmp_path: Path):
    """A torn final line (crash mid-append) doesn't forfeit the salvage."""
    p = tmp_path / "chimera.pty"
    b64 = base64.b64encode(b"tail").decode()
    _make_chimera(p, b"raw legacy bytes\n", [["r", [80, 24]], ["o", b64, 5]])
    with open(p, "ab") as fh:
        fh.write(b'["o", "TORN')  # no newline, invalid json
    frames = PtyStreamFile(p).read_frames()
    assert frames["v"] == 1
    assert (frames["cols"], frames["rows"]) == (80, 24)
    assert frames["events"] == [["r", [80, 24]], ["o", b64, 5]]


def test_torn_tail_line_dropped(tmp_path: Path):
    """A crash mid-write leaves a torn last line — reader drops it silently."""
    f = PtyStreamFile(tmp_path / "session.pty", cols=100, rows=30)
    f.write(b"good frame")
    with open(tmp_path / "session.pty", "ab") as fh:
        fh.write(b'["o", "TORN')  # no newline, invalid b64/json
    frames = f.read_frames()
    assert len(frames["events"]) == 1
    assert f.read_all() == b"good frame"


def test_delete(tmp_path: Path):
    """Write data, delete(), exists returns False, read_all() returns b""."""
    f = PtyStreamFile(tmp_path / "session.pty")
    f.write(b"data")
    assert f.exists is True

    f.delete()
    assert f.exists is False
    assert f.read_all() == b""
    assert f.read_frames() is None


def test_read_nonexistent(tmp_path: Path):
    """read_all() on fresh instance returns b""."""
    f = PtyStreamFile(tmp_path / "nonexistent.pty")
    assert f.read_all() == b""
    assert f.read_frames() is None


def test_empty_write_is_noop(tmp_path: Path):
    """write(b"") does not crash and does not create the file."""
    f = PtyStreamFile(tmp_path / "session.pty")
    f.write(b"")
    assert f.exists is False


# ── terminal modes across a cut / a new process ─────────────────────────────
# A fullscreen TUI (Claude Code) switches to the alternate screen and turns on
# mouse capture ONCE, at startup. Replay rebuilds the terminal from what the
# file still holds, so a cut that drops that frame, or a respawned process
# writing after one that died fullscreen, leaves the rebuilt terminal in the
# wrong screen — and the mouse wheel has nothing to scroll (docs/pty-scroll.md,
# issues 2 and 4).

_FULLSCREEN = b"\x1b[?1049h\x1b[?1003h\x1b[?1006h"


def test_truncation_keeps_the_modes_in_force_at_the_cut(tmp_path: Path):
    f = PtyStreamFile(tmp_path / "s.pty", max_size_bytes=8 * 1024)
    f.write(_FULLSCREEN + b"tui boot", seq=1)
    for i in range(20):
        f.write(b"y" * 1024, seq=i + 2)

    survived = f.read_all()
    assert b"tui boot" not in survived  # the frame that set the modes is gone
    assert survived.startswith(_FULLSCREEN)


def test_truncation_does_not_reapply_modes_that_were_turned_off(tmp_path: Path):
    f = PtyStreamFile(tmp_path / "s.pty", max_size_bytes=8 * 1024)
    f.write(_FULLSCREEN + b"tui", seq=1)
    f.write(b"\x1b[?1006l\x1b[?1003l\x1b[?1049l$ ", seq=2)
    for i in range(20):
        f.write(b"y" * 1024, seq=i + 3)

    assert f.read_all().startswith(b"y")


def test_modes_survive_repeated_truncation(tmp_path: Path):
    f = PtyStreamFile(tmp_path / "s.pty", max_size_bytes=8 * 1024)
    f.write(b"\x1b[?1049h\x1b[?1003;1006h" + b"tui", seq=1)  # a parameter list
    for i in range(200):  # many cuts; the carried modes are themselves cut again
        f.write(b"y" * 1024, seq=i + 2)

    assert f.read_all().startswith(_FULLSCREEN)


def test_new_generation_resets_what_the_dead_process_left_on(tmp_path: Path):
    path = tmp_path / "s.pty"
    PtyStreamFile(path).write(_FULLSCREEN + b"old tui", seq=1)

    respawned = PtyStreamFile(path)  # recovery respawns into the SAME file
    respawned.mark_new_generation()
    respawned.write(b"$ ", seq=2)

    data = respawned.read_all()
    reset = data[len(_FULLSCREEN + b"old tui") : -len(b"$ ")]
    for mode in (b"\x1b[?1049l", b"\x1b[?1003l", b"\x1b[?1006l"):
        assert mode in reset
    # the reset carries no seq: generation-scoped readers never see it
    assert respawned.read_output_after_seq(1) == b"$ "
    assert respawned.max_seq() == 2


def test_new_generation_on_a_fresh_file_writes_nothing(tmp_path: Path):
    f = PtyStreamFile(tmp_path / "s.pty")
    f.mark_new_generation()
    assert not f.exists


def test_time_marks_are_not_frames(tmp_path: Path, monkeypatch):
    """A time mark is written before output at most once a second; no reader serves it and it
    has no frame number, so replay, ``since`` and the base after a truncation are unchanged."""
    import time as _time

    clock = [1000.0]
    monkeypatch.setattr(_time, "time", lambda: clock[0])
    sf = PtyStreamFile(tmp_path / "s.pty", max_size_bytes=4000)
    sf.write(b"a", 1)
    sf.write(b"b", 2)  # same second: no second mark
    clock[0] += 2
    sf.write(b"c", 3)
    lines = [json.loads(line) for line in (tmp_path / "s.pty").read_bytes().splitlines()[1:]]
    assert [f[0] for f in lines] == ["t", "o", "o", "t", "o"]
    assert lines[0] == ["t", 1000000] and lines[3] == ["t", 1002000]
    assert [e[2] for e in sf.read_frames()["events"]] == [1, 2, 3]
    assert [e[2] for e in sf._read_frames(since_frame=2)["events"]] == [3]

    for seq in range(4, 400):  # every write a second apart: a mark each, then truncation
        clock[0] += 1
        sf.write(b"x" * 20, seq)
    frames = sf.read_frames()
    assert frames["base"] > 0
    first = next(e for e in frames["events"] if len(e) > 2)
    # Frame numbers still count output only: seq N is frame N-1, so the first seq kept sits at
    # base (plus one for a carried-modes frame, which these bytes never need).
    assert frames["base"] == first[2] - 1


def test_output_printed_in_the_last_minute_is_counted_per_terminal(monkeypatch):
    """What a window-freeze report asks the backend: bytes per terminal, the last minute only."""
    import time as _time

    from flow_sdk.compute.providers.desktop.pty_session_manager import PtyState

    clock = [5000.0]
    monkeypatch.setattr(_time, "time", lambda: clock[0])
    state = PtyState(pty_key=("node", "provider", "shell-1"))
    state.next_seq(100)
    clock[0] += 30
    state.next_seq(50)
    assert state.output_last_minute() == 150
    clock[0] += 45  # the first chunk is now older than a minute
    assert state.output_last_minute() == 50
    state.next_seq(1)
    assert sorted(state.output_bytes.values()) == [1, 50]  # the old slot was let go
