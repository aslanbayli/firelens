"""Stream only the published base snapshots. Never unpack a tarball or run its code."""

import hashlib
import json
import tarfile
import urllib.request
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path

from compression import zstd

from app.indexing.languages import TEXT_ONLY, language_for
from app.indexing.snapshot import Limits, Snapshot
from app.indexing.walker import safe_source_path

DATA_REVISION = "5901e1ee3aff048290db72edf9c63bc498b79ea3"
DATA_ROOT = "https://huggingface.co/datasets/eyuansu71/agent_retrieval_bench"
CHECKSUMS = {
    "code2test": "387cdfb25835b176ba27707d43dc31cae6b31514231923af237ad04deef19c0b",
    "trace2code": "19b252e8cfff42107fedc74005dbb6972f2970af33651ce0c1571546819e41c4",
    "edit2ripple": "a174196d69b531d176a65c76fea928b3f1c893710baa4efccc48e901ff404b2c",
    "comment2context": "be68161844d63c64e687e0c6da1d52434160fafcaf8932a5767fbe64b643b3f5",
    "abstention": "bb358d6b65b7ef6aa36b417240cab4f2d51a8d69e699e573cf324ab339a5c1d8",
}


def verify(path, family):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != CHECKSUMS[family]:
            raise ValueError(f"Release checksum mismatch for {family}")


def archive(directory: Path, family: str, *, fetch: bool = False) -> Path:
    name = f"agent_retrieval_bench_v2_{family}.tar.zst"
    path = directory / name
    if fetch and not path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        url = f"{DATA_ROOT}/resolve/{DATA_REVISION}/releases/v2_{family}/{name}"
        temp = path.with_suffix(".partial")
        with temp.open("xb") as out:
            try:
                with urllib.request.urlopen(url, timeout=120) as source:
                    while block := source.read(1024**2):
                        if out.tell() + len(block) > 1024**3:
                            raise ValueError("Unexpected release size")
                        out.write(block)
                out.flush()
                verify(temp, family)
                temp.rename(path)
            finally:
                temp.unlink(missing_ok=True)
    verify(path, family)
    return path


@contextmanager
def read_archive(path):
    with (
        zstd.open(path, "rb") as stream,
        tarfile.open(fileobj=stream, mode="r|") as tar,
    ):
        yield tar


def key(row):
    return row["repo"], row["base_commit"]


def prior_repositories(manifest: Path) -> list[str]:
    """Exclude entire projects even when a later snapshot has a different size."""
    run = json.loads(manifest.read_text())
    if run["protocol"]["data"] != DATA_REVISION or run["archives"] != CHECKSUMS:
        raise ValueError("Expected a manifest for the pinned releases")
    repositories = {row["repository"] for row in run["snapshots"]}
    if not repositories:
        raise ValueError("Cannot exclude projects from an empty manifest")
    return sorted(repositories)


def inventory(path, family, max_files, *, exclude=()):
    """Select on release size and project identity before reading predictions."""
    samples = defaultdict(list)
    sizes = {}
    with read_archive(path) as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name.removeprefix("./")
            if name == f"benchmark/v2_{family}/samples.jsonl":
                for line in tar.extractfile(member):
                    row = json.loads(line)
                    if row["task_type"] != family:
                        raise ValueError("Unexpected benchmark task")
                    query = json.dumps(row["query"], ensure_ascii=False)
                    fix = row["gold"].get("fix_commit")
                    if (fix and fix in query) or "diff --git " in query:
                        raise ValueError("Unexpected future patch in public question")
                    samples[key(row)].append(row)
            elif name == f"corpus/v2_{family}/corpus_manifest.jsonl":
                for line in tar.extractfile(member):
                    row = json.loads(line)
                    sizes[key(row)] = row["file_count"]
    if not samples or not samples.keys() <= sizes.keys():
        raise ValueError("Missing release samples or corpora")
    return {
        k: sorted(rows, key=lambda row: row["id"])
        for k, rows in sorted(samples.items())
        if sizes[k] <= max_files and k[0] not in exclude
    }


def sources(lines, identity, limits=Limits()):
    """Ignore symbol chunks, labels, configuration and non-code rows for every arm."""
    files = {}
    prefixes = set()
    total = 0
    counts = Counter()
    for line in lines:
        row = json.loads(line)
        if key(row) != identity:
            raise ValueError("Mixed base commits in frozen corpus")
        if row["kind"] != "file":
            continue
        path = row["path"]
        if not safe_source_path(path):
            continue
        language = language_for(path)
        if not language or language in TEXT_ONLY:
            continue
        # The release stores prefixes for large files. Remove its synthetic
        # marker without filling gaps from future patches or symbol chunks.
        text = row["text"]
        if text.endswith("\n...[truncated]"):
            prefixes.add(path)
        data = text.removesuffix("\n...[truncated]").encode()
        if not data or len(data) > limits.file_bytes or b"\0" in data:
            continue
        if path in files or row["start_line"] != 1:
            raise ValueError("Expected one file chunk starting at line one per path")
        files[path] = data
        counts[language] += 1
        total += len(data)
        if len(files) > limits.files or total > limits.total_bytes:
            raise ValueError("Frozen snapshot exceeds the source limits")
    if not files:
        raise ValueError("Empty eligible snapshot")
    primary = counts.most_common(1)[0][0]
    # v4 can index only Python among these code formats. All methods see
    # exactly the same .py files in that stratum, including the controls.
    if primary == "python":
        files = {p: b for p, b in files.items() if p.endswith(".py")}
    return primary, Snapshot.from_sources(files), len(prefixes.intersection(files))


def snapshots(path, family, selection):
    wanted = {
        f"corpus/v2_{family}/{repo.replace('/', '__')}/{commit}.chunks.jsonl": (
            repo,
            commit,
        )
        for repo, commit in selection
    }
    if not wanted:
        return
    with read_archive(path) as tar:
        for member in tar:
            name = member.name.removeprefix("./")
            if not member.isfile() or name not in wanted:
                continue
            identity = wanted.pop(name)
            language, snapshot, prefixes = sources(tar.extractfile(member), identity)
            yield identity, language, snapshot, prefixes, selection[identity]
            if not wanted:
                return
    raise ValueError("Missing frozen corpus")


def stage(snapshot: Snapshot, root: Path):
    root.mkdir(mode=0o700)
    for path, data in snapshot.sources.items():
        if not safe_source_path(path) or not (root / path).is_relative_to(root):
            raise ValueError("Unsafe path in corpus")
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(data)
