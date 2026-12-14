"""`ctx checkpoint` — append session state to `.ctx/checkpoints/current.md`.

Plain file, on purpose (plan: "Checkpoints stay a plain file... a file costs
nothing and `gt mail` costs a Dolt commit per message"). 200-300 tokens is the
target size for one entry; nothing here enforces that, it is on the caller.

An entry may name the bead it is about: `## <utc> [<bead-id>]` on its header
line (hq-ujqy). The session-start hook reads that to leave out entries whose
bead is closed. The bead is given explicitly (`--bead`); nothing guesses it
from the note, because a note names several beads and the first is often a
closed one. Entries without a bead stay valid and are always shown.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from .corpus import RigConfig

# A bead id as bd writes it: a rig prefix, a dash, then the hash with any
# dotted child parts (hq-ujqy, qrcards-uj2q.2.9). Lowercase only.
BEAD_ID_RE = re.compile(r"^[a-z][a-z0-9]*-[a-z0-9]+(?:\.[a-z0-9]+)*$")


def append_checkpoint(config: RigConfig, note: str, bead: str | None = None) -> Path:
    if bead is not None and not BEAD_ID_RE.match(bead):
        raise ValueError(f"not a bead id: {bead!r} (expected e.g. hq-ujqy)")
    config.checkpoints_dir.mkdir(parents=True, exist_ok=True)
    path = config.checkpoints_dir / "current.md"
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    header = f"## {ts} [{bead}]" if bead else f"## {ts}"
    entry = f"{header}\n{note.strip()}\n\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(entry)
    return path
