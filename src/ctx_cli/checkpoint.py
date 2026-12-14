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


@contextmanager
def _locked(checkpoints_dir: Path):
    """One writer at a time: appends from parallel sessions and a rotation
    must not interleave, or a note appended mid-rotation is lost."""
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    with (checkpoints_dir / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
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


def rotate_checkpoints(config: RigConfig, days: int, now: datetime | None = None) -> int:
    """Move entries older than DAYS from current.md to the end of archive.md.

    Only the leading run of old entries moves (the file is append-only, so it
    is in time order; stopping at the first recent header never reorders).
    Text before the first header stays in current.md. Nothing is deleted:
    archive.md is written and flushed before current.md is replaced. Returns
    the number of entries moved.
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
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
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
        if moved == 0:
            return 0
        old = "".join(lines[preamble_end:split])
        keep = "".join(lines[:preamble_end]) + "".join(lines[split:])
        with archive.open("a", encoding="utf-8") as f:
            f.write(old)
            f.flush()
            os.fsync(f.fileno())
        tmp = path.with_name(".current.md.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            f.write(keep)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return moved
