from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from peach.repository import LedgerDatabase, READ_POOL_MAX
from support.ledger import fresh_ledger


def _insert_video(con: sqlite3.Connection, asset_id: int, code: str) -> None:
    con.execute(
        "INSERT INTO asset(id,location,path,name,medium,code,first_seen) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            asset_id,
            "local",
            f"R:\\media\\{code}.mp4",
            f"{code}.mp4",
            "video",
            code,
            "2026-01-20T00:00:00Z",
        ),
    )


class SqliteReadConnectionPoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.db_path = fresh_ledger(self.root)

    def test_read_connection_reuses_pooled_connection_and_configures_pragmas(self):
        db = LedgerDatabase(self.db_path)
        self.addCleanup(db.close)
        opened: list[bool] = []
        real_connect = db.connect

        def spy(*args, **kwargs):
            opened.append(kwargs.get("write", False))
            return real_connect(*args, **kwargs)

        with mock.patch.object(db, "connect", spy):
            with db.read_connection() as first:
                self.assertEqual(first.execute("PRAGMA query_only").fetchone()[0], 1)
                self.assertEqual(first.execute("PRAGMA cache_size").fetchone()[0], -16384)
                self.assertEqual(first.execute("PRAGMA temp_store").fetchone()[0], 2)
                self.assertGreaterEqual(first.execute("PRAGMA mmap_size").fetchone()[0], 0)
            with db.read_connection() as second:
                self.assertIs(second, first)
                self.assertEqual(second.execute("SELECT 1").fetchone()[0], 1)
            self.assertEqual(opened, [False])

            with db.write_transaction() as writer:
                self.assertEqual(str(writer.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "wal")
                self.assertEqual(writer.execute("PRAGMA synchronous").fetchone()[0], 1)
                self.assertEqual(writer.execute("PRAGMA temp_store").fetchone()[0], 2)
                self.assertEqual(writer.execute("PRAGMA cache_size").fetchone()[0], -16384)
                _insert_video(writer, 1, "ABC-001")
            self.assertEqual(opened, [False, True])

            with db.read_connection() as third:
                self.assertIs(third, first)
                self.assertEqual(third.execute("SELECT count(*) FROM asset").fetchone()[0], 1)

    def test_nested_read_connection_reuses_active_connection_and_rolls_back_open_transaction(self):
        db = LedgerDatabase(self.db_path)
        self.addCleanup(db.close)
        with db.read_connection() as outer:
            with db.read_connection() as inner:
                self.assertIs(inner, outer)
                inner.execute("BEGIN")
                self.assertTrue(inner.in_transaction)
                self.assertEqual(inner.execute("SELECT 1").fetchone()[0], 1)
        with db.read_connection() as next_conn:
            self.assertIs(next_conn, outer)
            self.assertFalse(next_conn.in_transaction)

    def test_broken_read_connection_is_closed_and_not_returned_to_pool(self):
        db = LedgerDatabase(self.db_path)
        self.addCleanup(db.close)
        with self.assertRaises(RuntimeError):
            with db.read_connection() as broken:
                first_id = id(broken)
                raise RuntimeError("boom")
        with db.read_connection() as fresh:
            self.assertNotEqual(id(fresh), first_id)
            self.assertEqual(fresh.execute("SELECT 1").fetchone()[0], 1)

    def test_pool_invalidates_on_restore_close_file_replace_and_connect_patch(self):
        db = LedgerDatabase(self.db_path)
        self.addCleanup(db.close)
        with db.read_connection() as first:
            first_id = id(first)
        db.record_restored()
        with db.read_connection() as after_restore:
            self.assertNotEqual(id(after_restore), first_id)
            second_id = id(after_restore)
        db.close()
        with db.read_connection() as after_close:
            self.assertNotEqual(id(after_close), second_id)
            third_id = id(after_close)

        replacement_dir = self.root / "replacement"
        replacement_dir.mkdir()
        other_db = fresh_ledger(replacement_dir)
        with closing(sqlite3.connect(other_db)) as con, con:
            _insert_video(con, 77, "NEW-077")
        os.replace(other_db, self.db_path)
        with db.read_connection() as after_replace:
            self.assertNotEqual(id(after_replace), third_id)
            self.assertEqual(
                after_replace.execute("SELECT code FROM asset WHERE id=77").fetchone()[0],
                "NEW-077",
            )

        calls = []
        orig = db.connect

        def patched(*args, **kwargs):
            calls.append(1)
            return orig(*args, **kwargs)

        with mock.patch.object(db, "connect", patched):
            with db.read_connection() as patched_conn:
                self.assertEqual(patched_conn.execute("SELECT 1").fetchone()[0], 1)
        self.assertEqual(len(calls), 1)

    def test_wal_pragma_operational_error_falls_back_without_blocking_writes(self):
        db = LedgerDatabase(self.db_path)
        self.addCleanup(db.close)
        seen = []

        class _FakeConn:
            def execute(self, sql):
                seen.append(sql)
                if "journal_mode=WAL" in sql:
                    raise sqlite3.OperationalError("locking protocol")
                return None

        db._configure_connection(_FakeConn(), write=True)
        self.assertIn("PRAGMA journal_mode=WAL", seen)
        self.assertIn("PRAGMA synchronous=NORMAL", seen)
        self.assertIn("PRAGMA temp_store=MEMORY", seen)
        self.assertIn("PRAGMA cache_size=-16384", seen)
        self.assertIsNone(db._wal_identity)

    def test_concurrent_readers_use_distinct_connections_and_bound_idle_pool(self):
        db = LedgerDatabase(self.db_path)
        self.addCleanup(db.close)
        workers = 6
        barrier = threading.Barrier(workers)
        seen: list[int] = []
        lock = threading.Lock()

        def run():
            with db.read_connection() as conn:
                conn.execute("SELECT 1").fetchone()
                with lock:
                    seen.append(id(conn))
                barrier.wait(timeout=5)

        threads = [threading.Thread(target=run) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(set(seen)), workers)
        self.assertEqual(len(db._idle_reads), min(workers, READ_POOL_MAX))


if __name__ == "__main__":
    unittest.main()
