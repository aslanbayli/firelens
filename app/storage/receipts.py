"""Small, private, expiring receipts. No source text or user prompts are stored."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

TTL_SECONDS = 30 * 60
MAX_COUNT = 256
MAX_ANCESTRY = 8
MAX_ITEMS = 100


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Coverage:
    identity: str
    body: str
    relationship: str
    detail: str
    first: int
    last: int
    content: str
    # Relative offsets for a sparse excerpt. Older, contiguous receipts omit it.
    lines: list[int] | None = None


class ReceiptStore:
    def __init__(self, data_dir: Path, *, ttl=TTL_SECONDS, capacity=MAX_COUNT):
        self.path = data_dir / "receipts-v1" / "local.db"
        self.ttl = ttl
        self.capacity = capacity

    @contextmanager
    def _connection(self):
        parent = self.path.parent
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        status = parent.lstat()
        if (
            parent.resolve() != parent.absolute()
            or status.st_uid != os.getuid()
            or stat.S_IMODE(status.st_mode) & 0o077
        ):
            raise OSError("Receipt directory must be private")
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        status = self.path.lstat()
        if (
            not stat.S_ISREG(status.st_mode)
            or status.st_nlink != 1
            or status.st_uid != os.getuid()
            or stat.S_IMODE(status.st_mode) & 0o077
        ):
            raise OSError("Receipt store must be a private regular file")
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                key TEXT PRIMARY KEY, scope TEXT NOT NULL, parent TEXT,
                last_used REAL NOT NULL, entries TEXT NOT NULL
            )""")
            yield db

    def lookup(
        self, scope: str, token: str | None
    ) -> tuple[str | None, list[Coverage]]:
        if (
            not token
            or not re.fullmatch(r"[A-Za-z0-9_-]{24}", token)
            or not self.path.is_file()
        ):
            return None, []
        key = fingerprint(token)
        now = time.time()
        with self._connection() as db:
            db.execute("DELETE FROM receipts WHERE last_used<=?", (now - self.ttl,))
            entries = []
            parent = None
            for _ in range(MAX_ANCESTRY):
                row = db.execute(
                    "SELECT parent,entries FROM receipts WHERE key=? AND scope=?",
                    (key, scope),
                ).fetchone()
                if not row:
                    break
                if parent is None:
                    parent = key
                db.execute(
                    "UPDATE receipts SET last_used=? WHERE key=? AND scope=?",
                    (now, key, scope),
                )
                entries.extend(Coverage(**item) for item in json.loads(row[1]))
                key = row[0]
                if key is None:
                    break
        return parent, entries

    def issue(
        self, scope: str, token: str, parent: str | None, entries: list[Coverage]
    ) -> None:
        now = time.time()
        data = json.dumps(
            [asdict(item) for item in entries[:MAX_ITEMS]], separators=(",", ":")
        )
        with self._connection() as db:
            db.execute("DELETE FROM receipts WHERE last_used<=?", (now - self.ttl,))
            db.execute(
                "INSERT INTO receipts VALUES(?,?,?,?,?)",
                (fingerprint(token), scope, parent, now, data),
            )
            db.execute(
                """DELETE FROM receipts WHERE key IN (
                SELECT key FROM receipts ORDER BY last_used DESC, rowid DESC LIMIT -1 OFFSET ?
            )""",
                (self.capacity,),
            )

    def clear(self):
        if self.path.exists():
            with self._connection() as db:
                db.execute("DELETE FROM receipts")
