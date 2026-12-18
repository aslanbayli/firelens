"""Source-only historical fixture shared by the recording and pilot."""

import io
import os
import subprocess
import tarfile
from pathlib import Path

BASE = "7a8b1dbceffb334048be85f92c2359bd67693079"


def write_reference(root):
    """Use only public Python files from the specified commit, without importing them."""
    archive = subprocess.check_output(
        ["git", "archive", BASE, "app", "tests"],
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
    )
    root.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        for info in tar:
            name = Path(info.name)
            if (
                not info.isfile()
                or name.suffix != ".py"
                or name.is_absolute()
                or ".." in name.parts
            ):
                continue
            target = root / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(tar.extractfile(info).read())
