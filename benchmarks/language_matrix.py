"""Reproduce the language grid without executing any project or making requests."""

import argparse
import json
import platform
import sys
import tempfile
from pathlib import Path

from app.core.config import Settings
from app.core.context import ContextRequest
from app.core.runtime import build_runtime
from app.indexing.git_snapshot import capture
from app.indexing.graphify_provider import VERSION, GraphifyProvider
from app.indexing.languages import BY_SUFFIX, EXTENSIONS
from app.indexing.snapshot import Snapshot
from app.search.evidence import Traversal
from app.search.review import ReviewSelection
from app.storage.database import SQLiteIndexStore
from benchmarks.fixtures.inheritance import EXAMPLES as BASE_TYPES
from benchmarks.fixtures.languages import EXAMPLES
from benchmarks.fixtures.repository import git
from benchmarks.public_examples import MANIFEST, examples

NOT_APPLICABLE = "—"
TESTED = "tested"
PARTIAL = "partial"
LEXICAL = "lexical only"
UNAVAILABLE = "unavailable"


def mark(value):
    return TESTED if value else PARTIAL


def public_samples(provider, cache):
    results = {}
    if cache is None:
        return results
    for language, files in examples(cache):
        batch = provider.extract(files)
        result = {
            "files": len(files),
            "declarations": sum(node.kind != "file" for node in batch.nodes),
            "ranges": sum(
                node.kind != "file" and node.end is not None for node in batch.nodes
            ),
            "calls": sum(edge.kind == "calls" for edge in batch.edges),
            "parse_warnings": sum(
                "lexical evidence only" in note for note in batch.diagnostics
            ),
        }
        results[language] = result
    return results


def bases(provider):
    sources = {
        f"{name}/types.{extension}": (
            text.replace("Base", name.title() + "Base").replace(
                "Derived", name.title() + "Derived"
            )
            + "\n"
        ).encode()
        for name, (extension, text) in BASE_TYPES.items()
    }
    batch = provider.extract(sources)
    by_id = {n.id: n for n in batch.nodes}
    tested = set()
    for edge in batch.edges:
        if edge.kind != "inherits":
            continue
        child, parent = by_id[edge.source], by_id[edge.target]
        if (
            child.path == parent.path
            and child.name.endswith("Derived")
            and parent.name.endswith("Base")
        ):
            tested.add(child.path.split("/")[0])
    return tested


def mutation(base, files, rows):
    root = base / "work"
    root.mkdir()
    for relative, data in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "--all")
    git(root, "commit", "-qm", "test: initial matrix")

    def build(name):
        engine = build_runtime(Settings(data_dir=base / name, allowed_roots=[root]))
        report = engine.index_repository(root)
        return SQLiteIndexStore(report.database_path), engine

    original, _ = build("original")
    build("updated")
    for case in EXAMPLES:
        data = files[case.target].split(b"\r\n")
        data[case.first - 1] += b" "
        (root / case.target).write_bytes(b"\r\n".join(data))
    updated, engine = build("updated")
    fresh, _ = build("fresh")
    review = capture(root, "W", engine.settings.limits)
    with (
        original.reader() as before,
        updated.reader() as current,
        fresh.reader() as clean,
    ):
        if (before.metadata["digest"], current.metadata["digest"]) != (
            review.before.digest,
            review.after.digest,
        ):
            raise AssertionError("Git and live snapshots disagree")
        valid_audit = current.audit_digests()
        baseline = clean.audit_digests()
        if valid_audit != baseline:
            differences = [
                key for key in valid_audit if valid_audit[key] != baseline[key]
            ]
            raise AssertionError(
                f"Fresh and incremental records differ in {differences}"
            )
        for case in EXAMPLES:
            row = rows[case.format]
            request = ContextRequest(diff="worktree", path=case.target)
            selection = ReviewSelection(review, before, current, request, None).select(
                case.target
            )
            row["diff"] = mark(
                any(
                    e.node.name == case.name
                    and e.change
                    and e.change.action == "modified"
                    and not e.historical
                    for e in selection.entries
                )
            )
            row["parity"] = TESTED
            candidates = [
                n
                for n in current.exact(case.name, case.target)
                if n.start == case.first
            ]
            row["reverse"] = PARTIAL
            row["test"] = PARTIAL
            for node in candidates:
                neighbors = current.neighbors(
                    node.id, ("calls", "references", "imports"), "incoming", 20
                )
                if any(
                    item.node.path == case.test and item.edge.line == case.line
                    for item in neighbors
                ):
                    row["reverse"] = TESTED
                if any(
                    item.node.path == case.test
                    for item in Traversal(current, None).tests(node)
                ):
                    row["test"] = TESTED
    for case in EXAMPLES:
        (root / case.target).write_bytes(case.broken_source())
    updated, _ = build("updated")
    fresh, _ = build("fresh-broken")
    with updated.reader() as current, fresh.reader() as clean:
        if current.audit_digests() != clean.audit_digests():
            raise AssertionError("Syntax errors differ after incremental refresh")
        for case in EXAMPLES:
            row = rows[case.format]
            if row["range"] != TESTED:
                row["syntax"] = UNAVAILABLE
                continue
            row["syntax"] = mark(
                not current.declarations(case.target)
                and "lexical evidence only" in (current.file_issue(case.target) or "")
                and current.source(case.target) == case.broken_source()
            )
    return valid_audit


def extension_survey(provider):
    from graphify.extract import _DISPATCH

    samples = {}
    for case in EXAMPLES:
        language = BY_SUFFIX[Path(case.file).suffix]
        for ext in EXTENSIONS[language].split():
            key = f"probes/{case.format}/unit{ext}"
            samples.setdefault(key, case.files()[case.target])
    result = provider.extract(samples)
    seen = {n.path for n in result.nodes if n.kind != "file" and n.end}
    return {
        "dispatch": dict(sorted((ext, fn.__name__) for ext, fn in _DISPATCH.items())),
        "other": sorted(ext for ext in _DISPATCH if ext.casefold() not in BY_SUFFIX),
        "probed": sorted({Path(path).suffix for path in samples}),
        "with_ranges": sorted({Path(path).suffix for path in seen}),
    }


def measure(cache=None):
    provider = GraphifyProvider()
    files = {p: data for example in EXAMPLES for p, data in example.files().items()}
    batch = provider.extract(files)
    nodes = {n.id: n for n in batch.nodes}
    inheritance = bases(provider)
    shadow = provider.extract(
        {p: data for case in EXAMPLES for p, data in case.files(shadow=True).items()}
    )
    decoys = {n.id: n for n in shadow.nodes}
    malformed = provider.extract(
        {p: data for case in EXAMPLES for p, data in case.files(malformed=True).items()}
    )
    remaining = provider.extract(
        {
            p: data
            for case in EXAMPLES
            for p, data in case.files().items()
            if p != case.target
        }
    )
    rows = {}
    for case in EXAMPLES:
        targets = [
            n
            for n in batch.nodes
            if n.path == case.target and n.name == case.name and n.start == case.first
        ]
        links = [
            edge
            for edge in batch.edges
            if nodes[edge.source].path == case.test
            and nodes[edge.target].path == case.target
        ]

        def is_range(node):
            data = files[case.target]
            return (
                node.end == case.last
                and node.start_byte is not None
                and node.end_byte is not None
                and data[: node.start_byte].count(b"\n") + 1 == case.first
                and data[: node.end_byte].rstrip(b"\r\n").count(b"\n") + 1 == case.last
                and case.name.encode() in data[node.start_byte : node.end_byte]
            )

        row = {
            "wave": case.wave,
            "extension": Path(case.target).suffix,
            "definition": TESTED
            if len(targets) == 1
            else (PARTIAL if targets else LEXICAL),
            "range": mark(len(targets) == 1 and is_range(targets[0])),
            "imports": mark(any(e.kind == "imports" for e in links)),
            "calls": mark(
                any(
                    e.kind == "calls"
                    and e.line == case.line
                    and nodes[e.target] in targets
                    for e in links
                )
            ),
            "base": mark(case.format in inheritance)
            if case.format in BASE_TYPES
            else UNAVAILABLE,
            "negative": mark(
                any(
                    n.path == "unrelated/" + case.target and n.name == case.name
                    for n in shadow.nodes
                )
                and not any(
                    decoys[e.source].path == case.test
                    and decoys[e.target].path.startswith("unrelated/")
                    for e in shadow.edges
                )
            ),
            "deletion": mark(not any(n.path == case.target for n in remaining.nodes)),
            "malformed": mark(
                not any(n.path == case.target for n in malformed.nodes)
                and any(n.startswith(case.target + ":") for n in malformed.diagnostics)
            ),
        }
        rows[case.format] = row
    with tempfile.TemporaryDirectory() as temp:
        hashes = mutation(Path(temp).resolve(), files, rows)
    for name in ("sql", "html", "css", "terraform"):
        rows[name]["calls"] = rows[name]["test"] = NOT_APPLICABLE
    for name in ("vue", "svelte", "astro"):
        rows[name]["calls"] = rows[name]["test"] = UNAVAILABLE
    return {
        "provider": batch.provider,
        "versions": dict(sorted(batch.versions.items())),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "manifest": Snapshot.from_sources(files).digest,
        "files": len(files),
        "rows": rows,
        "audit": hashes,
        "inventory": extension_survey(provider),
        "public": public_samples(provider, cache),
    }


def markdown(report):
    columns = [
        "definition",
        "range",
        "imports",
        "calls",
        "reverse",
        "base",
        "test",
        "diff",
        "negative",
        "deletion",
        "malformed",
        "syntax",
        "parity",
    ]
    symbols = {
        TESTED: "T",
        PARTIAL: "P",
        LEXICAL: "L",
        UNAVAILABLE: "U",
        NOT_APPLICABLE: "—",
    }
    lines = [
        "# Language capability checks",
        "",
        f"Generated by `python -m benchmarks.language_matrix` with {report['provider']}, Python {report['python']} on {report['platform']}. See [the run data](languages.json) for grammar versions, source and record hashes, and individual results.",
        "",
        "T means tested on this fixture. P means partial or the expected edge was missing. L means lexical only. U means unavailable or unverified by this probe. A dash marks an inapplicable operation. JSX and TSX have separate syntax checks. Each row measures one format and the stated extension.",
        "",
        "Ranges include UTF-8 before the declaration and CRLF line endings. Call checks name a target and an exact call line. Reverse checks read incoming edges in SQLite. Imports must reach the subject file directly. An absent import or a link via another module can leave a P even when a call resolves. Base checks cover a separate inheritance or equivalent example. Tests are static suggestions. Component rows check component imports, with no claim about executing the embedded function.",
        "",
        "VB.NET checks a module-qualified invocation and Pascal checks a program with one explicit unit and a public function. These inferences require a unique local export in the same directory. The Fortran row omits EXTERNAL and stays partial because array subscripts look like calls. A separate regression checks an explicit EXTERNAL function and rejects shadowing arrays.",
        "",
        "Diff checks edit each target line and verify that worktree review selects the changed declaration. Negative checks add an unrelated definition of the same name. Deletion removes the target files. Malformed replaces them with invalid UTF-8. Syntax breaks a declaration in valid UTF-8 and checks for a diagnostic, removal of the old symbols and retention of the current source. Parity compares fresh and incremental records for the mixed project after both valid edits and syntax errors.",
        "",
        "| Wave | Format | Extension | "
        + " | ".join(c.title() for c in columns)
        + " |",
        "|---|---|---|" + "---|" * len(columns),
    ]
    for name, row in report["rows"].items():
        lines.append(
            f"| {row['wave']} | {name} | `{row['extension']}` | "
            + " | ".join(symbols[row[c]] for c in columns)
            + " |"
        )
    inventory = report["inventory"]
    lines.extend(
        [
            "",
            "## Additional suffixes",
            "",
            "The same declaration syntax was submitted with alternate file extensions. A returned span only verifies dispatch and range availability on this sample. It says nothing about dialects, cross-file resolution or header ambiguity.",
            "",
            "At least one range was returned for "
            + ", ".join(f"`{p}`" for p in inventory["with_ranges"])
            + ".",
            "",
            "No range was returned for "
            + ", ".join(
                f"`{p}`"
                for p in sorted(
                    set(inventory["probed"]) - set(inventory["with_ranges"])
                )
            )
            + ".",
            "",
            f"Graphify {VERSION} dispatches {len(inventory['dispatch'])} suffixes. Its other suffixes are outside the tested registry or restricted to specific configuration files in FireLens. They are "
            + ", ".join(f"`{p}`" for p in inventory["other"])
            + ".",
        ]
    )
    if report["public"]:
        manifest = json.loads(MANIFEST.read_text())
        lines.extend(
            [
                "",
                "## Independent public source samples",
                "",
                "Each [pinned sample](../fixtures/public.json) was parsed separately. Counts describe extraction, without running the projects. A zero can mean a template has no declaration or that extraction missed it. This is a smoke test with no recall or correctness denominator.",
                "",
                "| Format | Source at pinned revision | Files | Declarations | Ranges | Calls | Files with parse warnings |",
                "|---|---|---:|---:|---:|---:|---:|",
            ]
        )
        for name, data in report["public"].items():
            pin = manifest[name]
            url = (
                f"https://github.com/{pin['repo']}/tree/{pin['commit']}/{pin['prefix']}"
            )
            lines.append(
                f"| {name} | [{pin['repo']}]({url}) | "
                + " | ".join(
                    str(data[key])
                    for key in (
                        "files",
                        "declarations",
                        "ranges",
                        "calls",
                        "parse_warnings",
                    )
                )
                + " |"
            )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-cache", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = measure(args.public_cache)
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "languages.json").write_text(json.dumps(report, indent=2) + "\n")
        (args.output / "LANGUAGES.md").write_text(markdown(report))
    else:
        print(markdown(report))


if __name__ == "__main__":
    main()
