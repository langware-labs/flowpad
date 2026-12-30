"""PTY Stream File - Framed rolling buffer for PTY output persistence.

Persists PTY output to disk as a framed JSONL file (.pty) so that a client
can faithfully REPLAY the session after reattach (page refresh / server
restart). Faithful replay requires two things the old raw-byte format could
not provide (validated by the replay-equivalence fuzz matrix in
tests/pty_fuzz/):

1. **Resize events at their exact stream positions.** PTY output is
   calibrated to the winsize in effect when it was emitted; replaying bytes
   at any other width garbles cursor-relative repaints (ink/Claude TUIs).
   Every actual winsize change — including the attach-time repaint jiggle —
   is recorded as a frame.
2. **Frame-boundary truncation.** The rolling cap drops whole frames from
   the front (never splitting an escape sequence mid-byte) and rewrites the
   header so it reflects the winsize in effect at the first retained frame.

File format (JSONL, one JSON value per line):

    {"v": 1, "cols": 100, "rows": 30}      # header: format version + size
    ["o", "<base64 output chunk>", 42]      # output frame (one PTY read) + seq
    ["r", [80, 24]]                         # resize frame (cols, rows)
    ["t", 1798445070984]                    # time mark (epoch ms) of the output after it

A time mark is written before an output frame at most once a second, so "what
was printed at 14:37" has an answer. It is not a frame: no reader serves it,
and it has no frame number (``base``, checkpoints and ``since`` count ``o``/``r``
lines only).

Legacy files (raw bytes, pre-framing) are detected by a non-``{`` first byte
and surfaced as a single output frame with an unknown (``None``) size.
Pre-upgrade-path builds appended framed lines onto such legacy files without
a header ("chimera" files: raw prefix + framed tail), which the first-byte
sniff tainted as v0 forever — permanently disabling replay for that shell.
Both sides now recover: ``read_frames`` salvages the contiguous framed tail
(from its first resize frame, where size becomes known), and the writer
upgrades a legacy file in place before its first append so new frames land
in a proper v1 file. The raw legacy prefix is dropped on upgrade — it has no
recorded size, so it was never replayable (the frontend skips v0 streams).

Output frames are written from the PTY read thread; resize frames from the
event loop. A small lock keeps concurrent appends from tearing lines.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from pathlib import Path

from flow_sdk import toplog
from flow_sdk.capsules.atomic import atomic_write
from flow_sdk.instances.atomic import read_json

# Truncate down to this fraction of max when the cap is exceeded, so the
# (read + rewrite) compaction amortizes instead of running on every write.
_TRUNCATE_TO_FRACTION = 0.75

# Replay rebuilds the terminal from what the file still holds. A fullscreen TUI
# (Claude Code) sets its screen and mouse modes ONCE, at startup, so these must
# survive a cut and must not outlive the process that set them — otherwise the
# rebuilt terminal is on the wrong screen and the mouse wheel has nothing to
# scroll (docs/pty-scroll.md, issues 2 and 4).
_PRIVATE_MODE = re.compile(rb"\x1b\[\?([0-9;]+)([hl])")
_ALT_SCREEN = frozenset({47, 1047, 1049})
_MOUSE_TRACKING = frozenset({9, 1000, 1002, 1003})
_MOUSE_ENCODING = frozenset({1006, 1016})
_FLAGS = frozenset({1, 1004, 2004})  # cursor keys, focus reporting, bracketed paste
# Everything a dead process can leave on, turned off; written before a new
# process's first output into the same file.
_GENERATION_RESET = b"\x1b[?1049l\x1b[?1003l\x1b[?1006l\x1b[?1016l\x1b[?1004l\x1b[?2004l\x1b[?1l\x1b[?25h"


def _modes_in_force(output: bytes) -> bytes:
    """The escape sequences that re-establish the modes ``output`` leaves on."""
    alt = mouse = encoding = None
    flags: set[int] = set()
    cursor_hidden = False
    for m in _PRIVATE_MODE.finditer(output):
        on = m.group(2) == b"h"
        for param in m.group(1).split(b";"):
            if not param.isdigit():
                continue
            mode = int(param)
            if mode in _ALT_SCREEN:
                alt = mode if on else None
            elif mode in _MOUSE_TRACKING:
                mouse = mode if on else None
            elif mode in _MOUSE_ENCODING:
                encoding = mode if on else None
            elif mode in _FLAGS:
                (flags.add if on else flags.discard)(mode)
            elif mode == 25:
                cursor_hidden = not on
    active = [m for m in (alt, mouse, encoding) if m is not None] + sorted(flags)
    return b"".join(b"\x1b[?%dh" % m for m in active) + (b"\x1b[?25l" if cursor_hidden else b"")


class PtyStreamFile:
    """Framed rolling buffer persisting PTY output + resize events to disk.

    Args:
        path: Filesystem path for the .pty file.
        cols/rows: Initial terminal size (header of a fresh file).
        max_size_bytes: Maximum file size before frame-boundary truncation
            (default 30 MB on-disk, i.e. ~22.5 MB of raw output after base64).
    """

    def __init__(
        self,
        path: Path,
        cols: int = 80,
        rows: int = 24,
        max_size_bytes: int = 30 * 1024 * 1024,
    ) -> None:
        self._path = path
        self._max_size_bytes = max_size_bytes
        self._cols = cols
        self._rows = rows
        self._lock = threading.Lock()
        # Cached on-disk size — writes are append-only through this instance,
        # so one stat at first use replaces a stat per PTY chunk (hot path).
        self._size: int | None = None
        self._marked_at = 0.0  # when the last time mark was written

    # ── writing ──────────────────────────────────────────────────────────────

    def write(self, data: bytes, seq: int | None = None) -> None:
        """Append an output frame. Creates the file (with header) on first write.

        ``seq`` is the per-session output counter — recorded so a replaying
        client can dedup frames against live WS chunks (which carry the same
        seq) without double-applying output.
        """
        if not data:
            return
        frame = ["o", base64.b64encode(data).decode("ascii")]
        if seq is not None:
            frame.append(seq)
        line = json.dumps(frame)
        now = time.time()
        if now - self._marked_at >= 1.0:
            self._marked_at = now
            line = json.dumps(["t", int(now * 1000)]) + "\n" + line
        self._append_line(line)

    def mark_new_generation(self) -> None:
        """Turn off the modes a previous process left on, before a new one writes.

        Recovery respawns into the SAME file. A process that died on the
        alternate screen with mouse capture on never wrote the resets, so
        replay would hand the new process's output a fullscreen canvas with no
        scrollback. The frame carries no seq: generation-scoped readers
        (``read_output_after_seq``, ``max_seq``) never see it.
        """
        if not self.size:
            return
        self._append_line(json.dumps(["o", base64.b64encode(_GENERATION_RESET).decode("ascii")]))

    def write_resize(self, cols: int, rows: int) -> None:
        """Append a resize frame. Every actual winsize change must be recorded —
        including repaint-jiggle flips — or replay interprets subsequent output
        at the wrong width."""
        self._append_line(json.dumps(["r", [cols, rows]]))

    def _append_line(self, line: str) -> None:
        with self._lock:
            if self._size is None:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._size = self._path.stat().st_size if self._path.exists() else 0
                if self._size:
                    self._upgrade_legacy_in_place()
            payload = (line + "\n").encode()
            if self._size == 0:
                payload = (
                    json.dumps({"v": 1, "cols": self._cols, "rows": self._rows}) + "\n"
                ).encode() + payload
            with open(self._path, "ab") as f:
                f.write(payload)
            self._size += len(payload)

            if self._size > self._max_size_bytes:
                self._truncate_front()

    def _upgrade_legacy_in_place(self) -> None:
        """One-time rewrite of a pre-framing (or chimera) file to framed v1.

        Runs before the first append of this instance, so framed frames never
        land headerless on a legacy file (the chimera that taints the whole
        file as v0 and disables replay). A salvageable framed tail (appended
        by a pre-upgrade-path build) is retained; the raw legacy prefix is
        dropped — without a recorded size it was never replayable anyway.
        Called under ``self._lock`` with ``self._size`` freshly stat'ed.
        """
        with open(self._path, "rb") as f:
            if f.read(1) == b"{":
                return  # already framed
        raw = self._path.read_bytes()
        salvaged = self._salvage_framed_tail(raw)
        if salvaged is not None:
            events, (cols, rows) = salvaged
            body = b"".join(json.dumps(e).encode() + b"\n" for e in events)
        else:
            events, (cols, rows), body = [], (self._cols, self._rows), b""
        new_raw = json.dumps({"v": 1, "cols": cols, "rows": rows}).encode() + b"\n" + body
        self._path.write_bytes(new_raw)
        self._size = len(new_raw)

    @staticmethod
    def _salvage_framed_tail(raw: bytes) -> tuple[list, tuple[int, int]] | None:
        """Recover the contiguous framed suffix of a legacy-prefixed file.

        Pre-upgrade-path builds appended framed JSONL lines onto raw legacy
        files. Walk lines from the END while they parse as frames (the framed
        tail is a contiguous suffix; raw bytes at the boundary fail to parse),
        then retain from the first resize frame onward — output before it has
        no known winsize, and replaying at a guessed width garbles. Returns
        ``(events, (cols, rows) at the first retained frame)`` or ``None``
        when nothing faithfully replayable is recoverable.
        """
        lines = raw.split(b"\n")
        frames: list = []
        skipped_torn = False
        for line in reversed(lines):
            if not line:
                if frames:
                    break  # blank line inside raw region — stop
                continue  # trailing split artifact
            try:
                frame = json.loads(line)
            except ValueError:
                # Tolerate one torn final line (crash mid-append), same as
                # the framed reader; any earlier parse failure is raw bytes.
                if frames or skipped_torn:
                    break
                skipped_torn = True
                continue
            if isinstance(frame, list) and frame[:1] == ["t"]:
                continue  # a time mark, not a frame
            if not (isinstance(frame, list) and len(frame) in (2, 3) and frame[0] in ("o", "r")):
                break
            frames.append(frame)
        frames.reverse()
        for i, frame in enumerate(frames):
            if frame[0] == "r":
                try:
                    cols, rows = int(frame[1][0]), int(frame[1][1])
                except (TypeError, ValueError, IndexError):
                    continue
                return frames[i:], (cols, rows)
        return None  # no resize frame — size unknown for the whole tail

    def _truncate_front(self) -> None:
        """Drop whole frames from the front until under the compaction target.

        The header is rewritten to the winsize in effect at the first retained
        frame (tracked through any dropped resize frames), and the terminal
        modes still in force at the cut are carried in a first output frame.
        """
        t0 = time.monotonic()
        target = int(self._max_size_bytes * _TRUNCATE_TO_FRACTION)
        raw = self._path.read_bytes()
        lines = raw.split(b"\n")
        # lines[0] is the header; trailing element after final \n is b""
        header = self._parse_header(lines[0])
        cols, rows = header["cols"], header["rows"]

        size = len(raw)
        drop = 1  # index of first retained frame line (0 is the header)
        dropped_output: list[bytes] = []
        marks = 0  # time marks among the dropped lines: they have no frame number
        while drop < len(lines) - 1 and size > target:
            line = lines[drop]
            try:
                frame = json.loads(line)
                if frame[0] == "r":
                    cols, rows = int(frame[1][0]), int(frame[1][1])
                elif frame[0] == "o":
                    dropped_output.append(base64.b64decode(frame[1]))
                elif frame[0] == "t":
                    marks += 1
            except (ValueError, IndexError, TypeError):
                pass  # malformed line (e.g. torn tail) — drop it
            size -= len(line) + 1
            drop += 1

        retained = lines[drop:]
        modes = _modes_in_force(b"".join(dropped_output))
        # `base` = the absolute number of the first retained frame, so a replay
        # checkpoint ("the state after frame N") stays addressable across cuts.
        # The synthetic modes frame takes the number of the last dropped frame.
        base = header["base"] + (drop - 1) - marks - (1 if modes else 0)
        if modes:
            retained = [json.dumps(["o", base64.b64encode(modes).decode("ascii")]).encode(), *retained]
        new_header = json.dumps({"v": 1, "cols": cols, "rows": rows, "base": base}).encode()
        new_raw = new_header + b"\n" + b"\n".join(retained)
        self._path.write_bytes(new_raw)
        self._size = len(new_raw)
        # Runs on the PTY reader thread holding the file lock; a resize from the
        # event loop waits on the same lock for this long.
        toplog.log(
            "pty", "stream_truncate file=%s bytes_before=%s bytes_after=%s ms=%.0f",
            self._path.name, len(raw), len(new_raw), (time.monotonic() - t0) * 1000,
        )

    # ── reading ──────────────────────────────────────────────────────────────

    def read_frames(self) -> dict | None:
        """Every frame. See ``_read_frames``, which this is the whole-file case of."""
        return self._read_frames()

    def _read_frames(self, since_frame: int | None = None) -> dict | None:
        """Return ``{"v", "cols", "rows", "base", "events"}`` or None if no file.

        ``events`` is a list of ``["o", b64]`` / ``["r", [cols, rows]]`` frames.
        Legacy raw files are surfaced as v0 with a single output frame and
        ``cols``/``rows`` of None (size unknown — recorded before framing) —
        unless a framed tail appended by a pre-upgrade-path build can be
        salvaged, in which case that tail is surfaced as v1 (replayable).
        A torn final line (crash mid-write) is dropped silently.

        ``since_frame`` starts the events at that absolute frame, and the frames before
        it are NEVER parsed — skipping them is the only reason a checkpoint saves
        anything, since the parse of a long session is the dominant cost here.
        """
        if not self._path.exists():
            return None
        raw = self._path.read_bytes()
        if not raw:
            return None
        if raw[:1] != b"{":
            # Legacy raw-bytes file from before the framed format. Chimera
            # files (raw prefix + headerless framed tail) yield their tail.
            salvaged = self._salvage_framed_tail(raw)
            if salvaged is not None:
                events, (cols, rows) = salvaged
                return {"v": 1, "cols": cols, "rows": rows, "base": 0, "events": events}
            return {
                "v": 0,
                "cols": None,
                "rows": None,
                "base": 0,
                "events": [["o", base64.b64encode(raw).decode("ascii")]],
            }
        lines = raw.split(b"\n")
        header = self._parse_header(lines[0])
        # How many frames to walk past without parsing. A frame line is counted by its
        # opening bytes — the same lines ``json.loads`` would accept, except a torn one,
        # which only the FINAL line can be; a checkpoint that far along is not usable
        # anyway and the caller re-reads whole.
        to_skip = max(0, since_frame - header["base"]) if since_frame is not None else 0
        events: list = []
        skipped = 0
        for line in lines[1:]:
            if not line:
                continue
            if skipped < to_skip:
                if line[:4] in (b'["o"', b'["r"'):
                    skipped += 1
                continue
            try:
                frame = json.loads(line)
            except ValueError:
                continue  # torn tail line
            if isinstance(frame, list) and len(frame) in (2, 3) and frame[0] in ("o", "r"):
                events.append(frame)
        return {
            "v": header["v"],
            "cols": header["cols"],
            "rows": header["rows"],
            "base": header["base"] + skipped,
            "events": events,
        }

    def max_seq(self) -> int:
        """Highest output-frame seq persisted in the file (0 if none).

        Used at PTY (re)spawn to resume the session's seq counter past the
        previous server process's epoch: seqs must stay MONOTONIC within one
        stream file or the frontend's replay-vs-live dedup (``chunk.seq <=
        replay.lastSeq``) wrongly drops post-restart output — the terminal
        looks dead after a server restart.
        """
        frames = self.read_frames()
        if frames is None:
            return 0
        return max(
            (e[2] for e in frames["events"] if e[0] == "o" and len(e) > 2 and isinstance(e[2], int)),
            default=0,
        )

    def read_all(self) -> bytes:
        """Concatenated raw output bytes (resize frames excluded), or ``b""``.

        Kept for forensics/tests; replay consumers should use ``read_frames``.
        """
        frames = self.read_frames()
        if frames is None:
            return b""
        return b"".join(
            base64.b64decode(ev[1]) for ev in frames["events"] if ev[0] == "o"
        )

    def read_output_after_seq(self, seq: int) -> bytes:
        """Concatenate output frames strictly newer than one PTY generation.

        Recovery deliberately appends to the same stream file and continues
        its monotonic sequence. Consumers deciding whether the *current* OS
        process is ready must ignore older generations even though terminal
        replay retains them for the user.
        """
        frames = self.read_frames()
        if frames is None:
            return b""
        return b"".join(
            base64.b64decode(event[1])
            for event in frames["events"]
            if (
                event[0] == "o"
                and len(event) > 2
                and isinstance(event[2], int)
                and event[2] > seq
            )
        )

    def read_output_snapshot_after_seq(self, seq: int) -> tuple[bytes, int]:
        """Atomically snapshot output newer than ``seq`` and its upper seq.

        A live subscriber registers before calling this method. The PTY writer
        uses the same lock, so an output frame is either absent from this
        snapshot and arrives through the subscriber, or included here and
        safely discarded from the sequenced subscriber as overlap.
        """
        with self._lock:
            frames = self.read_frames()
        if frames is None:
            return b"", seq
        current = [
            event
            for event in frames["events"]
            if (
                event[0] == "o"
                and len(event) > 2
                and isinstance(event[2], int)
                and event[2] > seq
            )
        ]
        return (
            b"".join(base64.b64decode(event[1]) for event in current),
            max((event[2] for event in current), default=seq),
        )

    @staticmethod
    def _parse_header(line: bytes) -> dict:
        try:
            h = json.loads(line)
            return {"v": int(h.get("v", 1)), "cols": h.get("cols"), "rows": h.get("rows"), "base": int(h.get("base", 0))}
        except ValueError:
            return {"v": 1, "cols": None, "rows": None, "base": 0}

    # ── replay checkpoint ────────────────────────────────────────────────────
    #
    # A cold terminal open replays the whole recording in a headless xterm to get
    # the screen — seconds, for a long session. A client that has done that posts
    # the result back as a CHECKPOINT: "the serialized terminal after frame N, at
    # cols x rows". The next cold open is then the checkpoint plus only the frames
    # after it (docs/navigation/dock-loading.md, step 7). Frame numbers are
    # absolute (header ``base``), so a checkpoint survives front truncation; one
    # older than the retained window, or newer than the file, is simply not used.

    @property
    def _checkpoint_path(self) -> Path:
        return self._path.with_name(self._path.name + ".ckpt")

    def write_checkpoint(self, frame: int, cols: int, rows: int, serialized: str, last_seq: int) -> None:
        """Store the replay state after absolute frame ``frame``. Last write wins."""
        if frame < 0 or cols <= 0 or rows <= 0:
            raise ValueError("checkpoint frame/cols/rows must be positive")
        payload = {"frame": frame, "cols": cols, "rows": rows, "last_seq": last_seq, "serialized": serialized}
        # Unique temp + fsync + replace: two windows posting at once never tear it.
        atomic_write(self._checkpoint_path, json.dumps(payload).encode())

    def read_checkpoint(self) -> dict | None:
        ck = read_json(self._checkpoint_path)
        return ck if isinstance(ck.get("serialized"), str) else None

    def read_frames_since_checkpoint(self) -> dict | None:
        """``read_frames``, reduced to the frames after a usable checkpoint.

        Returns the full stream (no ``checkpoint`` key) when there is none, or it
        lies outside the retained window. Otherwise ``events`` holds only the tail,
        ``base`` is the checkpoint's frame, and ``checkpoint`` carries its state.
        """
        # The checkpoint first: it is a small file, and it says where to start reading,
        # so the frames it stands in for are never parsed.
        ck = self.read_checkpoint()
        if ck is None:
            return self.read_frames()
        wanted = int(ck.get("frame", -1))
        if wanted < 0:
            return self.read_frames()
        frames = self._read_frames(since_frame=wanted)
        if frames is None or frames["v"] < 1:
            return frames
        if frames["base"] != wanted:
            # Truncated past it, or from another recording: the file no longer holds the
            # frame the checkpoint stands on, so the terminal is rebuilt from the whole
            # recording. Reading it twice costs one read on a path that then replays
            # everything anyway.
            return self.read_frames()
        return {
            **frames,
            "checkpoint": {
                "cols": ck["cols"],
                "rows": ck["rows"],
                "last_seq": ck.get("last_seq", 0),
                "serialized": ck["serialized"],
            },
        }

    # ── lifecycle ────────────────────────────────────────────────────────────

    def delete(self) -> None:
        """Remove the stream file (and its replay checkpoint) if it exists."""
        self._path.unlink(missing_ok=True)
        self._checkpoint_path.unlink(missing_ok=True)
        self._size = None

    @property
    def exists(self) -> bool:
        """Whether the stream file exists on disk."""
        return self._path.exists()

    @property
    def size(self) -> int:
        """Current file size in bytes, or 0 if the file doesn't exist."""
        if self._path.exists():
            return self._path.stat().st_size
        return 0
