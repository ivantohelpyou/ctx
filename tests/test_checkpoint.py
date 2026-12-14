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
    assert rotate_checkpoints(config, 30, now=now) == 2
    current = (config.checkpoints_dir / "current.md").read_text()
    archive = (config.checkpoints_dir / "archive.md").read_text()
    assert current == "preamble line\n\n## 2026-12-10T00:00:00Z [hq-b]\nrecent\n\n"
    assert archive.index("old one") < archive.index("old two")
    assert "quoted" in archive and "recent" not in archive
    # Second run: nothing left to move, archive untouched.
    assert rotate_checkpoints(config, 30, now=now) == 0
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
    assert rotate_checkpoints(config, 30, now=now) == 1
    archive = (config.checkpoints_dir / "archive.md").read_text()
    assert archive == "earlier archive\n## 2026-10-01T00:00:00Z\nold\n\n"
    assert "late old" in (config.checkpoints_dir / "current.md").read_text()


def test_rotate_all_old_and_missing_file(config):
    from datetime import datetime, timezone

    from ctx_cli.checkpoint import rotate_checkpoints

    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert rotate_checkpoints(config, 30, now=now) == 0
    _write(config, "## 2026-01-01T00:00:00Z\na\n\n## 2026-02-01T00:00:00Z\nb\n\n")
    assert rotate_checkpoints(config, 30, now=now) == 2
    assert (config.checkpoints_dir / "current.md").read_text() == ""
    import pytest

    with pytest.raises(ValueError):
        rotate_checkpoints(config, 0, now=now)


def test_append_after_rotate_lands_in_current(config):
    from ctx_cli.checkpoint import rotate_checkpoints

    _write(config, "## 2020-01-01T00:00:00Z\nancient\n\n")
    rotate_checkpoints(config, 30)
    path = append_checkpoint(config, "fresh", bead="hq-x")
    assert "fresh" in path.read_text() and "ancient" not in path.read_text()
