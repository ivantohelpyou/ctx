from ctx_cli.checkpoint import append_checkpoint


def test_checkpoint_appends_and_creates_dir(config):
    path = append_checkpoint(config, "did the thing; next: the other thing")
    assert path.exists()
    text = path.read_text()
    assert "did the thing; next: the other thing" in text
    assert text.startswith("## ")


def test_checkpoint_appends_multiple_entries(config):
    append_checkpoint(config, "first note")
    path = append_checkpoint(config, "second note")
    text = path.read_text()
    assert "first note" in text
    assert "second note" in text
    assert text.index("first note") < text.index("second note")


def test_checkpoint_without_bead_keeps_plain_header(config):
    path = append_checkpoint(config, "no bead here")
    header = path.read_text().splitlines()[0]
    assert "[" not in header
    assert header.startswith("## ") and header.endswith("Z")


def test_checkpoint_bead_goes_on_header_line(config):
    path = append_checkpoint(config, "worked it", bead="qrcards-uj2q.2.9")
    lines = path.read_text().splitlines()
    assert lines[0].endswith("Z [qrcards-uj2q.2.9]")
    assert lines[1] == "worked it"


def test_checkpoint_rejects_a_non_bead(config):
    import pytest

    for bad in ["hq ujqy", "HQ-UJQY", "hq-ujqy]", "ujqy", ""]:
        with pytest.raises(ValueError):
            append_checkpoint(config, "x", bead=bad)
    assert not (config.checkpoints_dir / "current.md").exists()


def test_checkpoint_accepts_hyphenated_and_dotted_ids(config):
    for good in ["hq-cv-bxoi4", "hq-wisp-5lp", "qrcards-uj2q.2.15", "sea-1nre"]:
        path = append_checkpoint(config, "x", bead=good)
    assert path.read_text().count("Z [") == 4


def test_note_quoting_a_header_stays_one_entry(config):
    note = "copied from before:\n## 2026-12-01T00:00:00Z [hq-old]\nold text"
    path = append_checkpoint(config, note, bead="hq-new")
    text = path.read_text()
    headers = [ln for ln in text.splitlines() if ln.startswith("## ")]
    assert len(headers) == 1 and headers[0].endswith("[hq-new]")
    assert " ## 2026-12-01T00:00:00Z [hq-old]" in text


def _write(config, text):
    config.checkpoints_dir.mkdir(parents=True, exist_ok=True)
    (config.checkpoints_dir / "current.md").write_text(text)


def test_rotate_moves_only_the_leading_old_entries(config):
    from datetime import datetime, timezone

    from ctx_cli.checkpoint import rotate_checkpoints

    _write(
        config,
        "preamble line\n\n"
        "## 2026-10-01T00:00:00Z [hq-a]\nold one\n\n"
        "## 2026-11-01T00:00:00Z\nold two\n ## 2026-12-10T00:00:00Z quoted\n\n"
        "## 2026-12-10T00:00:00Z [hq-b]\nrecent\n\n",
    )
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert rotate_checkpoints(config, 30, now=now, keep=0) == 2
    current = (config.checkpoints_dir / "current.md").read_text()
    archive = (config.checkpoints_dir / "archive.md").read_text()
    assert current == "preamble line\n\n## 2026-12-10T00:00:00Z [hq-b]\nrecent\n\n"
    assert archive.index("old one") < archive.index("old two")
    assert "quoted" in archive and "recent" not in archive
    # Second run: nothing left to move, archive untouched.
    assert rotate_checkpoints(config, 30, now=now, keep=0) == 0
    assert (config.checkpoints_dir / "archive.md").read_text() == archive


def test_rotate_appends_to_an_existing_archive_and_never_reorders(config):
    from datetime import datetime, timezone

    from ctx_cli.checkpoint import rotate_checkpoints

    (config.checkpoints_dir).mkdir(parents=True, exist_ok=True)
    (config.checkpoints_dir / "archive.md").write_text("earlier archive\n")
    # An old-stamped entry AFTER a recent one stays put (time order is the file's).
    _write(
        config,
        "## 2026-10-01T00:00:00Z\nold\n\n"
        "## 2026-12-12T00:00:00Z\nnew\n\n"
        "## 2026-10-02T00:00:00Z\nlate old\n\n",
    )
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert rotate_checkpoints(config, 30, now=now, keep=0) == 1
    archive = (config.checkpoints_dir / "archive.md").read_text()
    assert archive == "earlier archive\n## 2026-10-01T00:00:00Z\nold\n\n"
    assert "late old" in (config.checkpoints_dir / "current.md").read_text()


def test_rotate_all_old_and_missing_file(config):
    from datetime import datetime, timezone

    from ctx_cli.checkpoint import rotate_checkpoints

    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert rotate_checkpoints(config, 30, now=now, keep=0) == 0
    _write(config, "## 2026-01-01T00:00:00Z\na\n\n## 2026-02-01T00:00:00Z\nb\n\n")
    assert rotate_checkpoints(config, 30, now=now, keep=0) == 2
    assert (config.checkpoints_dir / "current.md").read_text() == ""
    import pytest

    with pytest.raises(ValueError):
        rotate_checkpoints(config, 0, now=now, keep=0)


def test_append_after_rotate_lands_in_current(config):
    from ctx_cli.checkpoint import rotate_checkpoints

    _write(config, "## 2020-01-01T00:00:00Z\nancient\n\n")
    rotate_checkpoints(config, 30, keep=0)
    path = append_checkpoint(config, "fresh", bead="hq-x")
    assert "fresh" in path.read_text() and "ancient" not in path.read_text()


def test_rotate_keeps_the_last_entries_however_old(config):
    from datetime import datetime, timezone

    from ctx_cli.checkpoint import ROTATE_KEEP_ENTRIES, rotate_checkpoints

    n = ROTATE_KEEP_ENTRIES + 5
    _write(config, "".join(f"## 2026-01-{i + 1:02d}T00:00:00Z\nnote {i}\n\n" for i in range(n)))
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert rotate_checkpoints(config, 30, now=now) == 5
    current = (config.checkpoints_dir / "current.md").read_text()
    assert current.count("## 2026-") == ROTATE_KEEP_ENTRIES
    assert f"note {n - 1}" in current and "note 4\n" not in current


def test_rotate_carries_over_an_unlocked_append(config, monkeypatch):
    from datetime import datetime, timezone

    import ctx_cli.checkpoint as cp

    old = "".join(f"## 2026-01-{i + 1:02d}T00:00:00Z\nold {i}\n\n" for i in range(20))
    _write(config, old)
    path = config.checkpoints_dir / "current.md"
    real_fsync = cp.os.fsync
    calls = {"n": 0}

    def fsync_then_append(fd):
        real_fsync(fd)
        calls["n"] += 1
        if calls["n"] == 1:  # during rotation, after the read: a shell `>>`
            with path.open("a") as f:
                f.write("## 2026-12-14T00:00:00Z\nappended by hand\n\n")

    monkeypatch.setattr(cp.os, "fsync", fsync_then_append)
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    cp.rotate_checkpoints(config, 30, now=now)
    current = path.read_text()
    assert current.count("appended by hand") == 1
    assert current.endswith("appended by hand\n\n")


def test_rotate_keeps_invalid_utf8_bytes_exactly(config):
    from datetime import datetime, timezone

    from ctx_cli.checkpoint import rotate_checkpoints

    config.checkpoints_dir.mkdir(parents=True, exist_ok=True)
    path = config.checkpoints_dir / "current.md"
    entries = b"".join(b"## 2026-01-%02dT00:00:00Z\nbad \xff byte\n\n" % (i + 1) for i in range(15))
    path.write_bytes(entries)
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert rotate_checkpoints(config, 30, now=now) == 3
    both = (config.checkpoints_dir / "archive.md").read_bytes() + path.read_bytes()
    assert both == entries


def test_lock_wait_gives_a_clear_error(config):
    import fcntl

    import pytest

    from ctx_cli.checkpoint import _locked

    config.checkpoints_dir.mkdir(parents=True, exist_ok=True)
    with (config.checkpoints_dir / ".lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(ValueError, match="locked"):
            with _locked(config.checkpoints_dir, wait=0.2):
                pass


def test_rotate_splits_entries_on_newline_only(config):
    from datetime import datetime, timezone

    from ctx_cli.checkpoint import rotate_checkpoints

    # A form feed then a header-shaped run inside a body is not an entry boundary.
    _write(config, "## 2026-01-01T00:00:00Z\nbody\x0c## 2026-01-02T00:00:00Z x\n\n"
           "## 2026-12-13T00:00:00Z\nrecent\n\n")
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert rotate_checkpoints(config, 30, now=now, keep=0) == 1
