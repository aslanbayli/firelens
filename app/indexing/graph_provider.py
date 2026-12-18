"""Repository graph contract. All positions refer to the supplied immutable bytes."""

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Literal, Protocol

from app.core.cancellation import CancellationCallback

type Sources = Mapping[str, bytes]
type Confidence = Literal["explicit", "inferred"]
type Direction = Literal["incoming", "outgoing"]


class ProviderError(RuntimeError):
    """A structural provider could not produce a trustworthy batch."""


@dataclass(frozen=True, slots=True)
class Declaration:
    id: str
    provider_id: str
    path: str
    language: str
    kind: str
    name: str
    qualified_name: str
    start: int
    end: int | None
    is_test: bool = False
    start_byte: int | None = None
    end_byte: int | None = None
    signature_end: int | None = None

    @property
    def location(self) -> str:
        suffix = f"-{self.end}" if self.end and self.end != self.start else ""
        return f"{self.path}:{self.start}{suffix}"


@dataclass(frozen=True, slots=True)
class Relationship:
    source: str
    target: str
    kind: str
    line: int | None
    confidence: Confidence
    original_kind: str
    provenance: str
    classification: str


@dataclass(frozen=True, slots=True)
class Unresolved:
    source: str
    kind: str
    line: int | None
    reference: str
    reason: str


@dataclass(slots=True)
class GraphBatch:
    provider: str
    nodes: list[Declaration] = field(default_factory=list)
    edges: list[Relationship] = field(default_factory=list)
    unresolved: list[Unresolved] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)
    capabilities: dict[str, str] = field(default_factory=dict)
    file_issues: dict[str, str] = field(default_factory=dict)
    fragments: dict[str, bytes] = field(default_factory=dict, repr=False)
    cache_hits: int = 0

    def issue(self, path: str, message: str) -> None:
        self.file_issues[path] = message
        self.diagnostics.append(f"{path}: {message}")


class GraphProvider(Protocol):
    """Rebuild structural links as one batch so cross-file facts resolve together."""

    name: str

    def can_reuse(self, previous: dict[str, str], current: dict[str, str]) -> bool: ...

    def extract(
        self,
        sources: Sources,
        cancel: CancellationCallback | None = None,
        *,
        fragments: dict[str, bytes] | None = None,
    ) -> GraphBatch: ...


def declaration_id(
    path: str, language: str, kind: str, qualified: str, ordinal: int = 0
) -> str:
    identity = "\0".join((path, language, kind, qualified, str(ordinal)))
    return hashlib.sha256(identity.encode()).hexdigest()[:32]


def module_name(path: str) -> str:
    name = PurePosixPath(path).with_suffix("").as_posix().replace("/", ".")
    return name.removesuffix(".__init__")


def test_path(path: str) -> bool:
    stem = PurePosixPath(path).stem
    in_test = bool(re.search(r"(^|/)(tests?|spec|__tests__)/", path, re.I))
    test_file = bool(re.search(r"(^test_|[._](test|spec)s?$|Tests?$)", stem))
    return in_test or test_file


def test_declaration(path: str, name: str) -> bool:
    return test_path(path) and bool(
        re.match(r"^(test|Test|it$|describe$|spec)", name) or name.endswith("Test")
    )
