"""Which files of a project belong in its index."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from rag.types import check_cancelled

TEXT_EXTENSIONS = frozenset({
    # Documents
    ".md", ".markdown", ".txt", ".rst", ".tex", ".bib",
    # Data and configuration
    ".csv", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".sql",
    # Code
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".vue", ".svelte",
    ".sh", ".bash", ".zsh", ".java", ".c", ".cpp", ".h", ".go", ".rs", ".rb", ".r",
    ".pck", ".pkb", ".pks", ".plsql",
})
TEXT_NAMES = frozenset({"Makefile", "Dockerfile", "Procfile"})

# Hidden directories are skipped too.
SKIP_DIRS = frozenset({"__pycache__", "node_modules", "venv", "env", "volumes", "dist", "build"})

# A larger file is a data dump rather than something to read.
MAX_FILE_BYTES = 1024 * 1024


def collect_files(
    root: Path, *, exclude: Callable[[Path], bool] = lambda _path: False,
) -> tuple[dict[str, str], list[str]]:
    """Return the text of every file to index and the paths that were too large.

    Keys are POSIX paths relative to *root*. Links are not followed, so nothing
    outside *root* is read. Files that are empty or not UTF-8 hold nothing to
    index and are left out, and so is a folder that may not be read. *exclude*
    is asked about every file and directory.
    """
    texts: dict[str, str] = {}
    too_large: list[str] = []

    def visit(directory: Path) -> None:
        try:
            paths = sorted(directory.iterdir())
        except PermissionError:
            if directory == root:
                raise
            return
        for path in paths:
            check_cancelled()
            if path.is_symlink() or exclude(path):
                continue
            if path.is_dir():
                if path.name not in SKIP_DIRS and not path.name.startswith("."):
                    visit(path)
                continue
            if not path.is_file() or (path.suffix.lower() not in TEXT_EXTENSIONS and path.name not in TEXT_NAMES):
                continue
            name = path.relative_to(root).as_posix()
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    too_large.append(name)
                    continue
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, PermissionError, FileNotFoundError):
                continue
            if text.strip():
                texts[name] = text

    visit(root)
    return texts, too_large
