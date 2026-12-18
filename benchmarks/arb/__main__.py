"""Offline ARB diagnostic. Only --fetch contacts a public archive host."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

from app.core.config import Settings
from app.core.runtime import build_runtime
from app.indexing.graphify_provider import GraphifyProvider
from app.indexing.snapshot import scan
from benchmarks.arb.adapters import BUDGETS, project, responses
from benchmarks.arb.corpus import (
    CHECKSUMS,
    DATA_REVISION,
    archive,
    inventory,
    prior_repositories,
    snapshots,
    stage,
)
from benchmarks.arb.metrics import markdown, score
from benchmarks.tokenizer import Meter

LEGACY = "7a8b1dbceffb334048be85f92c2359bd67693079"


def evaluate(batch, meter, lock, legacy):
    (repo, commit), language, snapshot, prefixes, samples = batch
    with tempfile.TemporaryDirectory(prefix="firelens-arb-") as tmp:
        root = Path(tmp).resolve() / "corpus"
        stage(snapshot, root)
        settings = Settings(
            allowed_roots=[root], data_dir=root.parent / "data", reuse=False
        )
        runtime = build_runtime(settings)
        report = runtime.index_repository(root)
        if report.provider != GraphifyProvider.name or report.file_count != len(
            snapshot.sources
        ):
            raise RuntimeError("Expected the pinned graph on the same files")
        questions = [
            project(row["task_type"], row["query"], snapshot.sources) for row in samples
        ]
        rows = []
        for i, budget, method, answer, rejected in responses(
            runtime,
            root,
            snapshot.sources,
            questions,
            legacy if language == "python" else None,
        ):
            sample = samples[i]
            with lock:
                metrics = score(
                    sample, questions[i].given, snapshot.sources, answer, meter, budget
                )
            family = sample["task_type"]
            if family == "abstention":
                family += (
                    "_natural" if sample["metadata"]["organic"] else "_counterfactual"
                )
            rows.append(
                dict(
                    task=hashlib.sha256(sample["id"].encode()).hexdigest()[:16],
                    family=family,
                    repository=repo,
                    commit=commit,
                    language=language,
                    method=method,
                    budget=budget,
                    **metrics,
                )
            )
        if scan(root, settings.limits).digest != snapshot.digest:
            raise ValueError("One of the methods altered the shared corpus")
        return dict(
            repository=repo,
            commit=commit,
            sha256=snapshot.digest,
            language=language,
            file_count=report.file_count,
            truncated_files=prefixes,
            v4_rejected=rejected,
            records=rows,
        )


def run(args, legacy):
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    protocol = dict(
        data=DATA_REVISION,
        revision=revision,
        graphify=GraphifyProvider.name,
        tokenizer="js-tiktoken 1.0.21 o200k_base",
        legacy=LEGACY if legacy else None,
        max_release_files=args.max_files,
        budgets=list(BUDGETS),
        families=args.families,
    )
    excluded = prior_repositories(args.disjoint_from) if args.disjoint_from else []
    if excluded:
        protocol["excluded_repositories"] = excluded
    lock = Lock()
    all_records = []
    corpora = []
    with Meter(args.meter) as meter, ThreadPoolExecutor(max_workers=args.jobs) as pool:

        def compare(batch):
            return evaluate(batch, meter, lock, legacy)

        for family in args.families:
            path = archive(args.cache, family)
            selection = inventory(path, family, args.max_files, exclude=excluded)
            count = len(selection)
            done = set()
            journal = output / f"checkpoint-{family}.jsonl"
            if journal.exists():
                with journal.open() as stream:
                    if json.loads(next(stream)) != protocol:
                        raise ValueError(
                            "Different protocol. Choose a fresh output directory."
                        )
                    for line in stream:
                        record = json.loads(line)
                        all_records.extend(record.pop("records"))
                        done.add((record["repository"], record["commit"]))
                        corpora.append(dict(family=family, **record))
            else:
                journal.write_text(json.dumps(protocol) + "\n")
            todo = {k: v for k, v in selection.items() if k not in done}
            with journal.open("a") as stream:
                jobs = snapshots(path, family, todo)
                for record in pool.map(compare, jobs, buffersize=args.jobs):
                    print(
                        json.dumps(record, separators=(",", ":")),
                        file=stream,
                        flush=True,
                    )
                    all_records.extend(record.pop("records"))
                    done.add((record["repository"], record["commit"]))
                    corpora.append(dict(family=family, **record))
                    print(
                        f"{family} {len(done)}/{count}  {record['repository']}  {record['file_count']} files",
                        flush=True,
                    )
            if done != selection.keys():
                raise ValueError("Incomplete snapshot results")
    if not all_records:
        raise ValueError("No questions meet the selected size and project filters")
    all_records.sort(
        key=lambda r: (
            r["family"],
            r["repository"],
            r["task"],
            r["budget"],
            r["method"],
        )
    )
    corpora.sort(key=lambda r: (r["family"], r["repository"], r["commit"]))
    (output / "arb.jsonl").write_text(
        "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in all_records)
    )
    (output / "arb-manifest.json").write_text(
        json.dumps(
            dict(protocol=protocol, archives=CHECKSUMS, snapshots=corpora), indent=2
        )
        + "\n"
    )
    (output / "ARB.md").write_text(
        markdown(all_records, args.max_files, revision, excluded=excluded)
    )
    print(f"{len(all_records)} observations over {len(corpora)} release snapshots")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Only download and verify the frozen archives",
    )
    parser.add_argument("--meter", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--v4-archive", type=Path, help="Trusted clean archive of the reference commit"
    )
    parser.add_argument("--v4-python", type=Path)
    parser.add_argument("--max-files", type=int, default=1000)
    parser.add_argument(
        "--disjoint-from",
        type=Path,
        help="Exclude every project in the specified prior arb-manifest.json",
    )
    parser.add_argument("--jobs", type=int, default=1, choices=range(1, 5))
    parser.add_argument(
        "--families", nargs="+", choices=CHECKSUMS, default=list(CHECKSUMS)
    )
    args = parser.parse_args()
    if args.fetch:
        for family in args.families:
            print(archive(args.cache, family, fetch=True))
        return
    if not args.meter or not args.output or args.max_files < 1:
        parser.error("Provide --meter, --output and a positive --max-files")
    if bool(args.v4_archive) != bool(args.v4_python):
        parser.error("--v4-archive and --v4-python are a pair")
    legacy = None
    if args.v4_archive:
        legacy = dict(
            archive=args.v4_archive.resolve(), python=args.v4_python.absolute()
        )
    run(args, legacy)


if __name__ == "__main__":
    main()
