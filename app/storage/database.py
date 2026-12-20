"""Format 5. One independently replaceable database per canonical worktree."""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import tempfile
import time
import zlib
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.indexing.blocks import lexical_blocks, name_parts, terms
from app.indexing.graph_provider import Declaration, Direction, GraphBatch, Relationship
from app.indexing.graphify_cache import MAX_CACHE, MAX_ENTRY
from app.indexing.languages import language_for
from app.indexing.snapshot import Snapshot
from app.indexing.version import INDEX_FORMAT_VERSION as FORMAT
from app.storage.locking import exclusive_database_lock, shared_database_lock

SCHEMA = """
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE files (
    path TEXT PRIMARY KEY, language TEXT NOT NULL, digest TEXT NOT NULL,
    content BLOB NOT NULL, lines INTEGER NOT NULL
);
CREATE TABLE file_issues (
    path TEXT PRIMARY KEY REFERENCES files(path), message TEXT NOT NULL
);
CREATE TABLE fragments (
    path TEXT PRIMARY KEY REFERENCES files(path), checksum BLOB NOT NULL, data BLOB NOT NULL
);
CREATE TABLE symbols (
    id TEXT PRIMARY KEY, provider_id TEXT NOT NULL,
    path TEXT NOT NULL REFERENCES files(path), language TEXT NOT NULL,
    kind TEXT NOT NULL, name TEXT NOT NULL, qualified_name TEXT NOT NULL,
    start INTEGER NOT NULL CHECK(start >= 1), end INTEGER CHECK(end >= start),
    is_test INTEGER NOT NULL, start_byte INTEGER, end_byte INTEGER, signature_end INTEGER
);
CREATE INDEX by_name ON symbols(name);
CREATE INDEX by_qualified_name ON symbols(qualified_name);
CREATE INDEX by_location ON symbols(path, start, end);
CREATE INDEX by_kind ON symbols(kind, path);
CREATE TABLE symbol_terms (
    term TEXT NOT NULL, symbol_id TEXT NOT NULL REFERENCES symbols(id),
    PRIMARY KEY(term, symbol_id)
) WITHOUT ROWID;
CREATE TABLE edges (
    source TEXT NOT NULL REFERENCES symbols(id), target TEXT NOT NULL REFERENCES symbols(id),
    kind TEXT NOT NULL, line INTEGER, confidence TEXT NOT NULL,
    original_kind TEXT NOT NULL, provenance TEXT NOT NULL, classification TEXT NOT NULL
);
CREATE INDEX outgoing ON edges(source, kind);
CREATE INDEX incoming ON edges(target, kind);
CREATE TABLE unresolved (
    source TEXT NOT NULL REFERENCES symbols(id), kind TEXT NOT NULL,
    line INTEGER, reference TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE INDEX by_source ON unresolved(source, kind);
"""
FTS = """CREATE VIRTUAL TABLE blocks USING fts5(
    path UNINDEXED, start UNINDEXED, end UNINDEXED, identifiers, content,
    tokenize='unicode61 remove_diacritics 0'
)"""
REQUIRED_METADATA = {
    "root",
    "format",
    "generation",
    "timestamp",
    "digest",
    "policy",
    "provider",
    "versions",
    "capabilities",
    "fts5",
    "diagnostics",
    "issue_count",
    "files",
    "symbols",
    "nodes",
    "edges",
    "unresolved",
    "blocks",
}
REQUIRED_TABLES = {
    "files",
    "file_issues",
    "symbols",
    "edges",
    "unresolved",
    "fragments",
}


def _fragment_checksum(path: str, digest: str, data: bytes) -> bytes:
    return hashlib.sha256(path.encode() + b"\0" + digest.encode() + data).digest()


def default_database_path(
    repository_root: str | Path, data_directory: str | Path | None = None
) -> Path:
    root = Path(repository_root).expanduser().resolve()
    readable = (
        re.sub(r"[^A-Za-z0-9_.-]+", "-", root.name).strip("-")[:64] or "repository"
    )
    key = hashlib.sha256(str(root).encode()).hexdigest()[:12]
    return (
        Path(data_directory or "data/indexes")
        / f"v{FORMAT}"
        / f"{readable}-{key}"
        / "firelens.db"
    )


def _scope(path: str | None, column: str = "path") -> tuple[str, list[str]]:
    if not path:
        return "", []
    return f" AND ({column}=? OR substr({column},1,?)=?)", [
        path,
        len(path) + 1,
        path + "/",
    ]


def _node(row: sqlite3.Row) -> Declaration:
    return Declaration(**dict(row))


@dataclass(frozen=True)
class Neighbor:
    node: Declaration
    edge: Relationship


@dataclass(frozen=True)
class TextHit:
    path: str
    start: int
    end: int
    line: int


class IndexReader:
    """Read one coherent generation. Adjacency is fetched only for selected nodes."""

    def __init__(self, connection: sqlite3.Connection):
        self._db = connection
        self.metadata = {
            row[0]: json.loads(row[1])
            for row in connection.execute("SELECT * FROM metadata")
        }
        if (
            self.metadata.get("format") != FORMAT
            or not REQUIRED_METADATA <= self.metadata.keys()
        ):
            raise ValueError(
                "Incompatible FireLens index. Rebuild with firelens index."
            )
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table'"
            )
        }
        if (
            not REQUIRED_TABLES <= tables
            or (self.metadata["fts5"] and "blocks" not in tables)
            or (self.metadata.get("symbol_terms") and "symbol_terms" not in tables)
        ):
            raise ValueError("Incomplete FireLens index. Rebuild with firelens index.")
        if self.metadata["fts5"] and not self._can_read_fts():
            # A cache can outlive the Python installation that built it.
            self.metadata["fts5"] = False
            self.metadata["blocks"] = 0

    def _can_read_fts(self) -> bool:
        try:
            self._db.execute("SELECT path FROM blocks LIMIT 0")
        except sqlite3.OperationalError as exc:
            if "no such module: fts5" in str(exc).lower():
                return False
            raise
        return True

    def visualization(self) -> dict[str, list[dict]]:
        """Export graph metadata only, without cached file contents."""
        nodes = self._db.execute(
            "SELECT id, qualified_name AS name, kind, path, start, end "
            "FROM symbols ORDER BY path, start, id"
        )
        edges = self._db.execute(
            "SELECT source, target, kind, line, confidence FROM edges "
            "ORDER BY source, line, kind, target"
        )
        return {
            "nodes": [dict(row) for row in nodes],
            "edges": [dict(row) for row in edges],
        }

    def manifest(self) -> dict[str, str]:
        return dict(self._db.execute("SELECT path,digest FROM files"))

    def reusable_fragments(
        self, manifest: dict[str, str], cancel: CancellationCallback | None = None
    ) -> dict[str, bytes]:
        """Only deliver bounded, intact entries for current authorized bytes."""
        rows = self._db.execute(
            "SELECT path,checksum,data FROM fragments WHERE length(data)<=? ORDER BY path",
            (MAX_ENTRY,),
        )
        fragments = {}
        total = 0
        for path, checksum, data in rows:
            raise_if_cancelled(cancel)
            if path not in manifest or not isinstance(data, bytes):
                continue
            if checksum != _fragment_checksum(path, manifest[path], data):
                continue
            try:
                decoder = zlib.decompressobj()
                row = decoder.decompress(data, MAX_ENTRY + 1)
            except zlib.error:
                continue
            if not decoder.eof or len(row) > MAX_ENTRY:
                continue
            total += len(row)
            if total > MAX_CACHE:
                break
            fragments[path] = row
        return fragments

    def audit_digests(self) -> dict[str, str]:
        """Compare logical content across builds, ignoring row IDs and timestamps."""
        queries = {
            "files": "SELECT path,language,digest,lines FROM files ORDER BY path",
            "file_issues": "SELECT path,message FROM file_issues ORDER BY path",
            "symbols": """SELECT id,path,language,kind,name,qualified_name,start,end,is_test,
                            start_byte,end_byte,signature_end FROM symbols ORDER BY id""",
            "edges": "SELECT * FROM edges ORDER BY 1,2,3,4,5,6,7,8",
            "unresolved": "SELECT * FROM unresolved ORDER BY 1,2,3,4,5",
        }
        if self.metadata.get("symbol_terms"):
            queries["symbol_terms"] = "SELECT * FROM symbol_terms ORDER BY 1,2"
        if self.metadata["fts5"]:
            queries["blocks"] = "SELECT * FROM blocks ORDER BY path,start,end"
        result = {}
        for name, query in queries.items():
            digest = hashlib.sha256()
            for row in self._db.execute(query):
                digest.update(
                    json.dumps(tuple(row), separators=(",", ":")).encode() + b"\n"
                )
            result[name] = digest.hexdigest()
        return result

    def source(self, path: str) -> bytes | None:
        row = self._db.execute(
            "SELECT content FROM files WHERE path=?", (path,)
        ).fetchone()
        return row[0] if row else None

    def occurrences(
        self,
        text: str,
        path: str | None,
        limit: int,
        cancel: CancellationCallback | None,
    ) -> list[tuple[str, int]]:
        """Return matching lines from the authorized generation, independent of FTS."""
        scope, args = _scope(path)
        word = (
            re.compile(r"(?<!\w)" + re.escape(text) + r"(?!\w)")
            if text.isidentifier()
            else None
        )
        rows = self._db.execute(
            f"SELECT path,content FROM files WHERE instr(content,?)>0 {scope} ORDER BY path",
            [text.encode(), *args],
        )
        hits = []
        for name, data in rows:
            raise_if_cancelled(cancel)
            for line, value in enumerate(
                data.decode("utf-8", "replace").split("\n"), 1
            ):
                if text in value and (word is None or word.search(value)):
                    hits.append((name, line))
                    if len(hits) == limit:
                        return hits
        return hits

    def file_digest(self, path: str) -> str:
        return self._db.execute(
            "SELECT digest FROM files WHERE path=?", (path,)
        ).fetchone()[0]

    def has_overloads(self, node: Declaration) -> bool:
        return (
            self._db.execute(
                "SELECT 1 FROM symbols WHERE qualified_name=? AND path=? AND id<>? LIMIT 1",
                (node.qualified_name, node.path, node.id),
            ).fetchone()
            is not None
        )

    def file_info(self, path: str) -> tuple[str, int] | None:
        row = self._db.execute(
            "SELECT language,lines FROM files WHERE path=?", (path,)
        ).fetchone()
        return (row[0], row[1]) if row else None

    def file_issue(self, path: str) -> str | None:
        row = self._db.execute(
            "SELECT message FROM file_issues WHERE path=?", (path,)
        ).fetchone()
        return row[0] if row else None

    def get(self, identity: str) -> Declaration | None:
        row = self._db.execute(
            "SELECT * FROM symbols WHERE id=?", (identity,)
        ).fetchone()
        return _node(row) if row else None

    def exact(
        self, name: str, path: str | None = None, limit: int = 21
    ) -> list[Declaration]:
        scope, args = _scope(path)
        # The basename index narrows suffix-qualified names such as Service.run.
        short = name.rsplit(".", 1)[-1]
        rows = self._db.execute(
            f"""SELECT * FROM symbols WHERE kind != 'file'
              AND (qualified_name=? OR (name=? AND (name=? OR substr(qualified_name,?)=?)))
              {scope}
              ORDER BY qualified_name=? DESC, path, start, id LIMIT ?""",
            [name, short, name, -len(name) - 1, "." + name, *args, name, limit],
        )
        matches = [_node(row) for row in rows]
        # An exact module-qualified identity takes precedence over a suffix
        # match in a nested package. Keep all genuine overloads available.
        if matches and matches[0].qualified_name == name:
            return [node for node in matches if node.qualified_name == name]
        return matches

    def at(self, path: str, line: int) -> Declaration | None:
        row = self._db.execute(
            """SELECT * FROM symbols WHERE path=? AND start<=? AND coalesce(end,start)>=?
               AND kind!='file' ORDER BY start DESC, coalesce(end,start), id LIMIT 1""",
            (path, line, line),
        ).fetchone()
        return _node(row) if row else None

    def declarations(
        self,
        path: str,
        start: int = 1,
        end: int = 2**31,
        limit: int = 101,
        *,
        public_only: bool = False,
    ) -> list[Declaration]:
        rows = self._db.execute(
            """SELECT * FROM symbols WHERE path=? AND start BETWEEN ? AND ? AND kind!='file'
               AND (?=0 OR substr(name, 1, 1)!='_')
               ORDER BY start, end DESC, id LIMIT ?""",
            (path, start, end, public_only, limit),
        )
        return [_node(row) for row in rows]

    def module(self, path: str) -> Declaration | None:
        row = self._db.execute(
            "SELECT * FROM symbols WHERE path=? AND kind='file' LIMIT 1", (path,)
        ).fetchone()
        return _node(row) if row else None

    def similar(self, query: str, path: str | None, limit: int) -> list[Declaration]:
        scope, args = _scope(path)
        rows = self._db.execute(
            f"""SELECT * FROM symbols WHERE kind!='file' AND length(name)<=512 {scope}
               ORDER BY lower(substr(name,1,2))=lower(?) DESC,
               abs(length(name)-?),path,start,id LIMIT ?""",
            [*args, query[:2], len(query), limit],
        )
        return [_node(row) for row in rows]

    def matching_names(
        self, concepts: list[tuple[str, ...]], path: str | None, limit: int
    ) -> list[Declaration]:
        """Lookup by name parts without reading every declaration or its source."""
        if len(concepts) < 2 or not self.metadata.get("symbol_terms"):
            return []
        variants = [(i, word) for i, forms in enumerate(concepts) for word in forms]
        values = ",".join("(?,?)" for _ in variants)
        scope, args = _scope(path, "s.path")
        rows = self._db.execute(
            f"""WITH words(id,term) AS (VALUES {values})
                SELECT s.* FROM words w
                JOIN symbol_terms t ON t.term=w.term
                JOIN symbols s ON s.id=t.symbol_id
                WHERE 1=1 {scope}
                GROUP BY s.id HAVING count(DISTINCT w.id)>=2 AND count(DISTINCT t.term)>=2
                ORDER BY count(DISTINCT w.id) DESC,s.is_test,length(s.name),s.path,s.start,s.id
                LIMIT ?""",
            [*(value for pair in variants for value in pair), *args, limit],
        )
        return [_node(row) for row in rows]

    def matching_blocks(
        self,
        words: tuple[str, ...],
        path: str | None,
        limit: int,
        *,
        term_weight: int = 1,
    ) -> Iterator[tuple[str, int, int, str]]:
        if not self.metadata["fts5"] or not words:
            return
        scope, args = _scope(path)
        match = " OR ".join('"' + word.replace('"', '""') + '"' for word in words)
        for row in self._db.execute(
            f"""SELECT path,start,end,content FROM blocks WHERE blocks MATCH ? {scope}
                ORDER BY bm25(blocks,0,0,0,?,1),path,start LIMIT ?""",
            [match, *args, term_weight, limit],
        ):
            yield tuple(row)

    def text(self, query: str, path: str | None, limit: int) -> list[TextHit]:
        scope, args = _scope(path)
        results = []
        if "/" in query or "." in query:
            rows = self._db.execute(
                f"""SELECT path,lines FROM files WHERE instr(path,?)>0 {scope}
                    ORDER BY path=? DESC, path LIMIT ?""",
                [query, *args, query, limit],
            )
            results.extend(TextHit(p, 1, end, 1) for p, end in rows)
        words = terms(query)
        for name, start, end, content in self.matching_blocks(
            words, path, limit - len(results), term_weight=3
        ):
            body = content.casefold().split("\n")
            best = max(range(len(body)), key=lambda i: sum(w in body[i] for w in words))
            results.append(TextHit(name, start, end, start + best))
        return results

    def neighbors(
        self,
        identity: str,
        kinds: tuple[str, ...],
        direction: Direction,
        limit: int,
        *,
        focus: int | None = None,
        balance_tests: bool = False,
    ) -> list[Neighbor]:
        base, other = (
            ("target", "source") if direction == "incoming" else ("source", "target")
        )
        placeholders = ",".join("?" for _ in kinds)
        # Rank before deduplication and LIMIT. A callee used several times can
        # have its most relevant call site near the end of a long function.
        nearest = "abs(line - ?)," if focus is not None else ""
        proximity = "abs(e.line - ?)," if focus is not None else ""
        point = [focus] if focus is not None else []
        # Avoid letting a directory full of callers hide every direct test, or
        # a directory full of tests hide every production caller.
        balance = ""
        if balance_tests:
            balance = """row_number() OVER (PARTITION BY n.is_test
                        ORDER BY e.confidence='explicit' DESC,n.path,n.start,n.id),"""
        rows = self._db.execute(
            f"""WITH ranked AS (
                    SELECT *, row_number() OVER (
                        PARTITION BY {other}
                        ORDER BY confidence='explicit' DESC,line IS NULL,{nearest}line,kind,original_kind
                    ) AS position
                    FROM edges WHERE {base}=? AND kind IN ({placeholders})
                )
                SELECT n.*, e.source, e.target, e.kind AS relation, e.line, e.confidence,
                       e.original_kind, e.provenance, e.classification
                FROM ranked e JOIN symbols n ON n.id=e.{other}
                WHERE e.position=1
                ORDER BY {balance}e.confidence='explicit' DESC,e.line IS NULL,
                         {proximity}n.path,n.start,n.id,e.line,e.kind LIMIT ?""",
            [*point, identity, *kinds, *point, limit],
        )
        return [
            Neighbor(Declaration(*row[:-8]), Relationship(*row[-8:])) for row in rows
        ]

    def unresolved_count(self, identity: str) -> int:
        return self._db.execute(
            "SELECT count(*) FROM unresolved WHERE source=? AND kind='calls'",
            (identity,),
        ).fetchone()[0]


class SQLiteIndexStore:
    """Write privately, verify the manifest and integrity, then atomically replace."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    def _validate_path(self) -> None:
        # Check before the lock helpers create files beside the index.
        if self.db_path.parent.resolve() != self.db_path.parent.absolute():
            raise OSError("Invalid index directory")
        try:
            status = self.db_path.lstat()
        except FileNotFoundError:
            return
        if (
            not stat.S_ISREG(status.st_mode)
            or status.st_nlink != 1
            or status.st_uid != os.getuid()
            or stat.S_IMODE(status.st_mode) & 0o077
        ):
            raise OSError("Index must be a private, owned regular file")

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        self._validate_path()
        if not self.db_path.is_file():
            raise FileNotFoundError("No index. Run firelens index first.")
        with closing(
            sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True)
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            yield db

    @contextmanager
    def reader(self, *, blocking: bool = False) -> Iterator[IndexReader]:
        self._validate_path()
        if not self.db_path.exists():
            raise FileNotFoundError("No index. Run firelens index first.")
        with (
            shared_database_lock(self.db_path, blocking=blocking),
            self.read_connection() as db,
        ):
            yield IndexReader(db)

    @contextmanager
    def removal_lock(self):
        self._validate_path()
        with exclusive_database_lock(self.db_path, blocking=False):
            self._validate_path()
            yield

    @contextmanager
    def writer(self, cancel: CancellationCallback | None = None):
        self._validate_path()
        self.db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._validate_path()
        with exclusive_database_lock(
            self.db_path, cancellation_check=lambda: raise_if_cancelled(cancel)
        ):
            yield

    def promote(
        self,
        root: Path,
        snapshot: Snapshot,
        batch: GraphBatch,
        policy: str,
        verify: Callable[[], str],
        cancel: CancellationCallback | None = None,
    ) -> dict:
        """The caller holds the writer lease through snapshot verification."""
        raise_if_cancelled(cancel)
        with tempfile.TemporaryDirectory(
            dir=self.db_path.parent, prefix=".build-"
        ) as temp:
            staged = Path(temp) / "new.db"
            staged.touch(mode=0o600)
            with closing(sqlite3.connect(staged)) as db:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA temp_store=MEMORY")
                db.set_progress_handler(lambda: int(bool(cancel and cancel())), 5000)
                try:
                    meta = self._write(db, root, snapshot, batch, policy, cancel)
                    db.commit()
                    self._verify(db, snapshot, batch)
                except sqlite3.OperationalError:
                    raise_if_cancelled(cancel)
                    raise
            if verify() != snapshot.digest:
                raise RuntimeError(
                    "Repository changed during indexing. Retry the request."
                )
            raise_if_cancelled(cancel)
            os.replace(staged, self.db_path)
        return meta

    def _write(self, db, root, snapshot, batch, policy, cancel):
        previous = {}
        fts = False
        if self.db_path.is_file():
            try:
                with self.read_connection() as old:
                    reader = IndexReader(old)
                    if (
                        reader.metadata["root"] == str(root)
                        and reader.metadata["fts5"]
                        and reader.metadata.get("symbol_terms")
                        and reader.metadata["policy"] == policy
                    ):
                        previous = reader.manifest()
                        old.backup(db)
                        fts = True
            except sqlite3.DatabaseError, KeyError, ValueError:
                # A corrupt cache is never authoritative. Only replace it if
                # the complete independent rebuild passes verification.
                previous = {}
        if fts:
            db.executescript(
                "DELETE FROM edges; DELETE FROM unresolved; DELETE FROM symbol_terms; DELETE FROM symbols;"
                "DELETE FROM file_issues; DELETE FROM fragments; DELETE FROM metadata;"
            )
        else:
            db.executescript(SCHEMA)
            try:
                db.execute(FTS)
                fts = True
            except sqlite3.OperationalError as exc:
                if "no such module:" not in str(exc).lower():
                    raise
        added, changed, deleted = snapshot.changes(previous)
        for path in changed + deleted:
            raise_if_cancelled(cancel)
            if fts:
                db.execute("DELETE FROM blocks WHERE path=?", (path,))
            db.execute("DELETE FROM files WHERE path=?", (path,))
        for path in added + changed:
            raise_if_cancelled(cancel)
            content = snapshot.sources[path]
            lines = max(1, content.count(b"\n") + int(not content.endswith(b"\n")))
            db.execute(
                "INSERT INTO files VALUES(?,?,?,?,?)",
                (path, language_for(path), snapshot.manifest[path], content, lines),
            )
            if fts:
                db.executemany(
                    "INSERT INTO blocks VALUES(?,?,?,?,?)",
                    (
                        (
                            path,
                            first,
                            last,
                            " ".join(terms(path + " " + text, 256)),
                            text,
                        )
                        for first, last, text in lexical_blocks(content)
                    ),
                )
        for path, row in batch.fragments.items():
            raise_if_cancelled(cancel)
            data = zlib.compress(row, level=1)
            checksum = _fragment_checksum(path, snapshot.manifest[path], data)
            db.execute("INSERT INTO fragments VALUES(?,?,?)", (path, checksum, data))
        db.executemany("INSERT INTO file_issues VALUES(?,?)", batch.file_issues.items())
        db.executemany(
            "INSERT INTO symbols VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            map(astuple, batch.nodes),
        )
        db.executemany(
            "INSERT INTO symbol_terms VALUES(?,?)",
            (
                (term, node.id)
                for node in batch.nodes
                if node.kind != "file"
                for term in name_parts(node.name)
            ),
        )
        db.executemany(
            "INSERT INTO edges VALUES(?,?,?,?,?,?,?,?)", map(astuple, batch.edges)
        )
        db.executemany(
            "INSERT INTO unresolved VALUES(?,?,?,?,?)", map(astuple, batch.unresolved)
        )
        meta = {
            "root": str(root),
            "format": FORMAT,
            "generation": secrets.token_hex(12),
            "timestamp": int(time.time()),
            "digest": snapshot.digest,
            "policy": policy,
            "provider": batch.provider,
            "cache_hits": batch.cache_hits,
            "versions": batch.versions,
            "capabilities": batch.capabilities,
            "fts5": fts,
            "diagnostics": batch.diagnostics[:20],
            "issue_count": len(batch.file_issues),
            "files": len(snapshot.sources),
            "symbols": sum(n.kind != "file" for n in batch.nodes),
            "symbol_terms": True,
            "nodes": len(batch.nodes),
            "edges": len(batch.edges),
            "unresolved": len(batch.unresolved),
            "blocks": db.execute("SELECT count(*) FROM blocks").fetchone()[0]
            if fts
            else 0,
        }
        db.executemany(
            "INSERT INTO metadata VALUES(?,?)",
            ((key, json.dumps(value)) for key, value in meta.items()),
        )
        return meta

    @staticmethod
    def _verify(db, snapshot, batch):
        if (
            db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise RuntimeError("Index integrity check failed")
        if dict(db.execute("SELECT path,digest FROM files")) != snapshot.manifest:
            raise RuntimeError("Index manifest mismatch")
        for table, records in (
            ("fragments", batch.fragments),
            ("file_issues", batch.file_issues),
            ("symbols", batch.nodes),
            ("edges", batch.edges),
            ("unresolved", batch.unresolved),
        ):
            if db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] != len(
                records
            ):
                raise RuntimeError("Index row count mismatch")
