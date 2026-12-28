"""The one atomic file writer that the project, documents and exports share."""

import pytest

from agent.paths import write_bytes_atomic


def _mode(path):
    return path.stat().st_mode & 0o777


def test_a_file_keeps_its_permissions_and_a_new_one_is_readable(tmp_path):
    path = tmp_path / "notes.md"
    write_bytes_atomic(path, b"one")
    assert (path.read_bytes(), _mode(path)) == (b"one", 0o644)
    path.chmod(0o640)
    write_bytes_atomic(path, b"two")
    assert (path.read_bytes(), _mode(path)) == (b"two", 0o640)
    write_bytes_atomic(path, b"three", mode=0o600)
    assert _mode(path) == 0o600 and list(tmp_path.iterdir()) == [path]


def test_the_longest_name_a_file_can_have_is_written(tmp_path):
    path = tmp_path / f"{'研' * 84}.md"
    assert len(path.name.encode()) == 255
    write_bytes_atomic(path, b"one")
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("step", ["check", "fsync", "replace", "exclusive"])
def test_a_write_that_fails_leaves_the_old_file_and_nothing_else(tmp_path, monkeypatch, step):
    path = tmp_path / "notes.md"
    path.write_bytes(b"old")

    def fail(*_args):
        raise OSError("disk full")

    if step in ("fsync", "replace"):
        monkeypatch.setattr(f"agent.paths.os.{step}", fail)
    with pytest.raises(OSError):
        write_bytes_atomic(path, b"new", exclusive=step == "exclusive", before_replace=fail if step == "check" else None)
    assert path.read_bytes() == b"old" and list(tmp_path.iterdir()) == [path]
