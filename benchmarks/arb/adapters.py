"""One allowed question, projected deterministically onto each public query surface."""

import json
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from app.core.context import ContextRequest
from benchmarks.arb.control import search

BUDGETS = (1000, 2000, 4000)
TERM = re.compile(r"\b[A-Za-z_]\w{2,79}\b", re.ASCII)
FRAME = re.compile(r'([\w./-]+\.\w+)(?::|", line )([1-9]\d{0,7})')
STOP = frozenset(
    """the and from return this that with issue title body excerpt where when while
are can could shall should would there they you your for file code test tests does pytest
not have using used function error fail failed github com https http www version line
which will what has how above below but was were into all same true false def import
class let pub struct func package self use main only new fix add support see after before
""".split()
)
PRESETS = {
    "code2test": "test",
    "comment2context": "debug",
    "edit2ripple": "refactor",
    "trace2code": "debug",
    "abstention": "locate",
}


@dataclass(frozen=True)
class Question:
    terms: str
    given: tuple[str, ...]
    at: str | None
    task: str


def resolve_frame(text, files):
    for match in FRAME.finditer(text):
        name, line = match.groups()
        if name in files:
            return f"{name}:{line}"
        matches = [p for p in files if p.endswith("/" + name) or name.endswith("/" + p)]
        if len(matches) == 1:
            return f"{matches[0]}:{line}"
    return None


def project(family, query, files):
    """Never accept sample metadata, private fixes or gold labels here."""
    given = list(query.get("implementation_files", []))
    for key in ("changed_file", "anchor_file", "given_file"):
        if path := query.get(key):
            given.append(path)
    text = "\n".join(
        query[k]
        for k in (
            "pr_title",
            "pr_body",
            "failure_excerpt",
            "review_comment",
            "diff_hunk_context",
            "intent",
            "anchor_diff",
            "text",
        )
        if k in query
    )
    counts = Counter(w for w in TERM.findall(text) if w.casefold() not in STOP)
    # A short shared identifier query fits all controls. Keep spelling and
    # prefer code-shaped terms, path stems and repeated tokens over prose.
    for path in given:
        stem = Path(path).stem
        if TERM.fullmatch(stem) and stem not in {"index", "mod", "lib", "__init__"}:
            counts[stem] += 4

    def priority(word):
        code = "_" in word or re.search("[a-z][A-Z]", word) or word + "(" in text
        return (int(bool(code)) * 3 + counts[word], len(word))

    terms = sorted(counts, key=priority, reverse=True)[:6]
    if not terms:
        terms = TERM.findall(text)[:6] or ["unknown"]
    at = resolve_frame(text, files) if family == "trace2code" else None
    if given and given[0] in files:
        path = given[0]
        lines = files[path].decode().splitlines()
        line = query.get("line")
        if hunk := re.search(r"^@@ -(\d+)", query.get("anchor_diff", ""), re.M):
            line = int(hunk[1])
        if not isinstance(line, int) or not 1 <= line <= len(lines):
            scores = [sum(w in source for w in terms) for source in lines]
            line = scores.index(max(scores)) + 1 if any(scores) else None
        if line:
            at = f"{path}:{line}"
    return Question(" ".join(terms), tuple(given), at, PRESETS[family])


def literal(files, question):
    terms = set(question.terms.lower().split())
    hits = []
    for path, data in files.items():
        best = None
        for number, line in enumerate(data.decode().splitlines(), 1):
            score = len(terms.intersection(TERM.findall(line.lower())))
            if score and (best is None or score > best[0]):
                best = (score, number, line)
        if best:
            hits.append((-best[0], path, *best[1:]))
    return "\n".join(
        f"{path}:{n} {line[:700]}" for _, path, n, line in sorted(hits)[:20]
    )


def controls(root, paths, questions, *, archive=None, python=sys.executable):
    """No environment, chat history, neighboring checkout or label data goes to a control."""
    spec = dict(
        paths=sorted(paths), queries=[q.terms for q in questions], budgets=BUDGETS
    )
    if archive:
        spec["archive"] = str(archive)
    child = subprocess.run(
        [
            str(python),
            "-I",
            "-B",
            str(Path(__file__).with_name("control.py").resolve()),
        ],
        input=json.dumps(spec),
        text=True,
        capture_output=True,
        timeout=240,
        cwd=root,
        env={
            "HOME": str(root.parent),
            "TMPDIR": str(root.parent),
            "PATH": os.defpath,
            "GRAPHIFY_MAX_WORKERS": "1",
        },
    )
    if child.returncode:
        # Show exception type only. Never copy corpus text into the published report.
        kind = (
            child.stderr.splitlines()[-1].split(":")[0][:60]
            if child.stderr
            else "unknown"
        )
        raise RuntimeError(f"Control failed ({child.returncode}, {kind})")
    return json.loads(child.stdout)


@dataclass(frozen=True)
class Answer:
    text: str
    citations: list[tuple[int, str]]
    abstained: bool
    status: str = "ok"


def answer(method, text, files):
    pattern = (
        r"^NODE .*? \[src=(.+?) loc="
        if method == "graphify"
        else r"^([^ \n].*?):[1-9]\d*(?= )"
    )
    citations = [
        (m.end(), m[1]) for m in re.finditer(pattern, text, re.M) if m[1] in files
    ]
    abstained = not text.strip() or (
        method == "graphify" and text.startswith("No matching nodes")
    )
    return Answer(text, citations, abstained, "no_match" if abstained else "ok")


def context(runtime, question, budget, *, text_only=False, detail="auto"):
    anchor = (
        {"at": question.at}
        if question.at and not text_only
        else {"query": question.terms}
    )
    result = runtime.context(
        ContextRequest(**anchor, task=question.task, budget=budget, detail=detail)
    )
    text = result.render()
    citations = []
    offset = 0
    for item in result.items:
        header = " " + item["ref"] + "]"
        end = text.find(header, offset)
        if end < 0:
            raise ValueError("Missing rendered reference")
        offset = end + len(header)
        if item.get("location"):
            citations.append((offset, item["location"].rsplit(":", 1)[0]))
    return Answer(text, citations, result.status == "no_match", result.status)


def recovery(runtime, question, budget):
    """Charge both responses when an initial frame fails to surface another file."""
    if not question.at:
        return context(runtime, question, budget)
    first = min(400, budget // 4)
    frame = context(runtime, question, first, detail="location")
    anchor = question.at.rsplit(":", 1)[0]
    if any(
        path != anchor and path not in question.given for _, path in frame.citations
    ):
        return frame
    text = context(runtime, question, budget - first, text_only=True)
    prefix = frame.text + "\n"
    citations = frame.citations + [
        (len(prefix) + offset, path) for offset, path in text.citations
    ]
    return Answer(
        prefix + text.text, citations, frame.abstained and text.abstained, "partial"
    )


def responses(runtime, root, files, questions, legacy=None):
    upstream = controls(root, files, questions)
    baseline = (
        controls(root, files, questions, **legacy)
        if legacy
        else [{"answers": {}, "rejected": None} for _ in questions]
    )
    for index, question in enumerate(questions):
        common = {"literal": literal(files, question), **baseline[index]["answers"]}
        for mode in ("lexical", "graph"):
            common[f"v5_{mode}"] = search(runtime, root, question.terms, mode)
        for budget in BUDGETS:
            rendered = {**common, "graphify": upstream[index][str(budget)]}
            for method, text in rendered.items():
                yield (
                    index,
                    budget,
                    method,
                    answer(method, text, files),
                    baseline[index]["rejected"],
                )
            for name, result in (
                ("context", context(runtime, question, budget)),
                ("context_text", context(runtime, question, budget, text_only=True)),
                ("context_recovery", recovery(runtime, question, budget)),
            ):
                yield index, budget, name, result, baseline[index]["rejected"]
