"""Choose a first lookup. This policy never sees repository contents or runs a tool."""

import re
from dataclasses import dataclass

# Match requests for evidence, not isolated keywords like "test" or "call".
NATIVE = re.compile(
    r"\b(?:(?:use|with|via|only)\s+(?:only\s+)?(?:rg|ripgrep|grep|native (?:tools?|search))"
    r"|(?:without(?: using)?|avoid|skip|no|never use|do not use|don't use)\s+(?:the\s+)?(?:firelens|mcp)"
    r"|(?:native|grep|rg|ripgrep)[ -]only|(?:exact|literal) (?:text|spelling|identifier|string)"
    r"|(?:all|every) (?:occurrences?|matches)|(?:grep|ripgrep) for)\b"
)
LOCATION = re.compile(r"\b[\w./-]+\.[a-z0-9]{1,10}:\d+\b")
PATH = re.compile(
    r"\b(?:[\w.-]+/)+[\w.-]+|\b\w+\.(?:py|go|rs|tsx?|jsx?|rb|java|cpp|md)\b"
)
CALLERS = re.compile(
    r"\b(?:callers?|call sites?|(?:who|what|which \w+) (?:calls?|invokes?|uses?)"
    r"|where (?:is|are) .{1,80} (?:called|invoked|used|referenced))\b"
)
TESTS = re.compile(
    r"\b(?:(?:which|what|find|locate|show|cite|identify|where are) .{0,36}?\btests?"
    r"|tests? (?:for|that|cover|exercise)|test coverage|tested (?:by|in))\b"
)
TRACE = re.compile(
    r"\b(?:trace (?!logging|logs?|level|id)|stack trace|call (?:chain|graph|stack)|data flow|control flow|end.to.end"
    r"|across (?:\w+ )?(?:modules|files|services)|from .{1,60} through)\b"
)
IMPACT = re.compile(
    r"\b(?:what (?:would |will )?breaks? (?:if|when)|blast radius|downstream (?:impact|dependencies)"
    r"|(?:affected|dependent) (?:files|modules|tests|symbols)|impact of|depends? on)\b"
)
EXPLAIN = re.compile(
    r"\b(?:how (?:do|does|is|are)|explain|walk (?:me )?through|understand|how .{1,64} works?)\b"
)
CODE = re.compile(
    r"\b(?:code(?:base)?|project|repo(?:sitory)?|implementation|function|module|method"
    r"|handler|pipeline|retrieval|request|middleware|database|endpoint|service|cache|config)\b"
    r"|\b\w+_\w+\b|\b\w+\(\)"
)


@dataclass(frozen=True)
class Decision:
    route: str
    intent: str
    confidence: str = "high"
    task: str | None = None
    include: tuple[str, ...] = ()

    def data(self) -> dict:
        result = dict(route=self.route, intent=self.intent, confidence=self.confidence)
        if self.task:
            strategy = {"task": self.task, "budget": 1600}
            if self.include:
                strategy["include"] = list(self.include)
            result["strategy"] = strategy
        return result


def decide(
    prompt: str, *, indexed: bool | None = None, available: bool = True
) -> Decision:
    """Use strong structural signals even on a cold index. Defer weak guesses."""
    text = " ".join(prompt.lower().replace("’", "'").split())
    if NATIVE.search(text):
        return Decision("native", "exact_or_preference")
    if not available:
        return Decision("native", "unavailable")
    if re.search(
        r"\b(?:review|inspect|explain|check)\b.{0,45}\b(?:staged|unstaged|diff|worktree)\b",
        text,
    ):
        return Decision("firelens", "changes", task="review")
    callers = CALLERS.search(text)
    tests = TESTS.search(text)
    trace = TRACE.search(text)
    explain = EXPLAIN.search(text)
    if IMPACT.search(text):
        return Decision("hybrid", "impact", task="refactor")
    if (trace or callers) and (LOCATION.search(text) or "stack trace" in text):
        return Decision("hybrid", "trace", task="debug")
    if explain and (tests or callers) and not trace:
        return Decision("firelens", "behavior", task="understand")
    if tests:
        return Decision(
            "firelens",
            "tests",
            task="locate",
            include=("definition", "callers", "tests"),
        )
    if callers:
        return Decision(
            "firelens", "callers", task="locate", include=("definition", "callers")
        )
    if re.search(r"\b(?:callees?|what does .{1,60} call)\b", text):
        return Decision(
            "firelens", "callees", task="locate", include=("definition", "callees")
        )
    if trace:
        return Decision("hybrid", "flow", task="understand")
    if LOCATION.search(text) or PATH.search(text):
        return Decision("native", "local")
    if explain and CODE.search(text):
        if indexed is False:
            return Decision("defer", "cold_index", "low")
        return Decision("firelens", "behavior", "medium", task="understand")
    return Decision("defer", "unclear", "low")
