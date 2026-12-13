from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from peach import entities, migrations
from support.ledger import MIGRATIONS_DIR, fresh_ledger


def _insert_video(
    con: sqlite3.Connection,
    asset_id: int,
    *,
    code: str | None = None,
    name: str | None = None,
    duration: float = 3600.0,
    release_date: str | None = "2026-01-15",
) -> None:
    file_name = name or (f"{code}.mp4" if code else f"video_{asset_id}.mp4")
    con.execute(
        "INSERT INTO asset(id,location,path,name,medium,code,duration,release_date,first_seen) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            asset_id,
            "local",
            f"R:\\media\\{file_name}",
            file_name,
            "video",
            code,
            duration,
            release_date,
            "2026-01-20T00:00:00Z",
        ),
    )


def _insert_entity(con: sqlite3.Connection, entity_id: int, kind: str, name: str) -> None:
    con.execute(
        "INSERT INTO entity(id,kind,canonical_name,normalized_name,metadata_json,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            entity_id,
            kind,
            name,
            entities.normalize_entity_name(name),
            json.dumps({}, ensure_ascii=False),
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        ),
    )


class Migration0061PerformanceIndexesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_upgrade_from_0060_to_0061_adds_indexes_aligns_fts_rowid_and_syncs_all_triggers(self):
        db_path = self.root / "upgrade.db"
        prior = self.root / "prior"
        prior.mkdir()
        for path in MIGRATIONS_DIR.glob("*.sql"):
            if path.name < "0061_":
                shutil.copyfile(path, prior / path.name)
        migrations.upgrade(db_path, prior)

        with closing(sqlite3.connect(db_path)) as con, con:
            _insert_video(con, 10, code="ABP-010", name="alpha_ten.mp4")
            _insert_video(con, 42, code="SSIS-042", name="beta_fortytwo.mp4")
            _insert_entity(con, 100, "performer", "Alice Star")
            _insert_entity(con, 101, "performer", "Bob Star")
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

        applied = migrations.upgrade(db_path, MIGRATIONS_DIR)
        self.assertEqual([item.version for item in applied], ["0061"])
        self.assertEqual(migrations.upgrade(db_path, MIGRATIONS_DIR), [])

        with closing(sqlite3.connect(db_path)) as con, con:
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

            triggers = {
                row[0]
                for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'asset_search_%'"
                )
            }
            self.assertEqual(len(triggers), 13, triggers)

            self.assertEqual(
                con.execute("SELECT rowid, asset_id FROM asset_search ORDER BY rowid").fetchall(),
                [(10, 10), (42, 42)],
            )

            # 按 rowid 删除在 FTS5 中走 `INDEX 0:=` 直接定位，而未建索引的 `asset_id` 走全表扫描 `INDEX 0:`。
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

            # asset INSERT / UPDATE / DELETE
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

            # asset_entity INSERT / UPDATE / DELETE
            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(99,100,'performer','test',1.0)"
            )
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"AliAlias\"'")),
                [10, 99],
            )
            con.execute("UPDATE asset_entity SET entity_id=101 WHERE asset_id=99 AND entity_id=100")
            self.assertEqual(
                [r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"Bob Star\"'")],
                [99],
            )
            con.execute("UPDATE asset_entity SET entity_id=100 WHERE asset_id=99 AND entity_id=101")

            # entity UPDATE
            con.execute("UPDATE entity SET canonical_name='RenamedPerformer' WHERE id=100")
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"RenamedPerformer\"'")),
                [10, 99],
            )

            # entity_alias INSERT / UPDATE / DELETE
            con.execute(
                "INSERT INTO entity_alias(entity_id,alias,normalized_alias,source,confidence) "
                "VALUES(100,'ExtraAliasAAA','extraaliasaaa','test2',1.0)"
            )
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"ExtraAliasAAA\"'")),
                [10, 99],
            )
            con.execute(
                "UPDATE entity_alias SET alias='FreshAliasZZZ', normalized_alias='freshaliaszzz' "
                "WHERE entity_id=100 AND source='test'"
            )
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"FreshAliasZZZ\"'")),
                [10, 99],
            )

            # entity_search_term INSERT / UPDATE / DELETE
            con.execute(
                "INSERT INTO entity_search_term(entity_id,term,purpose,source,created_at) "
                "VALUES(100,'ExtraTermBBB','discovery','test2','2026-01-01T00:00:00Z')"
            )
            self.assertEqual(
                sorted(r[0] for r in con.execute("SELECT asset_id FROM asset_search WHERE asset_search MATCH '\"ExtraTermBBB\"'")),
                [10, 99],
            )
            con.execute("UPDATE entity_search_term SET term='FreshTermQQQ' WHERE entity_id=100 AND source='test'")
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

    def test_all_ten_new_indexes_are_selected_by_query_planner(self):
        plans_dir = self.root / "plans"
        plans_dir.mkdir()
        db_path = fresh_ledger(plans_dir)
        with closing(sqlite3.connect(db_path)) as con, con:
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
                return " | ".join(row[3] for row in con.execute("EXPLAIN QUERY PLAN " + sql))

            self.assertIn(
                "idx_task_run_active_status",
                plan(
                    "SELECT task_key, status, MAX(id) FROM task_run "
                    "WHERE status IN ('pending','running') GROUP BY task_key, status"
                ),
            )
            self.assertIn(
                "idx_task_run_parent_status",
                plan(
                    "SELECT parent_run_id, status, COUNT(*) FROM task_run "
                    "WHERE parent_run_id IN (1,2) GROUP BY parent_run_id, status"
                ),
            )
            finished_plan = plan(
                "SELECT t.id FROM task_run t WHERE t.status IN ('succeeded','failed','cancelled','interrupted') "
                "AND t.parent_run_id IS NULL ORDER BY t.finished_at DESC, t.id DESC LIMIT 20"
            )
            self.assertIn("idx_task_run_finished_top", finished_plan)
            self.assertNotIn("USE TEMP B-TREE FOR ORDER BY", finished_plan)
            self.assertIn(
                "idx_download_task_postprocess_asset",
                plan(
                    "SELECT asset_id FROM download_task "
                    "WHERE asset_id IS NOT NULL AND postprocess_state IN ('pending','queued','running')"
                ),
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
                plan(
                    "SELECT a.id FROM asset a WHERE a.medium='video' AND a.disposal IS NULL "
                    "ORDER BY a.name COLLATE NOCASE ASC NULLS LAST, a.id ASC LIMIT 20"
                ),
            )
            self.assertIn(
                "idx_asset_active_video_duration",
                plan(
                    "SELECT a.id FROM asset a WHERE a.medium='video' AND a.disposal IS NULL "
                    "ORDER BY a.duration DESC NULLS LAST, a.id DESC LIMIT 20"
                ),
            )
            self.assertIn(
                "idx_asset_active_video_release",
                plan(
                    "SELECT a.id FROM asset a WHERE a.medium='video' AND a.disposal IS NULL "
                    "ORDER BY a.release_date DESC NULLS LAST, a.id DESC LIMIT 20"
                ),
            )
            self.assertIn(
                "idx_asset_active_video_code",
                plan(
                    "SELECT a.id FROM asset a WHERE a.medium='video' AND a.disposal IS NULL "
                    "AND a.code='EXM-001' COLLATE NOCASE"
                ),
            )


if __name__ == "__main__":
    unittest.main()
