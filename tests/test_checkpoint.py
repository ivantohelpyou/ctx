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
