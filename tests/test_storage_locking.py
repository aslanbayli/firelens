import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from app.storage import locking
from app.storage.locking import (
    DatabaseLockBusyError,
    database_lock_path,
    database_writer_intent_path,
    exclusive_database_lock,
    shared_database_lock,
)


class DatabaseLockTests(unittest.TestCase):
    def test_lock_file_is_adjacent_to_database(self) -> None:
        database_path = Path("indexes") / "repository" / "firelens.db"

        self.assertEqual(
            database_lock_path(database_path),
            Path("indexes") / "repository" / "firelens.db.lock",
        )
        self.assertEqual(
            database_writer_intent_path(database_path),
            Path("indexes") / "repository" / "firelens.db.lock.intent",
        )

    def test_nonblocking_shared_lock_reports_cross_process_writer(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "firelens.db"
            child = _start_exclusive_lock_holder(database_path)
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")

                with self.assertRaisesRegex(DatabaseLockBusyError, "Database is busy"):
                    with shared_database_lock(database_path, blocking=False):
                        self.fail("shared lock unexpectedly acquired")
            finally:
                child.communicate("release\n", timeout=10)

            with shared_database_lock(database_path, blocking=False):
                pass
            self.assertEqual(database_lock_path(database_path).read_bytes(), b"")
            self.assertEqual(
                database_writer_intent_path(database_path).read_bytes(),
                b"",
            )

    @unittest.skipUnless(os.name == "posix", "POSIX flock supports shared readers")
    def test_posix_shared_locks_can_coexist(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "firelens.db"
            child = _start_shared_lock_holder(database_path)
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                with shared_database_lock(database_path, blocking=False):
                    pass
            finally:
                child.communicate("release\n", timeout=10)

    def test_nonblocking_exclusive_lock_reports_an_active_reader(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "firelens.db"

            with shared_database_lock(database_path):
                with self.assertRaises(DatabaseLockBusyError):
                    with exclusive_database_lock(database_path, blocking=False):
                        self.fail("exclusive lock unexpectedly acquired")

    @unittest.skipUnless(os.name == "posix", "requires concurrent shared readers")
    def test_queued_writer_prevents_later_readers_from_barging(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "firelens.db"
            child = None
            try:
                with shared_database_lock(database_path):
                    child = _start_queued_exclusive_lock_holder(database_path)
                    self.assertEqual(child.stdout.readline().strip(), "waiting")
                    _wait_until_reader_is_blocked(database_path, child)

                    for _ in range(5):
                        with self.assertRaises(DatabaseLockBusyError):
                            with shared_database_lock(database_path, blocking=False):
                                self.fail("reader barged ahead of queued writer")

                stdout, stderr = child.communicate("release\n", timeout=10)
                self.assertEqual(child.returncode, 0, stderr)
                self.assertEqual(stdout.strip(), "locked")
            finally:
                _terminate_child(child)

    def test_process_exit_releases_writer_intent_and_database_locks(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "firelens.db"
            child = _start_exclusive_lock_holder(database_path)
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                child.kill()
                child.communicate(timeout=10)

                with shared_database_lock(database_path, blocking=False):
                    pass
            finally:
                _terminate_child(child)

    @unittest.skipUnless(os.name == "posix", "requires concurrent shared readers")
    def test_killing_a_queued_writer_reopens_reader_admission(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "firelens.db"
            child = None
            try:
                with shared_database_lock(database_path):
                    child = _start_queued_exclusive_lock_holder(database_path)
                    self.assertEqual(child.stdout.readline().strip(), "waiting")
                    _wait_until_reader_is_blocked(database_path, child)

                    child.kill()
                    child.communicate(timeout=10)

                    with shared_database_lock(database_path, blocking=False):
                        pass
            finally:
                _terminate_child(child)

    def test_lock_files_do_not_follow_a_symbolic_link(self) -> None:
        lock_path_functions = (database_lock_path, database_writer_intent_path)

        for lock_path_function in lock_path_functions:
            with self.subTest(lock_path_function=lock_path_function.__name__):
                with tempfile.TemporaryDirectory() as temp_dir:
                    root = Path(temp_dir)
                    database_path = root / "firelens.db"
                    external_file = root / "external"
                    external_file.write_bytes(b"")
                    try:
                        lock_path_function(database_path).symlink_to(external_file)
                    except OSError as error:
                        self.skipTest(f"Symbolic links are unavailable: {error}")

                    with self.assertRaises(OSError):
                        with exclusive_database_lock(database_path):
                            self.fail("symbolic-link lock unexpectedly acquired")

                    self.assertEqual(external_file.read_bytes(), b"")

    def test_verified_open_fallback_rejects_a_symbolic_link(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            external_file = root / "external"
            lock_path = root / "firelens.db.lock"
            external_file.write_bytes(b"")
            try:
                lock_path.symlink_to(external_file)
            except OSError as error:
                self.skipTest(f"Symbolic links are unavailable: {error}")

            with self.assertRaises(OSError):
                locking._open_verified_lock_file(lock_path)

            self.assertEqual(external_file.read_bytes(), b"")

    def test_lock_path_must_be_a_regular_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "firelens.db"
            database_lock_path(database_path).mkdir()

            with self.assertRaises(OSError):
                with exclusive_database_lock(database_path):
                    self.fail("directory lock path unexpectedly acquired")


def _start_exclusive_lock_holder(database_path: Path) -> subprocess.Popen[str]:
    script = """
import sys
from app.storage.locking import exclusive_database_lock

with exclusive_database_lock(sys.argv[1]):
    print("locked", flush=True)
    input()
"""
    return subprocess.Popen(
        [sys.executable, "-c", script, str(database_path)],
        cwd=Path(__file__).resolve().parents[1],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _start_shared_lock_holder(database_path: Path) -> subprocess.Popen[str]:
    script = """
import sys
from app.storage.locking import shared_database_lock

with shared_database_lock(sys.argv[1]):
    print("locked", flush=True)
    input()
"""
    return subprocess.Popen(
        [sys.executable, "-c", script, str(database_path)],
        cwd=Path(__file__).resolve().parents[1],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _start_queued_exclusive_lock_holder(
    database_path: Path,
) -> subprocess.Popen[str]:
    script = """
import sys
from app.storage.locking import exclusive_database_lock

print("waiting", flush=True)
with exclusive_database_lock(sys.argv[1]):
    print("locked", flush=True)
    input()
"""
    return subprocess.Popen(
        [sys.executable, "-c", script, str(database_path)],
        cwd=Path(__file__).resolve().parents[1],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_until_reader_is_blocked(
    database_path: Path,
    writer: subprocess.Popen[str],
) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if writer.poll() is not None:
            _, stderr = writer.communicate()
            raise AssertionError(f"queued writer exited unexpectedly: {stderr}")
        try:
            with shared_database_lock(database_path, blocking=False):
                pass
        except DatabaseLockBusyError:
            return
        time.sleep(0.01)
    raise AssertionError("queued writer did not close reader admission")


def _terminate_child(child: subprocess.Popen[str] | None) -> None:
    if child is None or child.poll() is not None:
        return
    child.terminate()
    try:
        child.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate(timeout=10)
