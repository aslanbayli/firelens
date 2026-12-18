"""Fetch only pinned public files with --fetch. Never import or execute them."""

import argparse
import hashlib
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from app.indexing.file_io import read_beneath
from app.indexing.walker import safe_source_path

MANIFEST = Path(__file__).with_name("fixtures") / "public.json"
LIMIT = 64000


def examples(cache: Path, *, fetch: bool = False, only: str | None = None):
    cache = cache.resolve()
    if cache.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("Keep the public examples outside the FireLens checkout")
    for language, project in json.loads(MANIFEST.read_text()).items():
        if only is not None and language != only:
            continue
        repo, commit = project["repo"], project["commit"]
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch(
            "[0-9a-f]{40}", commit
        ):
            raise ValueError("Unpinned public repository")

        def read(item):
            relative, oid = item
            remote = project["prefix"] + relative
            local = Path(language) / relative
            if not safe_source_path(remote) or not safe_source_path(local.as_posix()):
                raise ValueError("Invalid public file")
            path = cache / local
            if fetch and not path.exists():
                url = (
                    f"https://raw.githubusercontent.com/{repo}/{commit}/{quote(remote)}"
                )
                data = subprocess.check_output(
                    [
                        "curl",
                        "-q",
                        "--fail",
                        "--silent",
                        "--show-error",
                        "--proto",
                        "=https",
                        "--retry",
                        "2",
                        "--max-time",
                        "30",
                        "--max-filesize",
                        str(LIMIT),
                        url,
                    ],
                    timeout=105,
                )
            else:
                _, data = read_beneath(cache, local, byte_limit=LIMIT + 1)
            # Match the Git object ID published in this commit's tree.
            fingerprint = hashlib.sha1(
                b"blob %d\0" % len(data) + data, usedforsecurity=False
            ).hexdigest()
            if len(data) > LIMIT or fingerprint != oid:
                raise ValueError(f"Invalid or modified public fixture {local}")
            if fetch and not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.parent.resolve() != path.parent:
                    raise ValueError("Public fixture path includes a symlink")
                with path.open("xb") as output:
                    output.write(data)
            return relative, data

        with ThreadPoolExecutor(max_workers=3) as pool:
            sources = dict(pool.map(read, project["blobs"].items()))
        yield language, sources


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--fetch", action="store_true")
    options = parser.parse_args()
    for language, sources in examples(options.cache, fetch=options.fetch):
        print(language, len(sources), "verified", flush=True)
