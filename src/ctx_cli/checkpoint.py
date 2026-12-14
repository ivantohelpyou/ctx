"""`ctx checkpoint` — append session state to `.ctx/checkpoints/current.md`.

Plain file, on purpose (plan: "Checkpoints stay a plain file... a file costs
nothing and `gt mail` costs a Dolt commit per message"). 200-300 tokens is the
target size for one entry; nothing here enforces that, it is on the caller.

An entry may name the bead it is about: `## <utc> [<bead-id>]` on its header
line (hq-ujqy). The session-start hook reads that to leave out entries written
before their bead closed. The bead is given explicitly (`--bead`); nothing guesses it
from the note, because a note names several beads and the first is often a
closed one. Entries without a bead stay valid and are always shown.
"""

from __future__ import annotations

import fcntl
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .corpus import RigConfig

# A bead id: lowercase dash-separated parts with any dotted child parts
# (hq-ujqy, hq-cv-bxoi4, hq-wisp-5lp, qrcards-uj2q.2.9). What the header must
# never hold is whitespace or a bracket; this is looser than bd on purpose.
BEAD_ID_RE = re.compile(r"^[a-z][a-z0-9_]*(?:-[a-z0-9_]+)+(?:\.[a-z0-9]+)*$")

# A note line that would read as an entry header gets one leading space, so a
# note quoting an earlier checkpoint stays one entry.
HEADER_LIKE_RE = re.compile(r"^(## \d{4}-\d{2}-\d{2}T)", re.MULTILINE)

# An entry header as append_checkpoint writes it (bead optional).
ENTRY_HEADER_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)(?: \[[^\]\s]+\])?\s*$")


LOCK_WAIT_SECONDS = 10.0

# Rotation always leaves this many entries in current.md, however old, so a
# session start after a long idle stretch still shows the last wrap-up.
ROTATE_KEEP_ENTRIES = 12


@contextmanager
def _locked(checkpoints_dir: Path, wait: float = LOCK_WAIT_SECONDS):
    """One writer at a time: appends from parallel sessions and a rotation
    must not interleave, or a note appended mid-rotation is lost. Gives up
    after WAIT seconds with a clear error rather than hanging a wrap-up."""
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    with (checkpoints_dir / ".lock").open("a") as lock:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ValueError(
                        f"checkpoints locked for over {wait:.0f}s "
                        f"({checkpoints_dir / '.lock'}); is a rotation stuck?"
                    ) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def append_checkpoint(config: RigConfig, note: str, bead: str | None = None) -> Path:
    if bead is not None and not BEAD_ID_RE.match(bead):
        raise ValueError(f"not a bead id: {bead!r} (expected e.g. hq-ujqy)")
    path = config.checkpoints_dir / "current.md"
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    header = f"## {ts} [{bead}]" if bead else f"## {ts}"
    body = HEADER_LIKE_RE.sub(r" \1", note.strip())
    entry = f"{header}\n{body}\n\n"
    with _locked(config.checkpoints_dir), path.open("a", encoding="utf-8") as f:
        f.write(entry)
    return path


def rotate_checkpoints(
    config: RigConfig,
    days: int,
    now: datetime | None = None,
    keep: int = ROTATE_KEEP_ENTRIES,
) -> int:
    """Move entries older than DAYS from current.md to the end of archive.md.

    Only the leading run of old entries moves (the file is append-only, so it
    is in time order; stopping at the first recent header never reorders),
    and the last KEEP entries always stay. Text before the
    first header stays in current.md. Nothing is deleted: archive.md is
    written and flushed before current.md is replaced. Anything appended
    without the lock (a shell `>>`; pure appends only, not an editor
    rewriting the file) while this ran is carried over
    into the new current.md just before the swap. Bytes are kept exactly,
    invalid UTF-8 included (surrogateescape). Returns the number of entries moved.
    """
    if days < 1:
        raise ValueError("days must be at least 1")
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = config.checkpoints_dir / "current.md"
    archive = config.checkpoints_dir / "archive.md"
    with _locked(config.checkpoints_dir):
        if not path.exists():
            return 0
        with path.open("r", encoding="utf-8", errors="surrogateescape", newline="") as f:
            text = f.read()
        read_size = len(text.encode("utf-8", errors="surrogateescape"))
        # Split on \n only, the same line rule append_checkpoint escapes by.
        lines = [ln for ln in re.split(r"(?<=\n)", text) if ln]
        preamble_end = next(
            (i for i, ln in enumerate(lines) if ENTRY_HEADER_RE.match(ln.rstrip("\n"))),
            len(lines),
        )
        moved = 0
        split = preamble_end
        for i in range(preamble_end, len(lines)):
            m = ENTRY_HEADER_RE.match(lines[i].rstrip("\n"))
            if not m:
                continue
            if m.group(1) >= cutoff:
                split = i
                break
            moved += 1
        else:
            split = len(lines)
        headers = [
            i for i in range(preamble_end, len(lines))
            if ENTRY_HEADER_RE.match(lines[i].rstrip("\n"))
        ]
        if keep <= 0:
            floor = len(lines)
        elif len(headers) >= keep:
            floor = headers[-keep]
        else:
            floor = preamble_end
        if split > floor:
            split = floor
            moved = sum(1 for i in headers if i < split)
        if moved == 0:
            return 0
        old = "".join(lines[preamble_end:split])
        kept_text = "".join(lines[:preamble_end]) + "".join(lines[split:])
        with archive.open("a", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(old)
            f.flush()
            os.fsync(f.fileno())
        tmp = path.with_name(".current.md.tmp")
        with tmp.open("wb") as f:
            f.write(kept_text.encode("utf-8", errors="surrogateescape"))
            # Carry over anything an unlocked writer appended since the read,
            # then once more for what landed during the fsync; the window left
            # is the last read to the replace (microseconds).
            pos = read_size
            for _ in range(2):
                with path.open("rb") as cur:
                    cur.seek(pos)
                    extra = cur.read()
                f.write(extra)
                pos += len(extra)
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp, path)
        return moved
