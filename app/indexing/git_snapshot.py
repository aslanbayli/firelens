"""Immutable, authorized HEAD and review snapshots for one local worktree."""

from dataclasses import dataclass
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.indexing.git import GitRepository, GitUnavailable, object_id
from app.indexing.languages import language_for
from app.indexing.snapshot import Limits, Snapshot, scan
from app.indexing.walker import (
    MAX_GITIGNORE_RULES,
    GitIgnoreRule,
    is_gitignored,
    load_gitignore_rules,
    parse_gitignore,
    rule_count,
    safe_source_path,
)


@dataclass(frozen=True)
class Review:
    head: str
    before: Snapshot
    after: Snapshot
    skipped_paths: frozenset[str]
    view: str

    @property
    def skipped(self) -> int:
        return len(self.skipped_paths)

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.head, self.before.digest, self.after.digest


def _entries(raw: bytes, staged: bool, limits: Limits) -> dict[str, bytes]:
    files = {}
    if raw.count(b"\0") > limits.entries:
        raise GitUnavailable("Git tree exceeds the entry limit")
    for record in raw.split(b"\0"):
        if not record:
            continue
        header, separator, path = record.partition(b"\t")
        fields = header.split()
        if not separator or len(fields) != 3:
            raise GitUnavailable("Malformed Git entry")
        if staged:
            mode, oid, stage = fields
            if stage != b"0":
                raise GitUnavailable("Unmerged index")
        else:
            mode, _, oid = fields
        if mode not in (b"100644", b"100755") or not object_id(oid):
            continue
        name = path.decode("utf-8", "surrogateescape")
        if safe_source_path(name):
            files[name] = oid
    return files


class IgnorePolicy:
    """Share the walker's rules, including nested directories, with blob snapshots."""

    def __init__(
        self, git: GitRepository, limits: Limits, tree: dict[str, bytes] | None
    ):
        self.git = git
        self.limits = limits
        self.cache: dict[Path, list[GitIgnoreRule]] = {}
        self.ignores = None
        if tree is not None:
            names = {
                name: oid
                for name, oid in tree.items()
                if Path(name).name == ".gitignore"
            }
            data = git.blobs(set(names.values()), limits.file_bytes, limits.total_bytes)
            if set(names.values()) != data.keys():
                raise GitUnavailable("Oversized ignore policy")
            self.ignores = {Path(name).parent: data[oid] for name, oid in names.items()}

    def rules(self, folder: Path) -> list[GitIgnoreRule]:
        if folder not in self.cache:
            if self.ignores is not None:
                local = parse_gitignore(
                    self.ignores.get(folder, b""),
                    folder,
                    cancellation_callback=self.git.cancel,
                )
            else:
                local = load_gitignore_rules(
                    self.git.root, self.limits.file_bytes, self.git.cancel, base=folder
                )
            inherited = self.rules(folder.parent) if folder.parts else []
            if (
                local
                and rule_count(local) + rule_count(inherited) > MAX_GITIGNORE_RULES
            ):
                raise GitUnavailable("Too many ignore rules")
            self.cache[folder] = inherited + local
        return self.cache[folder]

    def allows(self, name: str) -> bool:
        path = Path(name)
        for parent in reversed(path.parents):
            if self.ignores is None and (self.git.root / parent).is_symlink():
                return False
            if parent.parts and is_gitignored(
                parent, True, self.rules(parent.parent), self.git.cancel
            ):
                return False
        return not is_gitignored(path, False, self.rules(path.parent), self.git.cancel)


def _snapshot(git: GitRepository, tree: dict[str, bytes], limits: Limits) -> Snapshot:
    if len(tree) > limits.files:
        raise GitUnavailable("Git snapshot exceeds the file limit")
    contents = git.blobs(set(tree.values()), limits.file_bytes, limits.total_bytes)
    sources = {}
    total = 0
    for path, oid in tree.items():
        raise_if_cancelled(git.cancel)
        body = contents.get(oid)
        if body is None or b"\0" in body:
            continue
        total += len(body)
        if total > limits.total_bytes:
            raise GitUnavailable("Git snapshot exceeds the byte limit")
        sources[path] = body
    return Snapshot.from_sources(sources)


def capture(
    root: Path, view: str, limits: Limits, cancel: CancellationCallback | None = None
) -> Review:
    """S compares index blobs. W reads tracked paths. U adds nonignored untracked files."""
    if view not in {"S", "W", "U"}:
        raise ValueError("Unknown Git view")
    git = GitRepository(root, cancel)
    head = git.head()
    cap = min(64 * 1024 * 1024, limits.entries * 4200)
    original = _entries(
        git.run("ls-tree", "-r", "-z", "--full-tree", head, limit=cap) if head else b"",
        False,
        limits,
    )
    staged = _entries(git.run("ls-files", "--stage", "-z", limit=cap), True, limits)
    before_policy = IgnorePolicy(git, limits, original)
    after_policy = IgnorePolicy(git, limits, staged if view == "S" else None)
    if view == "U":
        extra = git.run("ls-files", "--others", "--exclude-standard", "-z", limit=cap)
        if extra.count(b"\0") + len(staged) > limits.entries:
            raise GitUnavailable("Git tree exceeds the entry limit")
        for raw in extra.split(b"\0"):
            name = raw.decode("utf-8", "surrogateescape")
            if safe_source_path(name):
                staged[name] = b""
    original_source = {}
    current_source = {}
    skipped = set()
    for name in sorted(original.keys() | staged.keys()):
        raise_if_cancelled(cancel)
        if Path(name).name == ".gitignore" or not after_policy.allows(name):
            continue
        if not language_for(name):
            if view != "S" or original.get(name) != staged.get(name):
                skipped.add(name)
            continue
        if name in original and before_policy.allows(name):
            original_source[name] = original[name]
        if name in staged:
            current_source[name] = staged[name]
    before = _snapshot(git, original_source, limits)
    if view == "S":
        after = _snapshot(git, current_source, limits)
    else:
        after = scan(root, limits, cancel, selected=set(current_source))
    # A binary/oversize replacement is not evidence of a deleted declaration.
    skipped.update(original_source.keys() - before.sources.keys())
    for name in current_source.keys() - after.sources.keys():
        if view == "S" or (root / name).exists() or (root / name).is_symlink():
            skipped.add(name)
    if skipped:
        if skipped.intersection(before.sources):
            before = Snapshot.from_sources(
                {p: v for p, v in before.sources.items() if p not in skipped}
            )
        if skipped.intersection(after.sources):
            after = Snapshot.from_sources(
                {p: v for p, v in after.sources.items() if p not in skipped}
            )
    return Review(head, before, after, frozenset(skipped), view)
