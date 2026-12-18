"""Offline sensitivity check. Never filter production results using benchmark labels."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from app.indexing.blocks import lexical_blocks
from benchmarks.arb.adapters import project
from benchmarks.arb.corpus import (
    CHECKSUMS,
    DATA_REVISION,
    archive,
    inventory,
    snapshots,
)


def support(query: str, files: dict[str, bytes]) -> str:
    """Look for a whole identifier or two words occurring in one source block."""
    tokens = [w for w in query.split() if len(w) >= 3]
    terms = {w.casefold() for w in tokens}
    identifiers = {
        w.casefold() for w in tokens if "_" in w or re.search("[a-z][A-Z]", w)
    }
    if len(terms) < 3:
        return "short_query"
    matched = False
    for path, data in files.items():
        for _, _, text in lexical_blocks(data):
            hits = terms.intersection(
                re.findall(r"\w+", (path + " " + text).casefold())
            )
            if len(hits) >= 2 or identifiers.intersection(hits):
                return "identifier_or_pair"
            matched |= bool(hits)
    return "one_per_block" if matched else "no_whole_term"


def audit(cache: Path, results: Path):
    manifest = json.loads((results / "arb-manifest.json").read_text())
    protocol = manifest["protocol"]
    if protocol["data"] != DATA_REVISION or manifest["archives"] != CHECKSUMS:
        raise ValueError("Unrecognized data revision")
    expected = {
        (s["family"], s["repository"], s["commit"]): s["sha256"]
        for s in manifest["snapshots"]
    }
    records = {}
    with (results / "arb.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            if row["method"] == "context_text" and row["budget"] == 2000:
                if row["task"] in records:
                    raise ValueError("Duplicate observation")
                records[row["task"]] = row
    stats = {"positive": Counter(), "negative": Counter()}
    for family in protocol["families"]:
        path = archive(cache, family)
        selection = inventory(
            path,
            family,
            protocol["max_release_files"],
            exclude=protocol.get("excluded_repositories", ()),
        )
        for identity, _, snapshot, _, samples in snapshots(path, family, selection):
            if expected.pop((family, *identity)) != snapshot.digest:
                raise ValueError("Corpus changed")
            for sample in samples:
                query = project(family, sample["query"], snapshot.sources)
                level = support(query.terms, snapshot.sources)
                task = hashlib.sha256(sample["id"].encode()).hexdigest()[:16]
                row = records.pop(task)
                if identity != (row["repository"], row["commit"]):
                    raise ValueError("Base revision changed")
                group = stats["positive" if row["targets"] else "negative"]
                group["total"] += 1
                group[level] += 1
                if level in {"one_per_block", "no_whole_term"} and not row["abstained"]:
                    group["additional_abstentions"] += 1
                    group["lost_target_in_budget"] += bool(row["ranks"])
                    group["lost_hit_at_3"] += any(rank <= 3 for rank in row["ranks"])
    if expected or records:
        raise ValueError("Incomplete snapshot or question coverage")
    return {"revision": protocol["revision"], "budget": 2000, "counts": stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.cache, args.results), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
