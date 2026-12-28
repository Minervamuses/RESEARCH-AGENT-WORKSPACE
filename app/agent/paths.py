"""Path helpers shared by the agent core, CLI, and tests."""

import os
import uuid
from collections.abc import Callable
from pathlib import Path


def find_app_root() -> Path:
    """Walk up from this file to the app project root."""
    here = Path(__file__).resolve()
    for candidate in here.parents:
        if (candidate / "pyproject.toml").exists():
            return candidate
    raise RuntimeError("could not locate app project root (no pyproject.toml found)")


def user_data_root(env: dict[str, str]) -> Path:
    """Return the Linux XDG user-data root."""
    raw = env.get("XDG_DATA_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".local" / "share"


def user_state_root(env: dict[str, str]) -> Path:
    """Return the Linux XDG user-state root."""
    raw = env.get("XDG_STATE_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".local" / "state"


def fsync_directory(path: Path) -> None:
    """Flush directory metadata when the filesystem supports it."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_bytes_atomic(
    path: Path,
    data: bytes,
    *,
    mode: int | None = None,
    exclusive: bool = False,
    before_replace: Callable[[], None] | None = None,
) -> None:
    """Write a whole file so that a crash leaves either the old one or the new one.

    The file keeps its permissions unless *mode* is given; a new one gets 0644.
    *exclusive* raises FileExistsError instead of replacing a file. *before_replace*
    runs once the data is on disk, just before the file takes its name; what it
    raises propagates and leaves the old file as it was.
    """
    if mode is None:
        try:
            mode = path.stat().st_mode & 0o7777
        except FileNotFoundError:
            mode = 0o644
    temporary = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        if before_replace is not None:
            before_replace()
        if exclusive:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)
