"""Validated, shared CLI/MCP request and one visible rendering per response."""

import json
import re
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Task = Literal[
    "locate", "refactor", "test", "review", "debug", "implement", "understand"
]
Group = Literal[
    "definition",
    "callers",
    "callees",
    "references",
    "tests",
    "imports",
    "bases",
    "changes",
]
Detail = Literal[
    "auto", "location", "signature", "outline", "excerpt", "implementation"
]
Expansion = Literal[
    "enclosing_condition",
    "call_arguments",
    "return_value",
    "error_handling",
    "test_assertions",
    "implementation",
]
Status = Literal[
    "ok",
    "no_match",
    "ambiguous",
    "partial",
    "stale",
    "unsupported",
    "unavailable",
    "overflow",
]
Query = Annotated[str, StringConstraints(min_length=1, max_length=2000)]
# Reserve the outer JSON or text framing before assigning individual budgets.
BATCH_OVERHEAD = 48


class ContextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    repository: str | None = Field(default=None, min_length=1, max_length=4096)
    symbol: str | None = Field(default=None, min_length=1, max_length=2000)
    at: str | None = Field(default=None, min_length=3, max_length=4110)
    query: Query | None = None
    queries: list[Query] | None = Field(default=None, min_length=2, max_length=5)
    literal: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=False, min_length=1, max_length=2000),
        ]
        | None
    ) = None
    diff: Literal["staged", "worktree"] | None = None
    ref: str | None = Field(default=None, min_length=1, max_length=256)
    expand: Expansion | None = None
    path: str | None = Field(default=None, min_length=1, max_length=4096)
    task: Task = "locate"
    include: list[Group] | None = Field(default=None, min_length=1, max_length=8)
    detail: Detail = "auto"
    budget: int = Field(default=1600, ge=128, le=8192)
    cursor: str | None = Field(default=None, min_length=1, max_length=128)
    delta_from: str | None = Field(default=None, min_length=1, max_length=128)
    untracked: bool = False

    @model_validator(mode="after")
    def validate_anchor(self) -> "ContextRequest":
        if (
            sum(
                value is not None
                for value in (
                    self.symbol,
                    self.at,
                    self.query,
                    self.queries,
                    self.literal,
                    self.diff,
                    self.ref,
                )
            )
            != 1
        ):
            raise ValueError(
                "Provide exactly one of symbol, at, query, queries, literal, diff or ref"
            )
        if self.expand and (not self.ref or self.include or self.detail != "auto"):
            raise ValueError("Use expand with a ref and omit include and detail")
        if self.queries:
            if self.cursor or self.delta_from:
                raise ValueError("Continue a single query with its cursor or receipt")
            if self.budget < 128 * len(self.queries) + BATCH_OVERHEAD:
                raise ValueError("Allow 128 per query plus 48 for batch framing")
        if self.literal and (
            not self.literal.strip() or "\n" in self.literal or "\r" in self.literal
        ):
            raise ValueError("Literal lookup accepts a single line")
        if self.at and not re.fullmatch(r".+:[1-9]\d{0,8}", self.at):
            raise ValueError(
                "Use a relative path and a one-based line, e.g. src/file.py:12"
            )
        if self.untracked and self.diff != "worktree":
            raise ValueError("Untracked files require a worktree diff")
        if self.diff:
            self.task = "review"
        if self.include:
            self.include = list(dict.fromkeys(self.include))
        return self


# A conservative, vocabulary-free output estimate including UTF-8 and framing.
MAX_BYTES = 65536


def estimate(text: str) -> int:
    return (len(text.encode("utf-8")) + 2) // 3


def safe_text(value: str) -> str:
    return "".join(
        char if char in "\n\t" or char.isprintable() else f"\\u{ord(char):04x}"
        for char in value
    )


def display_names(items: list[dict]) -> dict[str, str]:
    """Drop long, redundant directory prefixes only where paths disambiguate."""
    names = {}
    for item in items:
        if not (name := item.get("name")):
            continue
        folder = item["location"].rpartition("/")[0].replace("/", ".")
        if "." in folder:
            names[name] = name.removeprefix(folder + ".")
    all_names = {n for item in items for n in item.get("via", ())} | set(names)
    used = {}
    for name in all_names:
        short = names.get(name, name)
        if short in used:
            names.pop(used[short], None)
            names.pop(name, None)
        used[short] = name
    return names


@dataclass
class ContextResult:
    status: Status = "ok"
    items: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cursor: str | None = None
    receipt: str | None = None
    truncated: bool = False
    results: list["ContextResult"] = field(default_factory=list)
    budget_each: int | None = None

    def data(self) -> dict:
        if self.results:
            return {
                "status": self.status,
                "budget_each": self.budget_each,
                "results": [result.data() for result in self.results],
            }
        data = {"status": self.status, "items": self.items}
        for key in ("notes", "cursor", "receipt", "truncated"):
            if value := getattr(self, key):
                data[key] = value
        return data

    def render(self, as_json: bool = False) -> str:
        if as_json:
            data = self.data()
            data["estimated_tokens"] = 0
            while True:
                text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                count = estimate(text + "\n")
                if data["estimated_tokens"] == count:
                    return text
                data["estimated_tokens"] = count
        if self.results:
            lines = [f"Budget per query {self.budget_each}"]
            for i, result in enumerate(self.results, 1):
                lines.extend((f"Query {i}", result.render()))
            return "\n".join(lines)
        lines = []
        if self.status != "ok":
            lines.append(self.status)
        names = display_names(self.items)
        for item in self.items:
            location = item.get("location", "")
            role = item["group"]
            numbers = item.get("lines")
            if role == "literal" and numbers:
                location = (
                    location.rsplit(":", 1)[0] + ":" + ",".join(map(str, numbers))
                )
            if item.get("site") and role in ("caller", "reference"):
                location = item["site"]
            line = f"{role} {location}"
            if (name := item.get("name")) and name != location.rpartition(":")[0]:
                line += " " + names.get(name, name)
            if item.get("snapshot"):
                line = item["snapshot"] + " " + line
            if item.get("action"):
                line += " " + item["action"]
            if item.get("previous"):
                line += " from HEAD " + item["previous"]
            if item.get("site") and location != item["site"]:
                line += f" at {item['site']}"
            if item.get("confidence"):
                line += f" {item['confidence']}"
            detail = item["detail"]
            if item.get("source_complete"):
                detail += ", complete"
            if item.get("reduced"):
                detail += ", reduced"
            if item.get("unchanged"):
                detail += ", unchanged"
            if item.get("delta"):
                detail += ", new lines"
            if item.get("shared"):
                detail += ", see above"
            line += f" [{detail} {item['ref']}]"
            lines.append(line)
            if item.get("via"):
                lines.append("  " + " → ".join(names.get(n, n) for n in item["via"]))
            if item.get("source"):
                source = item["source"].split("\n")
                if (
                    not numbers
                    and item["detail"] in ("excerpt", "implementation")
                    and item.get("range")
                    and not item.get("action")
                ):
                    start, _, end = item["range"].rsplit(":", 1)[1].partition("-")
                    numbers = range(int(start), int(end or start) + 1)
                    # Paged implementations retain the newline joining two
                    # chunks. It does not cite the first line of the next page.
                    if len(source) > len(numbers) and source[-1] == "":
                        source.pop()
                if numbers:
                    lines.extend(
                        f"{number} {text}"
                        for number, text in zip(numbers, source, strict=True)
                    )
                    continue
                if item.get("range") and item["range"] != location:
                    lines.append("  " + item["range"])
                lines.append(item["source"])
        lines.extend(self.notes)
        if self.truncated:
            lines.append("Traversal capped")
        if self.cursor:
            lines.append("cursor " + self.cursor)
        if self.receipt:
            lines.append("receipt " + self.receipt)
        return "\n".join(lines)

    def fits(self, budget: int, as_json: bool = False) -> bool:
        text = self.render(as_json) + "\n"
        return len(text.encode()) <= MAX_BYTES and estimate(text) <= budget
