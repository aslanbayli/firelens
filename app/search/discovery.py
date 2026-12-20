"""Rank multi-word questions before applying source diversity or detail budgets."""

import re
from dataclasses import dataclass, replace
from itertools import islice, pairwise

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.context import ContextRequest
from app.indexing.blocks import CAMEL_BOUNDARY, components, name_parts, terms
from app.indexing.graph_provider import Declaration, test_path
from app.indexing.languages import TEXT_ONLY, language_for
from app.search.candidates import block
from app.search.evidence import Evidence, Selection, Traversal
from app.storage.database import IndexReader

STOP = frozenset(
    "a an and are as at be by can code do does during for from function how i in is it of on "
    "or our please that the this to use we what when where which with work works".split()
)
GUIDE_WORDS = {"admin", "documentation", "docs", "guide", "settings", "tutorial", "ui"}
ASSIGNMENT = re.compile(
    r"^\s*(?:(?:const|let|var|final|static|public|private)\s+)*([\w$]+)\s*(?::[^=]+)?=(?!=)"
)
NAME_LIMIT = 64


def code_identifier(text: str) -> bool:
    return text.isidentifier() and (
        "_" in text or text.isupper() or bool(CAMEL_BOUNDARY.search(text))
    )


def variants(word: str) -> tuple[str, ...]:
    """Expand the query only. Keep the original spelling in every lookup."""
    if len(word) >= 5 and word.endswith("ies"):
        return word, word[:-3] + "y"
    if len(word) >= 5 and word.endswith("s") and not word.endswith("ss"):
        return word, word[:-1]
    for ending in ("ing", "ed"):
        if len(word) >= len(ending) + 4 and word.endswith(ending):
            stem = word[: -len(ending)]
            return word, stem, stem + "e"
    return (word,)


@dataclass(frozen=True)
class Keywords:
    """Preserve whole spellings for a list of terms without a clear subject."""

    words: tuple[str, ...]
    pairs: frozenset[tuple[str, str]]

    @classmethod
    def from_query(cls, query, identifiers):
        # BM25 can use intact camel-case terms. For snake case FTS splits on
        # underscores, so also check for neighboring components in source.
        words = tuple(word for word in terms(query) if word not in STOP)
        pairs = frozenset(
            pair
            for identifier in identifiers
            for pair in pairwise(components(identifier))
        )
        return cls(words, pairs)


@dataclass(frozen=True)
class NameHit:
    node: Declaration
    matched: int
    covered: int
    actions: int
    adjacent: int

    @property
    def rank(self):
        return self.matched, self.covered, self.actions, self.adjacent


def rank_names(reader, concepts, path):
    hits = []
    for node in reader.matching_names(concepts, path, NAME_LIMIT):
        parts = name_parts(node.name)
        folder = set(name_parts(node.path))
        positions = []
        covered = 0
        for forms in concepts:
            found = next((parts.index(word) for word in forms if word in parts), None)
            positions.append(found)
            if found is not None or folder.intersection(forms):
                covered += 1
        matched = len({pos for pos in positions if pos is not None})
        adjacent = sum(
            left is not None and right == left + 1
            for left, right in zip(positions, positions[1:])
        )
        actions = sum(
            pos is not None and forms[0].endswith(("ed", "ing"))
            for pos, forms in zip(positions, concepts)
        )
        hits.append(NameHit(node, matched, covered, actions, adjacent))
    return sorted(hits, key=lambda hit: hit.rank, reverse=True)


def unique_anchor(reader, names, count):
    """Require two name parts, half the query covered and an unambiguous leader."""
    if len(names) == NAME_LIMIT:
        return None  # Could be tied with a declaration beyond the shortlist.
    production = [
        hit for hit in names if not test_path(hit.node.path) and not hit.node.is_test
    ]
    if not production:
        return None
    best = production[0]
    if best.matched < 2 or best.covered < (count + 1) // 2:
        return None
    if len(production) > 1 and best.rank == production[1].rank:
        return None
    node = best.node
    if reader.file_issue(node.path):
        return None
    if reader.exact(node.qualified_name, node.path, 2) != [node]:
        return None
    return node


@dataclass(frozen=True)
class Passage:
    path: str
    start: int
    end: int
    line: int
    matches: int
    coverage: int
    assignment: bool
    guide_terms: int
    document: bool

    def evidence(self, reader, prefer_tests=False):
        if not self.matches:
            node = reader.module(self.path) or block(reader, self.path, 1, 1)
            return Evidence(node, "match", "path match", anchor_only=True)
        node = reader.at(self.path, self.line) or block(
            reader, self.path, self.start, self.end
        )
        label = (
            "test path heuristic"
            if prefer_tests and test_path(self.path)
            else "candidate"
        )
        return Evidence(node, "match", label, focus=self.line)


def passages(reader, concepts, path, guides, prefer_tests, cancel, keywords=None):
    lookup = {word: i for i, forms in enumerate(concepts) for word in forms}
    results = []
    words = keywords.words if keywords else tuple(lookup)
    # Accept whole identifiers or neighboring name components in another
    # naming style. Unrelated parts in different files are insufficient.
    pairs = keywords.pairs if keywords else frozenset()
    supported = not pairs
    for name, start, end, content in reader.matching_blocks(
        words, path, 64, term_weight=3 if keywords else 1
    ):
        raise_if_cancelled(cancel)
        parts = tuple(islice(components(name), 32))
        if not supported:
            supported = not pairs.isdisjoint(pairwise(parts))
        path_terms = {lookup[t] for t in parts if t in lookup}
        best = (0, len(path_terms), False, 0)
        focus = start
        for line, value in enumerate(content.split("\n"), start):
            parts = tuple(islice(components(value), 128))
            if not supported:
                supported = not pairs.isdisjoint(pairwise(parts))
            found = {lookup[t] for t in parts if t in lookup}
            if not found:
                continue
            assignment = ASSIGNMENT.match(value)
            assigns = bool(
                assignment and sum(t in lookup for t in name_parts(assignment[1])) >= 2
            )
            guide_terms = sum(concepts[i][0] in GUIDE_WORDS for i in found)
            score = (len(found), len(found | path_terms), assigns, guide_terms)
            if score > best:
                best, focus = score, line
        if best[0] or (keywords and len(path_terms) >= 2):
            results.append(
                Passage(
                    name,
                    start,
                    end,
                    focus,
                    *best,
                    language_for(name) in TEXT_ONLY,
                )
            )
    if not supported:
        return []
    if keywords:
        # For keyword lists, keep BM25's weighting of rare identifiers.
        body_paths = {hit.path for hit in results if hit.matches and hit.coverage >= 2}
        results = [hit for hit in results if hit.matches or hit.path not in body_paths]
        if prefer_tests:
            results.sort(key=lambda hit: not test_path(hit.path))
        return results
    # On natural questions let line evidence break ties before BM25.
    results.sort(
        key=lambda hit: (
            prefer_tests and test_path(hit.path),
            guides and hit.document,
            hit.matches,
            hit.guide_terms,
            hit.coverage,
            hit.assignment,
        ),
        reverse=True,
    )
    return results


def call_setting(reader, selection, cancel) -> Evidence | None:
    """Find a plausible assignment for a compound field passed at a call site."""
    caller = next(
        (e for e in selection.entries if e.role == "caller" and e.focus), None
    )
    if not caller or not reader.metadata["fts5"]:
        return None
    source = reader.source(caller.node.path).split(b"\n")
    if not 1 <= caller.focus <= len(source):
        return None
    line = source[caller.focus - 1].decode("utf-8", "replace")
    arguments = line.partition("(")[2]
    fields = [
        n for n in re.findall(r"\.(\w{1,128})\b", arguments) if len(name_parts(n)) > 1
    ][:3]
    if not fields:
        return None
    # Text search cannot establish the type of the receiver. Show at most
    # one candidate, and abstain if the shortlist has competing assignments.
    found = None
    for name, start, end, content in reader.matching_blocks(tuple(fields), None, 12):
        raise_if_cancelled(cancel)
        if test_path(name) or language_for(name) in TEXT_ONLY:
            continue
        for number, value in enumerate(content.split("\n"), start):
            if (match := ASSIGNMENT.match(value)) and match[1] in fields:
                if found:
                    return None
                node = reader.at(name, number) or block(reader, name, start, end)
                found = Evidence(node, "match", "candidate", focus=number)
    return found


def discover(
    reader: IndexReader,
    request: ContextRequest,
    path: str | None,
    cancel: CancellationCallback | None,
) -> Selection | None:
    """Return None for single-term and path lookups handled by the ordinary resolver."""
    parts = name_parts(request.query)
    words = [w for w in parts if w not in STOP]
    if (
        len(words) < 2
        or "/" in request.query
        or ("." in request.query and " " not in request.query)
    ):
        return None
    concepts = [variants(word) for word in words]
    guides = bool(GUIDE_WORDS.intersection(words))
    prefer_tests = request.task == "test" and not request.include
    names = rank_names(reader, concepts, path)
    identifiers = {
        word for word in re.findall(r"\w+", request.query) if code_identifier(word)
    }
    # Multiple explicit names can denote competing declarations. Never infer
    # a graph root just because one of them has more component words.
    multiple = len(identifiers) > 1
    anchor = None if guides or multiple else unique_anchor(reader, names, len(words))
    keywords = None
    keyword_list = len(words) >= 4 and len(parts) == len(words)
    if not anchor and not guides and (multiple or keyword_list):
        keywords = Keywords.from_query(request.query, identifiers)
    hits = passages(reader, concepts, path, guides, prefer_tests, cancel, keywords)
    fields = [hit for hit in hits if hit.assignment and not test_path(hit.path)]
    if (
        fields
        and fields[0].matches == len(words)
        and names
        and names[0].matched < len(words)
    ):
        anchor = None
    selection = Selection([])
    if anchor:
        selection = Traversal(reader, cancel).select(anchor, request)
        # The declaration is real. Its relevance to the question is inferred.
        selection.entries[0] = replace(selection.entries[0], confidence="name match")
        if request.include:
            return selection
    seen = {entry.node.id for entry in selection.entries}
    candidates = [
        Evidence(hit.node, "match", "name match")
        for hit in names
        if not hit.node.is_test and (not multiple or hit.node.name in identifiers)
    ]
    extras = []
    if anchor:
        # Add only complementary evidence, never a long tail of one-word mentions.
        docs = [hit for hit in hits if hit.document and hit.matches >= 2]
        setting = call_setting(reader, selection, cancel)
        if setting:
            extras.append(setting)
        elif fields:
            extras.append(fields[0].evidence(reader))
        extras.extend(hit.evidence(reader) for hit in docs[:1])
        extras.extend(candidates[:3])
    else:
        if not guides and not prefer_tests and not keywords:
            if fields and fields[0].matches == len(words):
                extras.append(fields[0].evidence(reader))
            extras.extend(candidates[:3])
        for hit in hits:
            if hit.coverage < 2 or (guides and not hit.document and hit.matches < 2):
                continue
            extras.append(hit.evidence(reader, prefer_tests))
        if prefer_tests or guides or keywords:
            extras.extend(candidates[:3])
    # Prefer a second file for repetitive text without losing distinct declarations.
    single_file = path and reader.file_info(path)
    limit = 12 if keywords else 6
    if guides:
        limit = 3
    text_paths = set()
    for item in extras:
        if len(seen) >= limit:
            break
        if item.node.id in seen:
            continue
        if item.node.kind == "block" or (
            keywords and item.node.name not in identifiers
        ):
            if item.node.path in text_paths and not single_file:
                continue
            text_paths.add(item.node.path)
        seen.add(item.node.id)
        selection.entries.append(item)
    return selection
