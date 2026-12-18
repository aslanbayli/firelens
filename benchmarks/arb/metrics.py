"""Only score complete, eligible file citations visible after real token clipping."""

from collections import defaultdict
from statistics import mean


def targets(sample):
    gold = sample["gold"]
    if gold.get("no_gold"):
        return set()
    field = {
        "code2test": "related_tests",
        "trace2code": "root_cause_files",
        "comment2context": "must_context_files",
        "edit2ripple": "files",
    }[sample["task_type"]]
    values = (
        gold.get("files")
        or gold.get(field)
        or gold.get("root_cause_files")
        or gold.get("related_tests")
    )
    if not values:
        raise ValueError("Missing positive file labels")
    return {v["path"] if isinstance(v, dict) else v for v in values}


def score(sample, given, files, response, meter, budget):
    visible, tokens = meter.pack(response.text + "\n", budget)
    if tokens > budget:
        raise ValueError("Actual token limit exceeded")
    paths = list(
        dict.fromkeys(
            path
            for end, path in response.citations
            if end <= len(visible) and path not in given and path in files
        )
    )
    gold = targets(sample)
    if gold.intersection(given):
        raise ValueError("Benchmark labeled a given file as a target")
    return dict(
        status=response.status,
        tokens=tokens,
        bytes=len(visible.encode()),
        files=len(paths),
        targets=len(gold),
        eligible_targets=len(gold.intersection(files)),
        ranks=[i for i, path in enumerate(paths, 1) if path in gold],
        abstained=response.abstained,
    )


def average(values):
    return round(mean(values), 4) if values else None


def summary(records):
    positive = [r for r in records if r["targets"]]
    negative = [r for r in records if not r["targets"]]
    return {
        "n": len(records),
        "positive": len(positive),
        "negative": len(negative),
        "hit_at_3": average([int(any(i <= 3 for i in r["ranks"])) for r in positive]),
        "file_recall_at_5": average(
            [sum(i <= 5 for i in r["ranks"]) / r["targets"] for r in positive]
        ),
        "reciprocal_rank": average(
            [1 / r["ranks"][0] if r["ranks"] else 0 for r in positive]
        ),
        "file_recall_in_budget": average(
            [len(r["ranks"]) / r["targets"] for r in positive]
        ),
        "any_target_in_budget": average([bool(r["ranks"]) for r in positive]),
        "abstention_accuracy": average([r["abstained"] for r in negative]),
        "false_abstentions": sum(r["abstained"] for r in positive),
        "wrong_confident_edges": None,
        "mean_tokens": average([r["tokens"] for r in records]),
        "mean_bytes": average([r["bytes"] for r in records]),
        "failures": sum(
            r["status"] in {"unavailable", "unsupported", "error"} for r in records
        ),
    }


def grouped(records, group):
    groups = defaultdict(list)
    for r in records:
        name = r[group] if group else "all"
        groups[name, r["method"], r["budget"]].append(r)
    return [
        {"stratum": name, "method": method, "budget": budget, **summary(rows)}
        for (name, method, budget), rows in sorted(groups.items())
    ]


def markdown(records, limit, revision, *, excluded=()):
    out = [
        "# Fixed-budget retrieval on frozen repositories",
        "",
        f"FireLens `{revision}`. We included snapshots up to {limit:,} files by release manifest size. "
        "Methods use the same eligible source files in each snapshot. "
        "The legacy comparison is limited to the Python stratum. All rows use a local o200k_base tokenizer. "
        "The unit is a complete file citation that survived clipping, with the supplied files excluded. "
        "Gold files outside the eligible set still count in the denominator. These are local diagnostics with a restricted corpus. "
        "The official leaderboard uses different candidate sets and metrics.",
        "",
        "No prompts, repository contents or model calls are in [the per-question records](arb.jsonl). "
        "The runner retains only counts, target ranks and public revision identifiers. "
        "The data has no verified edge labels, so wrong confident edges are unmeasured. "
        "No end-to-end task conclusions follow from citation coverage.",
        "",
        "The original context strategy uses a supplied or derived line when available. "
        "The text strategy sends the same short terms as lexical search. Recovery first "
        "requests locations for the frame with at most a quarter of the budget. If "
        "there is no other file, it spends the balance on text. Both responses count. "
        "The release truncates many source files. See arb-manifest.json for counts.",
        "",
        "The columns show positive and negative question counts, hit@3, recall@5, mean reciprocal rank, "
        "mean fraction of target files cited anywhere in budget, correct abstentions on negatives, "
        "mean rendered tokens and mean bytes. A dash indicates an unavailable rate.",
        "",
    ]
    if excluded:
        out[2:2] = [
            f"This separate sample excludes all {len(excluded)} repositories in the prior run, "
            "including any other commits from those repositories. See the "
            "[manifest](arb-manifest.json) for the exclusions and source digests.",
            "",
        ]
    for key, title in (
        (None, "All selected questions"),
        ("language", "Primary language"),
        ("family", "Task"),
        ("repository", "Repository"),
    ):
        out.extend(
            [
                f"## {title}",
                "",
                "| Group | Method | Budget | Pos | Neg | Hit@3 | Recall@5 | MRR | In budget | Abstain | Tokens | Bytes |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for r in grouped(records, key):
            vals = [
                r[c]
                for c in (
                    "stratum",
                    "method",
                    "budget",
                    "positive",
                    "negative",
                    "hit_at_3",
                    "file_recall_at_5",
                    "reciprocal_rank",
                    "file_recall_in_budget",
                    "abstention_accuracy",
                    "mean_tokens",
                    "mean_bytes",
                )
            ]
            out.append(
                "| " + " | ".join("—" if v is None else str(v) for v in vals) + " |"
            )
        out.append("")
    return "\n".join(out)
