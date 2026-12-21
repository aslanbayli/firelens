"""Cache paths shared by retrieval and the lightweight prompt hook."""

import hashlib
import os
import re
import sys
from pathlib import Path

from app.indexing.version import INDEX_FORMAT_VERSION as FORMAT


def default_data_directory() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/FireLens/indexes"
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return base / "firelens" / "indexes"


def default_database_path(
    repository_root: str | Path, data_directory: str | Path | None = None
) -> Path:
    root = Path(repository_root).expanduser().resolve()
    readable = (
        re.sub(r"[^A-Za-z0-9_.-]+", "-", root.name).strip("-")[:64] or "repository"
    )
    key = hashlib.sha256(str(root).encode()).hexdigest()[:12]
    return (
        Path(data_directory or "data/indexes")
        / f"v{FORMAT}"
        / f"{readable}-{key}"
        / "firelens.db"
    )
