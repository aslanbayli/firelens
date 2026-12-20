"""Discover safe, supported source files inside a local repository.

The walker is deliberately responsible only for file discovery and basic file
eligibility. It does not read source as text, parse Python, create chunks, or
build graph records. Keeping those stages separate makes each behavior easier
to test and lets the indexer report exactly which stage failed.
"""

import errno
import glob
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.indexing.file_io import read_beneath, read_regular_file
from app.indexing.languages import BY_SUFFIX, language_for

DEFAULT_IGNORED_NAMES = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "build",
    "dist",
    ".env",
    ".env.local",
    "graphify-out",
}
ROOT_IGNORED_NAMES = {"data"}

# Compatibility export. File eligibility itself is delegated to the registry.
SUPPORTED_SUFFIXES = set(BY_SUFFIX)
MAX_GITIGNORE_RULES = 512


def safe_source_path(name: str) -> bool:
    """Reject paths that cannot safely be staged or rendered on all platforms."""
    parts = name.split("/")
    return (
        len(name) <= 4096
        and name.isprintable()
        and "\\" not in name
        and not (len(name) > 1 and name[1] == ":")
        and parts[0] not in ROOT_IGNORED_NAMES
        and all(
            part and part not in (".", "..") and part not in DEFAULT_IGNORED_NAMES
            for part in parts
        )
    )


def is_binary(path: Path, sample_size: int = 8192) -> bool:
    """Return True when the beginning of a file contains a null byte.

    This is a lightweight heuristic rather than complete file-type detection.
    Source files should not contain null bytes, while many binary formats do.
    Reading only a sample prevents scanning an entire large file twice.
    """

    _, sample = read_regular_file(path, byte_limit=sample_size)

    return b"\x00" in sample


@dataclass(frozen=True)
class GitIgnoreRule:
    """Patterns with the same effect and input within a run of like rules."""

    pattern: re.Pattern[str]
    negated: bool
    directory_only: bool
    match_path: bool
    prefix: str
    count: int


def rule_count(rules: list[GitIgnoreRule]) -> int:
    return sum(rule.count for rule in rules)


def load_gitignore_rules(
    root: Path,
    max_size: int = 1_000_000,
    cancellation_callback: CancellationCallback | None = None,
    max_rules: int = MAX_GITIGNORE_RULES,
    base: Path = Path(),
) -> list[GitIgnoreRule]:
    """Parse a repository or nested .gitignore into simple matching rules."""

    if max_rules < 1:
        raise ValueError("max_rules must be greater than 0")
    raise_if_cancelled(cancellation_callback)
    try:
        _, gitignore_bytes = read_beneath(
            root, base / ".gitignore", byte_limit=max_size + 1
        )
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as error:
        if error.errno == errno.ELOOP:
            return []
        raise
    if len(gitignore_bytes) > max_size:
        raise ValueError(f".gitignore exceeds the {max_size} byte limit")
    raise_if_cancelled(cancellation_callback)

    return parse_gitignore(gitignore_bytes, base, max_rules, cancellation_callback)


def parse_gitignore(
    gitignore_bytes: bytes,
    base: Path = Path(),
    max_rules: int = MAX_GITIGNORE_RULES,
    cancellation_callback: CancellationCallback | None = None,
) -> list[GitIgnoreRule]:
    # An exception is an ordering barrier. Between barriers the result is the
    # same for any matching pattern, so match whole groups in one regex pass.
    runs: list[tuple[bool, dict[tuple[bool, bool], list[str]]]] = []
    count = 0

    for line in gitignore_bytes.decode("utf-8-sig").split("\n"):
        raise_if_cancelled(cancellation_callback)
        line = line.removesuffix("\r")
        stripped_line = line.rstrip(" ")
        if len(stripped_line) < len(line) and stripped_line.endswith("\\"):
            stripped_line += " "
        if not stripped_line or stripped_line.startswith("#"):
            continue

        negated = stripped_line.startswith("!")
        if negated:
            stripped_line = stripped_line[1:]

        if not stripped_line:
            continue

        anchored = stripped_line.startswith("/")
        if anchored:
            stripped_line = stripped_line[1:]

        directory_only = stripped_line.endswith("/")
        if directory_only:
            stripped_line = stripped_line.rstrip("/")

        if not stripped_line:
            continue

        if count >= max_rules:
            raise ValueError(f".gitignore exceeds the {max_rules} rule limit")
        count += 1
        if not runs or runs[-1][0] != negated:
            runs.append((negated, {}))
        # A backslash escapes the next character in a Git pattern.
        unescaped = re.sub(r"\\(.)", lambda match: glob.escape(match[1]), stripped_line)
        expression = glob.translate(
            unescaped, recursive=True, include_hidden=True, seps="/"
        )
        flags = directory_only, anchored or "/" in stripped_line
        runs[-1][1].setdefault(flags, []).append(expression)

    prefix = base.as_posix() + "/" if base.parts else ""
    rules = []
    for negated, groups in runs:
        for (directory_only, match_path), expressions in groups.items():
            raise_if_cancelled(cancellation_callback)
            rules.append(
                GitIgnoreRule(
                    re.compile("|".join(expressions)),
                    negated,
                    directory_only,
                    match_path,
                    prefix,
                    len(expressions),
                )
            )
    return rules


def is_gitignored(
    relative_path: Path,
    is_directory: bool,
    rules: list[GitIgnoreRule],
    cancellation_callback: CancellationCallback | None = None,
) -> bool:
    """Return True when .gitignore rules exclude a path."""

    path = relative_path.as_posix()
    name = relative_path.name
    for rule in reversed(rules):
        raise_if_cancelled(cancellation_callback)
        if rule.directory_only and not is_directory:
            continue
        if rule.prefix and not path.startswith(rule.prefix):
            continue
        if rule.match_path:
            matched = rule.pattern.fullmatch(path, len(rule.prefix))
        else:
            matched = rule.pattern.fullmatch(name)
        if matched:
            return not rule.negated
    return False


def walk(
    # Accept both strings from CLI/UI input and Path objects from Python code.
    path: str | Path,
    ignore_rules: set[str] | None = None,
    # Skip individual files larger than one megabyte by default.
    max_file_size: int = 1_000_000,
    # Abort unusually large traversals instead of consuming unbounded resources.
    max_files: int = 10_000,
    # Bound all visited directory entries, including ignored and unsupported files.
    max_entries: int = 100_000,
    cancellation_callback: CancellationCallback | None = None,
    check_binary: bool = True,
    selected: set[str] | None = None,
) -> list[Path]:
    """Return deterministic source-file paths relative to a repository root."""

    # Convert strings to Path objects, expand "~", resolve "..", and create a
    # canonical absolute root. Canonicalization is important for safe relative
    # paths and consistent repository identity.
    raise_if_cancelled(cancellation_callback)
    root = Path(path).expanduser().resolve()

    if not root.exists():
        raise FileNotFoundError(root)

    # Indexing expects a directory tree. A valid file path is still invalid as
    # a repository root, so distinguish it from a missing path.
    if not root.is_dir():
        raise NotADirectoryError(root)

    ignored_names = DEFAULT_IGNORED_NAMES
    if ignore_rules is not None:
        ignored_names = ignored_names.union(ignore_rules)

    gitignore_rules = load_gitignore_rules(
        root,
        max_size=max_file_size,
        cancellation_callback=cancellation_callback,
    )
    paths: list[Path] = []
    visited_entries = 0
    pending_directories = [(root, gitignore_rules)]

    while pending_directories:
        raise_if_cancelled(cancellation_callback)
        current_path, gitignore_rules = pending_directories.pop()
        child_directories: list[Path] = []

        try:
            current_status = os.lstat(current_path)
            resolved_directory = current_path.resolve(strict=True)
        except OSError:
            continue
        if _is_link_or_reparse_point(current_status):
            continue
        if not _is_within(resolved_directory, root):
            continue

        relative_directory = current_path.relative_to(root)
        if current_path != root:
            local = load_gitignore_rules(
                root,
                max_file_size,
                cancellation_callback,
                base=relative_directory,
            )
            if (
                local
                and rule_count(local) + rule_count(gitignore_rules)
                > MAX_GITIGNORE_RULES
            ):
                raise ValueError(
                    f".gitignore exceeds the {MAX_GITIGNORE_RULES} rule limit"
                )
            if local:
                gitignore_rules = gitignore_rules + local
        with os.scandir(current_path) as entries:
            for entry in entries:
                # Check and count immediately after scandir yields one entry.
                # This keeps a huge single directory from being materialized
                # before the configured traversal bound is enforced.
                raise_if_cancelled(cancellation_callback)
                visited_entries += 1
                _validate_entry_count(visited_entries, max_entries)

                relative_path = relative_directory / entry.name
                try:
                    entry_status = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if _is_link_or_reparse_point(entry_status):
                    continue
                if relative_path.parts[0] in ROOT_IGNORED_NAMES or any(
                    part in ignored_names for part in relative_path.parts
                ):
                    continue

                if entry.is_dir(follow_symlinks=False):
                    if is_gitignored(
                        relative_path,
                        True,
                        gitignore_rules,
                        cancellation_callback,
                    ):
                        continue
                    child_directories.append(current_path / entry.name)
                    continue

                if not entry.is_file(follow_symlinks=False):
                    continue
                name = relative_path.as_posix()
                if selected is not None and name not in selected:
                    continue
                if not safe_source_path(name) or not language_for(name):
                    continue
                if is_gitignored(
                    relative_path,
                    False,
                    gitignore_rules,
                    cancellation_callback,
                ):
                    continue
                if entry_status.st_size > max_file_size:
                    continue

                # File reads use descriptor-relative no-follow opens. The
                # indexing pass checks the complete body for binary data.
                if check_binary:
                    _, sample = read_beneath(root, relative_path, byte_limit=8192)
                    if b"\0" in sample:
                        continue
                raise_if_cancelled(cancellation_callback)

                paths.append(relative_path)
                if len(paths) > max_files:
                    raise ValueError(f"Repository exceeds the {max_files} file limit")

        # Reverse the local sort because the stack is last-in, first-out.
        # Retained directory names are bounded by the remaining entry budget.
        pending_directories.extend(
            (directory, gitignore_rules)
            for directory in sorted(
                child_directories,
                key=lambda directory: directory.name,
                reverse=True,
            )
        )

    # Filesystem traversal order is not guaranteed. Sorting by POSIX-style path
    # produces repeatable indexes and repeatable tests on every run.
    raise_if_cancelled(cancellation_callback)
    return sorted(paths, key=lambda item: item.as_posix())


def _validate_entry_count(entry_count: int, maximum: int) -> None:
    if entry_count > maximum:
        raise ValueError(f"Repository exceeds the {maximum} entry scan limit")


def _is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _is_link_or_reparse_point(path_status: os.stat_result) -> bool:
    if stat.S_ISLNK(path_status.st_mode):
        return True
    reparse_mask = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    file_attributes = getattr(path_status, "st_file_attributes", 0)
    return bool(reparse_mask and file_attributes & reparse_mask)
