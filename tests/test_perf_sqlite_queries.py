from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from peach import (
    entities,
    migrations,
    repository,
    tag_management,
    web_catalog,
    web_entity,
    web_review,
    web_router,
    web_tasks,
)
from peach.repository import LedgerDatabase, READ_POOL_MAX
from peach.web_state import WebContract
from support.ledger import MIGRATIONS_DIR, fresh_ledger


def _insert_video(
    con: sqlite3.Connection,
    asset_id: int,
    *,
    code: str | None = None,
    name: str | None = None,
    duration: float = 3600.0,
    release_date: str | None = "2026-01-15",
    region: str | None = None,
    size: int = 1_000_000,
    play_count: int = 0,
    snapshot_path: str | None = "snap.jpg",
    field_owners: str | None = None,
    studio: str | None = None,
    catalog_title: str | None = None,
) -> None:
    file_name = name or (f"{code}.mp4" if code else f"video_{asset_id}.mp4")
    con.execute(
        "INSERT INTO asset(id,location,path,name,medium,code,duration,release_date,region,"
        "size,play_count,snapshot_path,field_owners,studio,catalog_title,first_seen) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            asset_id,
            "local",
            f"R:\\media\\{file_name}",
            file_name,
            "video",
            code,
            duration,
            release_date,
            region,
            size,
            play_count,
            snapshot_path,
            field_owners,
            studio,
            catalog_title,
            "2026-01-20T00:00:00Z",
        ),
    )


def _insert_entity(
    con: sqlite3.Connection,
    entity_id: int,
    kind: str,
    name: str,
    *,
    metadata: dict | None = None,
    region: str | None = None,
) -> None:
    con.execute(
        "INSERT INTO entity(id,kind,canonical_name,normalized_name,metadata_json,region,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            entity_id,
            kind,
            name,
            entities.normalize_entity_name(name),
            json.dumps(metadata or {}, ensure_ascii=False),
            region,
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        ),
    )


class SqliteReadPoolAndPragmaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.db_path = fresh_ledger(self.root)

    def test_read_connection_reuses_pooled_connection_and_configures_pragmas(self):
        db = LedgerDatabase(self.db_path)
        self.addCleanup(db.close)
        opened = []
        real_connect = db.connect

        def spy(*args, **kwargs):
            opened.append(kwargs.get("write", False))
            return real_connect(*args, **kwargs)

        with mock.patch.object(db, "connect", spy):
            with db.read_connection() as first:
                self.assertEqual(first.execute("PRAGMA query_only").fetchone()[0], 1)
                self.assertEqual(first.execute("PRAGMA cache_size").fetchone()[0], -65536)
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
                self.assertEqual(writer.execute("PRAGMA cache_size").fetchone()[0], -65536)
                _insert_video(writer, 1, code="ABC-001")
            self.assertEqual(opened, [False, True])
            # 第二次写事务复用持久写连接，不再重新 sqlite3.connect。
            with db.write_transaction() as writer2:
                self.assertIs(writer2, writer)
                self.assertTrue(writer2.in_transaction)
            self.assertEqual(opened, [False, True])

            # 写事务提交后，复用读连接立刻能看到新提交的数据。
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

        # 用另一个库文件原子替换后（inode 变化），旧连接立刻失效并读到新文件内容。
        replacement_dir = self.root / "replacement"
        replacement_dir.mkdir()
        other_db = fresh_ledger(replacement_dir)
        with closing(sqlite3.connect(other_db)) as con, con:
            _insert_video(con, 77, code="NEW-077")
        os.replace(other_db, self.db_path)
        with db.read_connection() as after_replace:
            self.assertNotEqual(id(after_replace), third_id)
            self.assertEqual(
                after_replace.execute("SELECT code FROM asset WHERE id=77").fetchone()[0],
                "NEW-077",
            )

        # 测试中途 monkeypatch `db.connect` 时不能被池里旧连接挡住。
        calls = []
        orig = db.connect

        def patched(*args, **kwargs):
            calls.append(1)
            return orig(*args, **kwargs)

        with mock.patch.object(db, "connect", patched):
            with db.read_connection() as patched_conn:
                self.assertEqual(patched_conn.execute("SELECT 1").fetchone()[0], 1)
        self.assertEqual(len(calls), 1)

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


class Migration0061AndFtsRowidTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "ledger.db"

    def test_upgrade_from_0060_to_0061_adds_indexes_aligns_fts_rowid_and_keeps_integrity(self):
        prior = self.root / "prior"
        prior.mkdir()
        for path in MIGRATIONS_DIR.glob("*.sql"):
            if path.name < "0061_":
                shutil.copyfile(path, prior / path.name)
        migrations.upgrade(self.db_path, prior)

        with closing(sqlite3.connect(self.db_path)) as con, con:
            _insert_video(con, 10, code="ABP-010", name="alpha_ten.mp4")
            _insert_video(con, 42, code="SSIS-042", name="beta_fortytwo.mp4")
            _insert_entity(con, 100, "performer", "Alice Star")
            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(10,100,'performer','test',1.0)"
            )
            con.execute(
                "INSERT INTO entity_alias(entity_id,alias,normalized_alias,source,confidence) "
                "VALUES(100,'AliAlias','alialias','test',1.0)"
            )
            con.execute(
                "INSERT INTO entity_search_term(entity_id,term,purpose,source,created_at) "
                "VALUES(100,'SearchToken','discovery','test','2026-01-01T00:00:00Z')"
            )

        applied = migrations.upgrade(self.db_path, MIGRATIONS_DIR)
        self.assertEqual([item.version for item in applied][:1], ["0061"])
        self.assertIn("0062", [item.version for item in applied])
        self.assertEqual(migrations.upgrade(self.db_path, MIGRATIONS_DIR), [])

        with closing(sqlite3.connect(self.db_path)) as con, con:
            indexes = {
                row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='index'")
            }
            expected_indexes = {
                "idx_asset_entity_entity_role_asset",
                "idx_asset_active_video_name",
                "idx_asset_active_video_release",
                "idx_asset_active_video_duration",
                "idx_asset_active_video_code",
                "idx_task_run_active_status",
                "idx_task_run_finished_top",
                "idx_task_run_parent_status",
                "idx_download_task_postprocess_asset",
                "idx_asset_tag_tag_asset",
            }
            self.assertTrue(expected_indexes <= indexes, expected_indexes - indexes)

            # 迁移后已有行 rowid == asset_id
            self.assertEqual(
                con.execute("SELECT rowid, asset_id FROM asset_search ORDER BY rowid").fetchall(),
                [(10, 10), (42, 42)],
            )

            # DELETE WHERE rowid=? 在 FTS5 中使用 `INDEX 0:=`（按 rowid 直接定位），
            # 而旧写法 `WHERE asset_id=?` 只有 `INDEX 0:`（全表扫描）。
            rowid_plan = [
                row[3]
                for row in con.execute(
                    "EXPLAIN QUERY PLAN DELETE FROM asset_search WHERE rowid=?", (10,)
                )
            ]
            unindexed_plan = [
                row[3]
                for row in con.execute(
                    "EXPLAIN QUERY PLAN DELETE FROM asset_search WHERE asset_id=?", (10,)
                )
            ]
            self.assertTrue(any("VIRTUAL TABLE INDEX 0:=" in step for step in rowid_plan), rowid_plan)
            self.assertFalse(any("VIRTUAL TABLE INDEX 0:=" in step for step in unindexed_plan), unindexed_plan)

            # 验证全部 13 个 FTS 触发器增删改都能同步并保持 rowid == asset_id
            _insert_video(con, 99, code="MIDE-099", name="gamma_ninetynine.mp4")
            self.assertEqual(
                con.execute("SELECT rowid, asset_id FROM asset_search WHERE rowid=99").fetchone(),
                (99, 99),
            )
            self.assertEqual(
                [r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"MIDE-099\"'")],
                [99],
            )

            con.execute("UPDATE asset SET catalog_title='UniqueTitleXYZ' WHERE id=99")
            self.assertEqual(
                [r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"UniqueTitleXYZ\"'")],
                [99],
            )
            self.assertEqual(
                con.execute("SELECT rowid, asset_id FROM asset_search WHERE rowid=99").fetchone(),
                (99, 99),
            )

            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(99,100,'performer','test',1.0)"
            )
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"AliAlias\"'")),
                [10, 99],
            )

            con.execute("UPDATE entity SET canonical_name='RenamedPerformer' WHERE id=100")
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"RenamedPerformer\"'")),
                [10, 99],
            )

            con.execute("UPDATE entity_alias SET alias='FreshAliasZZZ', normalized_alias='freshaliaszzz' WHERE entity_id=100")
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"FreshAliasZZZ\"'")),
                [10, 99],
            )

            con.execute("UPDATE entity_search_term SET term='FreshTermQQQ' WHERE entity_id=100")
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"FreshTermQQQ\"'")),
                [10, 99],
            )

            con.execute("DELETE FROM asset_entity WHERE asset_id=99 AND entity_id=100")
            self.assertEqual(
                [r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"FreshTermQQQ\"'")],
                [10],
            )

            con.execute("DELETE FROM entity_alias WHERE entity_id=100")
            self.assertEqual(
                con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"FreshAliasZZZ\"'").fetchall(),
                [],
            )

            con.execute("DELETE FROM entity_search_term WHERE entity_id=100")
            self.assertEqual(
                con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"FreshTermQQQ\"'").fetchall(),
                [],
            )

            con.execute("DELETE FROM asset WHERE id=99")
            self.assertEqual(
                con.execute("SELECT rowid, asset_id FROM asset_search ORDER BY rowid").fetchall(),
                [(10, 10), (42, 42)],
            )
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])


class QueryPlanAndNPlusOneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.db_path = fresh_ledger(self.root)
        self.contract = WebContract(
            self.db_path,
            cover_root=self.root / "covers",
            avatar_root=self.root / "avatars",
            logo_root=self.root / "logos",
            poster_root=self.root / "posters",
            candidate_root=self.root / "candidates",
        )
        for folder in (
            self.contract.cover_root,
            self.contract.avatar_root,
            self.contract.logo_root,
            self.contract.poster_root,
            self.contract.candidate_root,
        ):
            folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(self.contract.stop_background_jobs)
        self.addCleanup(self.contract.database.close)

    def test_new_indexes_are_selected_by_query_planner(self):
        with self.contract.write_transaction() as con:
            for i in range(1, 201):
                _insert_video(
                    con,
                    i,
                    code=f"EXM-{i:03d}",
                    name=f"film_{i:03d}.mp4",
                    duration=1000.0 + i,
                    release_date=f"2026-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}",
                )
            _insert_entity(con, 1, "performer", "Actress One")
            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(1,1,'performer','test',1.0)"
            )
            con.execute("INSERT INTO asset_tag(asset_id,tag,confidence,source) VALUES(1,'Solo',1.0,'test')")
            for i in range(1, 301):
                con.execute(
                    "INSERT INTO task_run(task_key,trigger,status,started_at,finished_at,parent_run_id) "
                    "VALUES('library-processing','scheduled','succeeded','2026-01-01T00:00:00Z',?,NULL)",
                    (f"2026-01-{(i % 28) + 1:02d}T{i % 24:02d}:00:00Z",),
                )
            con.execute(
                "INSERT INTO task_run(task_key,trigger,status,started_at,parent_run_id) "
                "VALUES('library-processing','manual','running','2026-02-01T00:00:00Z',1)"
            )
            con.execute(
                "INSERT INTO download_task(provider,source_uri,target,state,updated_at,asset_id,postprocess_state) "
                "VALUES('115','magnet:?xt=1','/m','ingested','2026-02-01T00:00:00Z',1,'running')"
            )
            con.execute("ANALYZE")

        def plan(sql: str) -> str:
            with self.contract.read_connection() as c:
                return " | ".join(row[3] for row in c.execute("EXPLAIN QUERY PLAN " + sql))

        self.assertIn(
            "idx_task_run_active_status",
            plan("SELECT task_key, status, MAX(id) FROM task_run WHERE status IN ('pending','running') GROUP BY task_key, status"),
        )
        self.assertIn(
            "idx_task_run_parent_status",
            plan("SELECT parent_run_id, status, COUNT(*) FROM task_run WHERE parent_run_id IN (1,2) GROUP BY parent_run_id, status"),
        )
        finished_plan = plan(
            "SELECT t.id FROM task_run t WHERE t.status IN ('succeeded','failed','cancelled','interrupted') "
            "AND t.parent_run_id IS NULL ORDER BY t.finished_at DESC, t.id DESC LIMIT 20"
        )
        self.assertIn("idx_task_run_finished_top", finished_plan)
        self.assertNotIn("USE TEMP B-TREE FOR ORDER BY", finished_plan)
        self.assertIn(
            "idx_download_task_postprocess_asset",
            plan("SELECT asset_id FROM download_task WHERE asset_id IS NOT NULL AND postprocess_state IN ('pending','queued','running')"),
        )
        self.assertIn(
            "idx_asset_entity_entity_role_asset",
            plan("SELECT ae.asset_id FROM asset_entity ae WHERE ae.entity_id=1 AND ae.role='performer'"),
        )
        self.assertIn(
            "idx_asset_tag_tag_asset",
            plan("SELECT t.asset_id FROM asset_tag t WHERE t.tag='Solo'"),
        )
        self.assertIn(
            "idx_asset_active_video_name",
            plan("SELECT a.id FROM asset a WHERE a.medium='video' AND a.disposal IS NULL ORDER BY a.name COLLATE NOCASE ASC NULLS LAST, a.id ASC LIMIT 20"),
        )
        self.assertIn(
            "idx_asset_active_video_duration",
            plan("SELECT a.id FROM asset a WHERE a.medium='video' AND a.disposal IS NULL ORDER BY a.duration DESC NULLS LAST, a.id DESC LIMIT 20"),
        )
        self.assertIn(
            "idx_asset_active_video_release",
            plan("SELECT a.id FROM asset a WHERE a.medium='video' AND a.disposal IS NULL ORDER BY a.release_date DESC NULLS LAST, a.id DESC LIMIT 20"),
        )
        self.assertIn(
            "idx_asset_active_video_code",
            plan("SELECT a.id FROM asset a WHERE a.medium='video' AND a.disposal IS NULL AND a.code='EXM-001' COLLATE NOCASE"),
        )

    def test_q_items_two_stage_pagination_evaluates_region_udf_only_for_returned_page(self):
        with self.contract.write_transaction() as con:
            for i in range(1, 31):
                _insert_video(con, i, code=f"ABC-{i:03d}", name=f"movie_{i:03d}.mp4")

        calls: list[tuple] = []
        real_infer_region = repository.infer_region

        def tracked_region(code, name):
            calls.append((code, name))
            return real_infer_region(code, name)

        with mock.patch.object(repository, "infer_region", tracked_region):
            fresh_contract = WebContract(
                self.db_path,
                cover_root=self.contract.cover_root,
                avatar_root=self.contract.avatar_root,
                logo_root=self.contract.logo_root,
                poster_root=self.contract.poster_root,
            )
            self.addCleanup(fresh_contract.stop_background_jobs)
            self.addCleanup(fresh_contract.database.close)
            result = web_catalog.q_items(
                fresh_contract,
                {"sort": "name", "dir": "asc", "limit": "5", "offset": "10", "count": "0"},
            )
        self.assertEqual([item["id"] for item in result["items"]], [11, 12, 13, 14, 15])
        self.assertTrue(result["has_more"])
        # 两阶段分页只在 5 条展示行上计算 infer_region，而非全部 30 条扫描行。
        self.assertLessEqual(len(calls), 5)

    def test_fts_agency_union_avoids_full_asset_scan_and_matches_both_sides(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="SSIS-001", name="CapsuleTitle.mp4")
            _insert_video(con, 2, code="ABW-002", name="OtherMovie.mp4")
            _insert_video(con, 3, code="MIDE-003", name="Unrelated.mp4")
            _insert_entity(con, 10, "performer", "MemberOne")
            _insert_entity(con, 20, "agency", "CapsuleAgency")
            con.execute(
                "INSERT INTO entity_membership(agency_id,member_id,source,confidence,checked_at) "
                "VALUES(20,10,'test',1.0,'2026-01-01T00:00:00Z')"
            )
            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(2,10,'performer','test',1.0)"
            )

        where, params = web_catalog.catalog_filter(self.contract, {"q": "Capsule"})
        sql = "SELECT a.id FROM asset a WHERE " + " AND ".join(where)
        with self.contract.read_connection() as c:
            plan = [row[3] for row in c.execute("EXPLAIN QUERY PLAN " + sql, params)]
            ids = sorted(row[0] for row in c.execute(sql, params))
        self.assertEqual(ids, [1, 2])
        self.assertFalse(any(step == "SCAN a" or step.startswith("SCAN a ") for step in plan), plan)
        self.assertTrue(any("INTEGER PRIMARY KEY" in step for step in plan), plan)

    def test_tag_not_hidden_sql_elides_subqueries_and_preserves_global_and_asset_visibility(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="ABC-001")
            _insert_video(con, 2, code="ABC-002")
            _insert_entity(con, 10, "tag", "VisibleTag")
            _insert_entity(con, 11, "tag", "SecretTag")
            con.execute(
                "INSERT INTO entity_alias(entity_id,alias,normalized_alias,source,confidence) "
                "VALUES(11,'SecretAlias','secretalias','test',1.0)"
            )
            for aid in (1, 2):
                for tid in (10, 11):
                    con.execute(
                        "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                        "VALUES(?,?,'tag','test',1.0)",
                        (aid, tid),
                    )
                    con.execute(
                        "INSERT INTO asset_tag(asset_id,tag,confidence,source) VALUES(?,?,1.0,'test')",
                        (aid, "VisibleTag" if tid == 10 else "SecretTag"),
                    )

        # 无任何隐藏规则时直接退化为常量 1。
        with self.contract.read_connection() as c:
            clause, params = web_catalog.tag_not_hidden_sql(c, "ae.asset_id", "e.normalized_name")
            self.assertEqual((clause, params), ("1", []))

        # 全局隐藏标签后，主名与别名都在 facets / item / index / suggest 生效。
        with self.contract.write_transaction() as con:
            con.execute(
                "UPDATE entity SET metadata_json=json_set(metadata_json,'$.user_tag_hidden',1) WHERE id=11"
            )
        with self.contract.read_connection() as c:
            clause, params = web_catalog.tag_not_hidden_sql(c, "ae.asset_id", "e.normalized_name")
            self.assertIn("NOT IN", clause)
            self.assertIn("secrettag", params)
            self.assertIn("secretalias", params)
        facets = web_catalog.q_facets(self.contract)
        self.assertEqual([t["k"] for t in facets["tags"]], ["VisibleTag"])
        item1 = web_catalog.q_item(self.contract, 1)
        self.assertEqual([t["k"] for t in item1["tags"]], ["VisibleTag"])
        tag_index = web_entity.q_index(self.contract, "tags")
        self.assertEqual([t["k"] for t in tag_index["items"]], ["VisibleTag"])

        # 取消全局隐藏，改为仅在资产 1 上单作品隐藏。
        with self.contract.write_transaction() as con:
            con.execute(
                "UPDATE entity SET metadata_json=json_set(metadata_json,'$.user_tag_hidden',0) WHERE id=11"
            )
            con.execute(
                "INSERT INTO asset_tag_preference(profile_id,asset_id,normalized_tag,hidden,updated_at) "
                "VALUES('local-default',1,'secrettag',1,'2026-02-01T00:00:00Z')"
            )
        self.assertEqual([t["k"] for t in web_catalog.q_item(self.contract, 1)["tags"]], ["VisibleTag"])
        self.assertEqual(
            sorted(t["k"] for t in web_catalog.q_item(self.contract, 2)["tags"]),
            ["SecretTag", "VisibleTag"],
        )

    def test_male_performer_ids_caches_by_entity_revision_and_invalidates_on_write(self):
        with self.contract.write_transaction() as con:
            _insert_entity(con, 1, "performer", "MaleActor", metadata={"gender": "male"})
            _insert_entity(con, 2, "performer", "FemaleActor", metadata={"gender": "female"})
            _insert_entity(con, 3, "performer", "MaleByInt", metadata={"gender": 1})

        with self.contract.read_connection() as c:
            self.assertEqual(entities.male_performer_ids(c), {1, 3})
            queries = []
            c.set_trace_callback(queries.append)
            try:
                self.assertEqual(entities.male_performer_ids(c), {1, 3})
            finally:
                c.set_trace_callback(None)
            self.assertFalse(any("FROM entity" in sql for sql in queries), queries)

        with self.contract.write_transaction() as con:
            con.execute("UPDATE entity SET metadata_json='{\"gender\":\"female\"}' WHERE id=3")
        with self.contract.read_connection() as c:
            self.assertEqual(entities.male_performer_ids(c), {1})

    def test_q_related_two_stage_preserves_ranking_and_display_fields(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="SSIS-001", studio="S1", region="jp")
            _insert_video(con, 2, code="SSIS-002", studio="S1", region="jp")
            _insert_entity(con, 10, "performer", "Alice")
            _insert_entity(con, 11, "tag", "Solo")
            for aid in (1, 2):
                con.execute(
                    "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                    "VALUES(?,10,'performer','test',1.0)", (aid,)
                )
                con.execute(
                    "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                    "VALUES(?,11,'tag','test',1.0)", (aid,)
                )

        result = web_catalog.q_related(self.contract, 1, limit=10)
        self.assertEqual([item["id"] for item in result["items"]], [2])
        item = result["items"][0]
        self.assertEqual(item["code"], "SSIS-002")
        self.assertEqual(item["region"], "jp")
        self.assertTrue(item["is_jav"])
        self.assertGreater(item["related_score"], 0)
        self.assertIn("ranking_score", item)
        self.assertIn("Alice", item["performers"])

    def test_q_index_studios_counts_hierarchy_and_materializes_cte(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="ABW-001")
            _insert_video(con, 2, code="ABW-002")
            _insert_entity(con, 10, "studio", "ParentMaker")
            _insert_entity(con, 11, "studio", "ChildLabel")
            _insert_entity(con, 12, "studio", "ManualEmpty", metadata={"user_created": 1})
            con.execute(
                "INSERT INTO label_maker(label_id,maker_id,source,confidence,checked_at) "
                "VALUES(11,10,'test',1.0,'2026-01-01T00:00:00Z')"
            )
            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(1,10,'studio','test',1.0)"
            )
            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(2,11,'studio','test',1.0)"
            )

        res = web_entity.q_index(self.contract, "studios")
        by_name = {item["k"]: item for item in res["items"]}
        self.assertEqual(by_name["ParentMaker"]["n"], 2)
        self.assertIn(by_name["ParentMaker"]["rep"], {1, 2})
        self.assertEqual(by_name["ManualEmpty"]["n"], 0)
        self.assertNotIn("ChildLabel", by_name)

    def test_q_suggest_single_pass_total_and_versioned_cache(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="ABW-100", name="ABW-100-part1.mp4")
            _insert_video(con, 2, code="ABW-100", name="ABW-100-part2.mp4")
            _insert_video(con, 3, code="ABW-200", name="ABW-200.mp4")

        with mock.patch("peach.web_router.q_suggest", wraps=web_entity.q_suggest) as spy:
            first = web_router._get_suggest(self.contract, {"q": "ABW", "limit": "1"})
            second = web_router._get_suggest(self.contract, {"q": "ABW", "limit": "1"})
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(first, second)
            asset_group = next(g for g in first["groups"] if g["kind"] == "asset")
            self.assertEqual(asset_group["total"], 2)
            self.assertEqual(len(asset_group["items"]), 1)

            # 不相干表写入与起播计数不使补全缓存失效。
            with self.contract.write_transaction() as con:
                con.execute("UPDATE asset SET play_count=play_count+1 WHERE id=1")
                con.execute("INSERT INTO feed_source(kind,url,created_at) VALUES('rss','https://example.test','2026-01-01')")
            web_router._get_suggest(self.contract, {"q": "ABW", "limit": "1"})
            self.assertEqual(spy.call_count, 1)

            # 新编目资产写入立刻使补全缓存失效。
            with self.contract.write_transaction() as con:
                _insert_video(con, 4, code="ABW-300", name="ABW-300.mp4")
            third = web_router._get_suggest(self.contract, {"q": "ABW", "limit": "1"})
            self.assertEqual(spy.call_count, 2)
            self.assertEqual(next(g for g in third["groups"] if g["kind"] == "asset")["total"], 3)

    def test_tag_rows_batches_aliases_without_n_plus_one(self):
        with self.contract.write_transaction() as con:
            for i in range(1, 26):
                _insert_entity(con, i, "tag", f"Tag{i:02d}")
                con.execute(
                    "INSERT INTO entity_alias(entity_id,alias,normalized_alias,source,confidence) "
                    "VALUES(?,?,?,'test',1.0)",
                    (i, f"AliasB{i:02d}", f"aliasb{i:02d}"),
                )
                con.execute(
                    "INSERT INTO entity_alias(entity_id,alias,normalized_alias,source,confidence) "
                    "VALUES(?,?,?,'test',1.0)",
                    (i, f"AliasA{i:02d}", f"aliasa{i:02d}"),
                )

        queries = []
        with self.contract.read_connection() as c:
            c.set_trace_callback(queries.append)
            try:
                rows = tag_management.tag_rows(c)
            finally:
                c.set_trace_callback(None)
        self.assertEqual(len(rows), 25)
        self.assertEqual(len(queries), 2, queries)
        self.assertEqual(rows[0]["aliases"], ["AliasA01", "AliasB01"])

    def test_q_tasks_reuses_single_read_connection(self):
        self.contract.task_runs.start("batch", trigger="manual")
        acquires = []
        real_acquire = self.contract.task_runs.database._acquire_read

        def counted(key):
            acquires.append(1)
            return real_acquire(key)

        with mock.patch.object(self.contract.task_runs.database, "_acquire_read", counted):
            payload = web_tasks.q_tasks(self.contract, {})
        self.assertTrue(payload["ok"])
        self.assertEqual(len(acquires), 1)

    def test_review_community_challenges_reuses_prefetched_code_assets(self):
        with self.contract.write_transaction() as con:
            for i in range(1, 6):
                _insert_video(
                    con,
                    i,
                    code=f"SSIS-{i:03d}",
                    studio="S1",
                    field_owners=json.dumps({"studio": "auto:r18dev"}),
                )

        rows = [
            {
                "item_key": f"SSIS-{i:03d}:studio",
                "code": f"SSIS-{i:03d}",
                "query": f"SSIS-{i:03d}",
                "field": "studio",
                "current_value": "S1",
                "candidates": [{"source": "javdb", "display_value": "Other", "value": "Other"}],
            }
            for i in range(1, 6)
        ]
        with self.contract.read_connection() as c:
            with mock.patch.object(
                web_review, "_codes_matching", wraps=web_review._codes_matching
            ) as per_row_scan:
                assets = web_review.code_assets(c, rows)
                dismissed = web_review._community_challenges_to_official_owner(c, rows, assets=assets)
        self.assertEqual(len(dismissed), 5)
        self.assertEqual(per_row_scan.call_count, 0)

    def test_catalog_caches_survive_playback_count_updates(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="SSIS-001", studio="S1")
            _insert_entity(con, 10, "performer", "Alice")
            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(1,10,'performer','test',1.0)"
            )

        with mock.patch("peach.web_router.entity_shape_feed", wraps=web_entity.entity_shape_feed) as feed_spy, \
                mock.patch("peach.web_router.q_related", wraps=web_catalog.q_related) as rel_spy, \
                mock.patch("peach.web_entity._index_rows", wraps=web_entity._index_rows) as idx_spy:
            web_router._get_entity_shapes(self.contract, {})
            web_router._get_related(self.contract, {"id": "1"})
            web_entity.q_index(self.contract, "performers")
            self.assertEqual((feed_spy.call_count, rel_spy.call_count, idx_spy.call_count), (1, 1, 1))

            # 起播只改 play_count，不推进 asset_catalog 修订号，三处缓存全部保留。
            with self.contract.write_transaction() as con:
                con.execute("UPDATE asset SET play_count=play_count+1 WHERE id=1")
            web_router._get_entity_shapes(self.contract, {})
            web_router._get_related(self.contract, {"id": "1"})
            web_entity.q_index(self.contract, "performers")
            self.assertEqual((feed_spy.call_count, rel_spy.call_count, idx_spy.call_count), (1, 1, 1))

    def test_migration_0062_indexes_coalesced_fts_and_follow_catalog_revision(self):
        with self.contract.read_connection() as c:
            idx_names = {
                row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='index'")
            }
        self.assertNotIn("idx_asset_entity_entity_role", idx_names)
        self.assertNotIn("idx_asset_tag_tag", idx_names)
        for expected in (
            "idx_asset_active_video_size",
            "idx_asset_active_video_plays",
            "idx_asset_active_video_rating",
            "idx_asset_active_video_o",
            "idx_asset_active_video_played",
            "idx_asset_active_video_first_seen",
        ):
            self.assertIn(expected, idx_names)

        # 事务内插入 1 个资产 + 12 个实体，提交前暂存 fts_dirty，提交时合并为 1 次 FTS 同步。
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="SSIS-101", name="CoalescedFtsWork.mp4")
            for idx in range(1, 13):
                _insert_entity(con, 100 + idx, "tag", f"Tag{idx}")
                con.execute(
                    "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                    "VALUES(?,?,'tag','test',1.0)",
                    (1, 100 + idx),
                )
            dirty_mid = [r[0] for r in con.execute("SELECT asset_id FROM fts_dirty")]
            self.assertEqual(dirty_mid, [1])
        with self.contract.read_connection() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM fts_dirty").fetchone()[0], 0)
            hits = [
                r[0] for r in c.execute(
                    "SELECT rowid FROM asset_search WHERE asset_search MATCH '\"Tag12\"'"
                )
            ]
            self.assertEqual(hits, [1])

        # 原始 sqlite3.connect() 外部写入不开启 defer_fts，触发器立即同步 FTS。
        raw = sqlite3.connect(self.db_path)
        try:
            with raw:
                _insert_video(raw, 2, code="SSIS-102", name="ImmediateRawWrite.mp4")
            hits_raw = [
                r[0] for r in raw.execute(
                    "SELECT rowid FROM asset_search WHERE asset_search MATCH '\"ImmediateRawWrite\"'"
                )
            ]
            self.assertEqual(hits_raw, [2])
            self.assertEqual(raw.execute("SELECT COUNT(*) FROM fts_dirty").fetchone()[0], 0)
        finally:
            raw.close()

        # follow_item_catalog 修订号跳过 status / hidden_media_json / follow_dims_only，仅在结构字段变更时推进。
        with self.contract.write_transaction() as con:
            con.execute(
                "INSERT INTO follow_source(id,provider,ref,label,url,created_at,updated_at) "
                "VALUES(1,'kemono','a','A','https://a.test','t','t')"
            )
            con.execute(
                "INSERT INTO follow_item(id,source_id,external_id,title,url,release_key,status,"
                "metadata_json,hidden_media_json,first_seen_at,last_seen_at) "
                "VALUES(1,1,'e1','Orig','https://a.test/1','rk1','new','{}','[]','t','t')"
            )
        def rev(tbl: str) -> int:
            with self.contract.read_connection() as c:
                return int(c.execute("SELECT n FROM ledger_revision WHERE tbl=?", (tbl,)).fetchone()[0])

        before_cat = rev("follow_item_catalog")
        with self.contract.write_transaction() as con:
            con.execute("UPDATE follow_item SET status='ignored', hidden_media_json='[0]', last_seen_at='t2' WHERE id=1")
        self.assertEqual(rev("follow_item_catalog"), before_cat)
        with self.contract.write_transaction() as con:
            con.execute("INSERT OR IGNORE INTO ledger_trigger_state(key) VALUES('follow_dims_only')")
            con.execute("UPDATE follow_item SET metadata_json='{\"image_dims\":[800,600]}' WHERE id=1")
            con.execute("DELETE FROM ledger_trigger_state WHERE key='follow_dims_only'")
        self.assertEqual(rev("follow_item_catalog"), before_cat)
        with self.contract.write_transaction() as con:
            con.execute("UPDATE follow_item SET title='Renamed' WHERE id=1")
        self.assertEqual(rev("follow_item_catalog"), before_cat + 1)

    def test_unflushed_external_fts_dirty_visible_on_readonly_replica_without_ledger_write(self):
        # 模拟外部工具未刷新 fts_dirty 的残留行，确认只读副本零写入且不漏召回。
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="SSIS-201", name="RegularMovie.mp4")
        raw = sqlite3.connect(self.db_path)
        try:
            with raw:
                raw.execute("INSERT OR IGNORE INTO ledger_trigger_state(key) VALUES('defer_fts')")
                _insert_video(raw, 2, code="SSIS-202", name="UnflushedDirtyToken.mp4")
                raw.execute("DELETE FROM ledger_trigger_state WHERE key='defer_fts'")
            self.assertEqual(raw.execute("SELECT asset_id FROM fts_dirty").fetchall(), [(2,)])
            self.assertEqual(
                raw.execute("SELECT rowid FROM asset_search WHERE asset_search MATCH '\"UnflushedDirtyToken\"'").fetchall(),
                [],
            )
        finally:
            raw.close()

        # 关闭 WAL 并设为只读，验证查询零写入 ledger.db。
        self.contract.database.close()
        raw2 = sqlite3.connect(self.db_path)
        try:
            raw2.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            raw2.execute("PRAGMA journal_mode=DELETE")
        finally:
            raw2.close()
        before_bytes = self.db_path.read_bytes()
        os.chmod(self.db_path, 0o444)
        self.addCleanup(os.chmod, self.db_path, 0o644)

        ro_contract = WebContract(
            self.db_path,
            cover_root=self.contract.cover_root,
            avatar_root=self.contract.avatar_root,
            logo_root=self.contract.logo_root,
            poster_root=self.contract.poster_root,
        )
        self.addCleanup(ro_contract.stop_background_jobs)
        self.addCleanup(ro_contract.database.close)

        res = web_catalog.q_items(ro_contract, {"q": "UnflushedDirtyToken"})
        self.assertEqual([item["id"] for item in res["items"]], [2])
        # 同时验证侧库全量接口在只读 ledger 上均可正常工作且 ledger 字节完全不变。
        self.assertEqual(web_catalog.q_items(ro_contract, {"sort": "new", "count": "1"})["total"], 2)
        self.assertEqual(web_catalog.q_facets(ro_contract)["stats"]["total"], 2)
        suggest_res = web_entity.q_suggest(ro_contract, "Unflushed")
        self.assertTrue(any(
            item.get("id") == 2
            for group in suggest_res.get("groups", [])
            for item in group.get("items", [])
        ))
        self.assertEqual(self.db_path.read_bytes(), before_bytes)

    def test_query_index_full_parity_with_sql_fallback_and_apsw_vs_sqlite3(self):
        from peach import query_index
        from peach.related import _closeness_features, _feature, _has_any_reason, _idf, _stable_key, rank_related

        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="SSIS-001", name="凉森玲梦_first.mp4", studio="S1", region="jp",
                          release_date="2024-03-01", duration=3600, size=500_000_000, play_count=5)
            con.execute("UPDATE asset SET last_played=1700000100, rating=90, o_count=2, ctx_orient='landscape' WHERE id=1")
            _insert_video(con, 2, code="SSIS-001", name="凉森玲梦_first-C.mp4", studio="S1",
                          release_date="2024-03-01", duration=3610, size=600_000_000, play_count=0)
            con.execute("UPDATE asset SET rating=NULL, o_count=0, ctx_orient='landscape' WHERE id=2")
            _insert_video(con, 3, code="ABP-002", name="MO_sample_short.mp4", studio="Prestige",
                          release_date="2023-07-15", duration=120, size=50_000_000, play_count=2)
            con.execute("UPDATE asset SET last_played=1700000050, rating=70, o_count=1, ctx_orient='portrait' WHERE id=3")
            _insert_video(con, 4, code="FC2-PPV-123456", name="FC2-PPV-123456.mp4",
                          release_date=None, duration=None, size=200_000_000, play_count=1)
            con.execute("UPDATE asset SET rating=60, ctx_orient=NULL WHERE id=4")
            _insert_video(con, 5, code=None, name="WesternClip.mp4", region="west",
                          release_date="2022-01-01", duration=900, size=300_000_000, play_count=0)
            con.execute("UPDATE asset SET feedback='dislike', ctx_orient='landscape' WHERE id=5")
            _insert_video(con, 6, code="MIDE-009", name="TrashWork.mp4", studio="Moodyz",
                          duration=1800, size=100_000_000)
            con.execute("UPDATE asset SET disposal='trash' WHERE id=6")
            _insert_entity(con, 10, "performer", "凉森玲梦")
            _insert_entity(con, 11, "studio", "S1")
            _insert_entity(con, 12, "creator", "CreatorAlpha")
            _insert_entity(con, 13, "tag", "黑丝")
            _insert_entity(con, 14, "tag", "隐藏标签")
            _insert_entity(con, 15, "agency", "MOOffice")
            con.execute(
                "INSERT INTO entity_membership(agency_id,member_id,source,confidence,checked_at) "
                "VALUES(15,10,'test',1.0,'2026-01-01T00:00:00Z')"
            )
            for aid, eid, role in (
                (1, 10, "performer"), (1, 11, "studio"), (1, 13, "tag"), (1, 14, "tag"),
                (2, 10, "performer"), (2, 11, "studio"), (2, 13, "tag"),
                (3, 10, "performer"), (3, 12, "creator"), (3, 13, "tag"),
                (4, 13, "tag"), (5, 12, "creator"), (6, 13, "tag"),
            ):
                con.execute(
                    "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) VALUES(?,?,?,'test',1.0)",
                    (aid, eid, role),
                )
            con.execute(
                "INSERT INTO asset_preference(profile_id,asset_id,liked,updated_at) "
                "VALUES('local-default',1,1,'2026-01-01T00:00:00Z')"
            )
            con.execute(
                "UPDATE entity SET metadata_json=json_set(metadata_json,'$.user_tag_hidden',1) WHERE id=14"
            )

        # 1. 比较 query_index(apsw) vs query_index(sqlite3) vs SQL 退回路径
        def collect_snapshot(contract):
            snap = {}
            for sort in ("daily", "new", "name", "size", "duration", "plays", "played", "rating", "o", "release", "seed"):
                for direction in ("asc", "desc"):
                    res = web_catalog.q_items(
                        contract, {"sort": sort, "dir": direction, "seed": "42", "count": "1", "limit": "20"},
                    )
                    snap[f"items:{sort}:{direction}"] = (
                        [i["id"] for i in res["items"]], res["total"], res["work_total"], res["bytes"],
                    )
            for extra_key, params in (
                ("jav", {"jav": "1", "count": "1"}),
                ("region_jp", {"region": "jp", "count": "1"}),
                ("liked", {"state": "liked", "count": "1"}),
                ("q_cjk", {"q": "凉森", "count": "1"}),
                ("q_mo", {"q": "MO", "count": "1"}),
            ):
                res = web_catalog.q_items(contract, params)
                snap[f"filter:{extra_key}"] = (
                    [i["id"] for i in res["items"]], res["total"], res["work_total"],
                )
            snap["facets:default"] = web_catalog.q_facets(contract)
            snap["facets:jav"] = web_catalog.q_facets(contract, jav=True)
            snap["facets:filtered"] = web_catalog.q_facets(contract, filters={"region": "jp"})
            snap["facets:empty"] = web_catalog.q_facets(contract, filters={"region": "kr"})
            snap["tops:default"] = web_catalog.q_tops(contract)
            snap["tops:jav"] = web_catalog.q_tops(contract, jav=True)
            snap["suggest:cjk"] = web_entity.q_suggest(contract, "凉森")
            snap["suggest:mo"] = web_entity.q_suggest(contract, "MO")
            snap["shapes:0"] = web_entity.q_entity_shapes(contract, {"feed": "0"})
            snap["shapes:1"] = web_entity.q_entity_shapes(contract, {"feed": "1"})
            snap["related:1"] = [i["id"] for i in web_catalog.q_related(contract, 1, limit=10)["items"]]
            return snap

        snap_apsw = collect_snapshot(self.contract)

        # 强制使用标准库 sqlite3 驱动重建侧库，验证与 apsw 100% 一致
        query_index.close_query_index_for(self.contract.database)
        with mock.patch.object(query_index, "_apsw", None):
            snap_sqlite3 = collect_snapshot(self.contract)
        for key in snap_apsw:
            self.assertEqual(snap_apsw[key], snap_sqlite3[key], f"apsw vs sqlite3 mismatch on {key}")

        # 强制退回原始 SQL 路径（禁用侧库加速），验证全部查询结果 100% 一致
        query_index.close_query_index_for(self.contract.database)
        with mock.patch.object(query_index.CatalogQueryIndex, "can_serve_catalog", return_value=False), \
                mock.patch.object(query_index.CatalogQueryIndex, "tops_counts_fast", return_value=None), \
                mock.patch.object(query_index.CatalogQueryIndex, "search_short_candidates", return_value=None), \
                mock.patch.object(query_index.CatalogQueryIndex, "suggest_entity_candidates", return_value=None), \
                mock.patch.object(query_index.CatalogQueryIndex, "entity_postings", return_value=None), \
                mock.patch.object(query_index.CatalogQueryIndex, "shape_parts_fast", return_value=None):
            snap_sql = collect_snapshot(self.contract)
        for key in snap_apsw:
            self.assertEqual(snap_apsw[key], snap_sql[key], f"index vs sql mismatch on {key}")

        # 2. 精确校验 CELF-MMR 与暴力全池 MMR 逐项完全一致（含得分与顺序）
        source = {"id": 1, "entities": {"performer": {1, 2}, "tag": {10, 11, 12}}, "duration": 3600, "year": 2024}
        candidates = [
            {
                "id": cid,
                "entities": {
                    "performer": {1 + (cid % 3)} if cid % 2 else {1, 2},
                    "tag": {10 + (cid % 4), 11 + (cid % 5)},
                    "studio": {100 + (cid % 4)},
                },
                "duration": 1800 + (cid % 5) * 600,
                "year": 2020 + (cid % 5),
            }
            for cid in range(2, 120)
        ]
        celf_out = rank_related(source, candidates, 24, seed="parity-seed", diversity=0.22)
        # 独立朴素全池重算参考实现
        weights = _idf([source, *candidates])
        sf = _feature(source)
        pool = []
        for cand in candidates:
            cf = _feature(cand)
            rel = _closeness_features(sf, cf, weights)
            if rel > 0 and _has_any_reason(sf[0], cf[0]):
                pool.append([cand, cf, rel, _stable_key("parity-seed", cand["id"]), 0.0])
        naive_ids = []
        naive_scores = []
        while pool and len(naive_ids) < 24:
            best = min(range(len(pool)), key=lambda i: (-(pool[i][2] - 0.22 * pool[i][4]), pool[i][3]))
            chosen = pool.pop(best)
            naive_ids.append(chosen[0]["id"])
            naive_scores.append(round(chosen[2] - 0.22 * chosen[4], 4))
            for entry in pool:
                c_val = _closeness_features(entry[1], chosen[1], weights)
                if c_val > entry[4]:
                    entry[4] = c_val
        self.assertEqual([r["id"] for r in celf_out], naive_ids)
        self.assertEqual([r["ranking_score"] for r in celf_out], naive_scores)

    def test_q_photo_set_uses_btree_range_and_excludes_backslash_and_slash_subdirs(self):
        with self.contract.write_transaction() as con:
            for aid, path, name in (
                (1, r"B:\Photos\Set1\01.jpg", "01.jpg"),
                (2, r"B:\Photos\Set1\02.jpg", "02.jpg"),
                (3, r"B:\Photos\Set1\Sub\03.jpg", "03.jpg"),
                (4, "B:\\Photos\\Set1/Sub/04.jpg", "04.jpg"),
                (5, r"B:\Photos\Set10\05.jpg", "05.jpg"),
            ):
                con.execute(
                    "INSERT INTO asset(id,location,path,name,medium,size) VALUES(?,?,?,?,'image',100)",
                    (aid, "local", path, name),
                )
            con.execute("ANALYZE")

        result = web_entity.q_photo_set(self.contract, {"id": "1"})
        self.assertEqual([item["id"] for item in result["items"]], [1, 2])
        # 验证 B-tree 范围前缀查询命中 sqlite_autoindex_asset_1 而非全表扫描
        prefix = "B:\\Photos\\Set1\\"
        with self.contract.read_connection() as c:
            plan_text = " | ".join(
                row[3]
                for row in c.execute(
                    "EXPLAIN QUERY PLAN SELECT id FROM asset "
                    "WHERE location=? AND path >= ? AND path < ? "
                    "AND instr(substr(path, ?), '\\') = 0 AND instr(substr(path, ?), '/') = 0",
                    ("local", prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1), len(prefix) + 1, len(prefix) + 1),
                )
            )
        self.assertIn("sqlite_autoindex_asset_1", plan_text)
        self.assertNotIn("SCAN asset", plan_text)

    def test_performer_name_display_variants_uses_constant_bulk_queries(self):
        from peach import performer_name_display

        with self.contract.write_transaction() as con:
            for idx in range(1, 26):
                _insert_entity(con, idx, "performer", f"Performer_{idx}")
                con.execute(
                    "INSERT INTO entity_alias(entity_id,alias,normalized_alias,source,confidence) "
                    "VALUES(?,?,?,'test',1.0)",
                    (idx, f"Performer_{idx}_Alias", f"performer_{idx}_alias"),
                )
                _insert_video(con, 100 + idx, code=f"SSIS-{idx:03d}", studio="S1")
                con.execute(
                    "INSERT INTO performer_profile(entity_id,source,source_url,raw_json,fetched_at) "
                    "VALUES(?,'r18dev','https://r18.dev',?, '2026-01-01T00:00:00Z')",
                    (idx, json.dumps({"name_kanji": f"女优{idx}", "name_romaji": f"Performer {idx}"})),
                )
                con.execute(
                    "INSERT INTO entity_classification(entity_id,facet,value,source,evidence,status,confidence,checked_at) "
                    "VALUES(?,'market','japanese_av','user','test','approved',1.0,'2026-01-01T00:00:00Z')",
                    (idx,),
                )

        sql_count = 0
        def trace(_sql: str):
            nonlocal sql_count
            sql_count += 1

        with self.contract.read_connection() as c:
            c.set_trace_callback(trace)
            try:
                out = performer_name_display.variants(c)
            finally:
                c.set_trace_callback(None)
        self.assertEqual(len(out), 25)
        self.assertLessEqual(sql_count, 10, f"expected O(1) bulk queries for 25 performers, got {sql_count}")


if __name__ == "__main__":
    unittest.main()
