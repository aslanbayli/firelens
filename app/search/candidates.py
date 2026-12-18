"""Shared, deterministic anchor selection. Weak matches never seed traversal."""

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.config import Settings
from app.indexing.graph_provider import Declaration, declaration_id
from app.search.fuzzy import fuzzy_score
from app.search.limits import MAX_FUZZY_QUERY_CHARS
from app.storage.database import IndexReader


def block(reader: IndexReader, path: str, first: int, last: int) -> Declaration:
    language, lines = reader.file_info(path)
    end = min(last, lines)
    key = declaration_id(path, language, "block", f"{first}:{end}")
    return Declaration(key, "", path, language, "block", path, path, first, end)


def lexical(
    reader: IndexReader, query: str, path: str | None, limit: int
) -> list[Declaration]:
    return [node for node, _ in lexical_hits(reader, query, path, limit)]


def lexical_hits(
    reader: IndexReader,
    query: str,
    path: str | None,
    limit: int,
    *,
    distinct_files=False,
) -> list[tuple[Declaration, int]]:
    """Preserve the actual matching line even inside a long declaration."""
    candidates = {}
    paths = set()
    for hit in reader.text(query, path, limit * 3):
        if distinct_files and hit.path in paths:
            continue
        node = reader.at(hit.path, hit.line)
        if node is None:
            node = block(reader, hit.path, hit.start, hit.end)
        candidates.setdefault(node.id, (node, hit.line))
        paths.add(hit.path)
        if len(candidates) >= limit:
            break
    return list(candidates.values())


def fuzzy(
    reader: IndexReader,
    query: str,
    path: str | None,
    settings: Settings,
    limit: int,
    cancel: CancellationCallback | None,
) -> list[Declaration]:
    if len(query) > MAX_FUZZY_QUERY_CHARS:
        return []
    ranked = []
    for node in reader.similar(query, path, settings.max_fuzzy_candidates):
        raise_if_cancelled(cancel)
        score = fuzzy_score(query, node.name, settings.fuzzy_threshold)
        if score >= settings.fuzzy_threshold:
            ranked.append((score, node))
    ranked.sort(key=lambda pair: (-pair[0], pair[1].path, pair[1].start, pair[1].id))
    return [node for _, node in ranked[:limit]]
