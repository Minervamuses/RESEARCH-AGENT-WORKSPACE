"""Writing requirements the author saved for one document, kept apart from its text.

One JSON file per document lives under ``<historyDirectory>/writing/``, next to
but outside ``conversations/``, so neither the document nor the conversation
list changes. A document is identified by the opened project and its checked
path inside the project root. A renamed file is another document: nothing here
guesses that two paths are the same work.

Only the author's save writes a record, together with a fingerprint of the
text, the enabled state and the revision. ``bash`` runs with the app's own
rights and can change these files, so a record is used only while that
fingerprint still matches; otherwise it is shown as changed outside the app.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from agent.conversations.models import MAX_WRITING_SPEC_BYTES
from agent.desktop.documents import DocumentError

RECORD_VERSION = 1
_MAX_RECORD_BYTES = 131_072
_RECORD_KEYS = {"version", "projectId", "path", "text", "enabled", "revision", "savedFingerprint"}
_NONE = {"status": "none", "text": None, "enabled": None, "version": None}
_LOCK = threading.Lock()


class WritingSpecError(DocumentError):
    """The writing requirements of a document cannot be read or changed safely."""


def _saved_fingerprint(record: dict[str, Any]) -> str:
    bound = [record[key] for key in ("version", "projectId", "path", "text", "enabled", "revision")]
    return hashlib.sha256(json.dumps(bound, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def checked_spec_text(value: object) -> str:
    """The requirements exactly as given, or an error when they cannot be saved."""
    if not isinstance(value, str) or not value.strip():
        raise WritingSpecError("Writing requirements cannot be empty. Clear them instead.")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError as exc:
        raise WritingSpecError("Writing requirements must be valid UTF-8 text.") from exc
    if size > MAX_WRITING_SPEC_BYTES:
        raise WritingSpecError(f"Writing requirements exceed {MAX_WRITING_SPEC_BYTES} UTF-8 bytes; nothing was saved.")
    return value


def _parse(raw: bytes) -> dict[str, Any] | None:
    """The record, or None when these bytes are not a complete one."""
    try:
        record = json.loads(raw.decode("utf-8"))
        if (
            not isinstance(record, dict) or set(record) != _RECORD_KEYS
            or type(record["version"]) is not int or record["version"] != RECORD_VERSION
            or type(record["revision"]) is not int or type(record["enabled"]) is not bool
            or not all(isinstance(record[key], str) for key in ("projectId", "path", "savedFingerprint"))
        ):
            return None
        checked_spec_text(record["text"])
    except (ValueError, RecursionError):  # DocumentError is a ValueError too.
        return None
    return record


class WritingSpecStore:
    """The saved requirements of one opened project's documents."""

    def __init__(self, project: dict[str, Any]) -> None:
        self._project_id = project["projectId"]
        self._root = Path(project["rootPath"])
        self._directory = Path(project["historyDirectory"]) / "writing"

    def _location(self, path: Path) -> tuple[str, Path]:
        """(path inside the project, record file) for a path checked by DocumentWorkspace."""
        relative = path.relative_to(self._root).as_posix()
        name = hashlib.sha256(f"{self._project_id}\0{relative}".encode("utf-8")).hexdigest()[:32]
        return relative, self._directory / f"{name}.json"

    def _load(self, path: Path) -> tuple[dict[str, Any], dict[str, Any] | None]:
        relative, file = self._location(path)
        try:
            with file.open("rb") as handle:
                raw = handle.read(_MAX_RECORD_BYTES + 1)
        except FileNotFoundError:
            return {"path": str(path), **_NONE}, None
        except OSError as exc:
            raise WritingSpecError(f"The saved writing requirements cannot be read: {exc}") from exc
        # Any change to the file changes this version, whoever wrote it.
        view = {"path": str(path), "version": hashlib.sha256(raw).hexdigest()}
        record = _parse(raw)
        if record is None:
            return {
                **view, "status": "damaged", "text": None, "enabled": None,
                "issue": "The saved writing requirements are damaged and are not used. The file was left as it is.",
            }, None
        view.update(text=record["text"], enabled=record["enabled"])
        if (
            record["projectId"] != self._project_id or record["path"] != relative
            or record["savedFingerprint"] != _saved_fingerprint(record)
        ):
            return {
                **view, "status": "changed",
                "issue": "These requirements were changed outside Writing and are not used until you save them.",
            }, record
        return {**view, "status": "saved"}, record

    def read(self, path: Path) -> dict[str, Any]:
        """What is saved for this path; the document itself may no longer exist."""
        return self._load(path)[0]

    def in_force(self, path: Path, version: str, text: str) -> bool:
        """Whether exactly these requirements are the author's saved and enabled ones."""
        view = self.read(path)
        return (view["status"], view["enabled"], view["version"], view["text"]) == ("saved", True, version, text)

    def _checked(self, path: Path, expected_version: str | None) -> tuple[dict[str, Any], dict[str, Any] | None]:
        view, record = self._load(path)
        if view["version"] != expected_version:
            raise WritingSpecError(
                "The saved writing requirements changed after they were opened; nothing was written. "
                "Reload them before trying again."
            )
        return view, record

    def save(self, path: Path, text: str, *, enabled: bool, expected_version: str | None) -> dict[str, Any]:
        """Save the author's text; the version must be the one the author was looking at."""
        text = checked_spec_text(text)
        with _LOCK:
            view, previous = self._checked(path, expected_version)
            if view["status"] == "damaged":
                raise WritingSpecError(
                    "The saved writing requirements are damaged. Nothing was overwritten; clear them first."
                )
            relative, file = self._location(path)
            record = {
                "version": RECORD_VERSION, "projectId": self._project_id, "path": relative,
                "text": text, "enabled": enabled,
                "revision": max(previous["revision"], 0) + 1 if previous is not None else 1,
            }
            record["savedFingerprint"] = _saved_fingerprint(record)
            self._write(file, json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
            return self._load(path)[0]

    def clear(self, path: Path, *, expected_version: str | None) -> dict[str, Any]:
        """Remove the record the author was looking at, including a damaged one."""
        with _LOCK:
            view, _record = self._checked(path, expected_version)
            if view["status"] != "none":
                _relative, file = self._location(path)
                try:
                    file.unlink()
                    self._sync()
                except OSError as exc:
                    raise WritingSpecError(f"The writing requirements could not be cleared: {exc}") from exc
            return {"path": str(path), **_NONE}

    def _write(self, file: Path, content: bytes) -> None:
        temporary: Path | None = None
        try:
            self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            descriptor, name = tempfile.mkstemp(prefix=f".{file.stem}.", suffix=".tmp", dir=self._directory)
            temporary = Path(name)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, file)
            temporary = None
            self._sync()
        except OSError as exc:
            raise WritingSpecError(f"The writing requirements could not be saved: {exc}") from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _sync(self) -> None:
        descriptor = os.open(self._directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
