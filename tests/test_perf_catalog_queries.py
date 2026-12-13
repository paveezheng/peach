from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from peach import (
    entities,
    repository,
    tag_management,
    web_catalog,
    web_entity,
    web_review,
    web_tasks,
)
from peach.web_state import WebContract
from support.ledger import fresh_ledger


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


class CatalogQueryRewriteTests(unittest.TestCase):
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
            result = web_catalog.q_items(
                fresh_contract,
                {"sort": "name", "dir": "asc", "limit": "5", "offset": "10", "count": "0"},
            )
        self.assertEqual([item["id"] for item in result["items"]], [11, 12, 13, 14, 15])
        self.assertTrue(result["has_more"])
        self.assertLessEqual(len(calls), 5)

    def test_has_local_poster_prefers_contract_helper_and_falls_back_to_disk(self):
        (self.contract.poster_root / "7_4.jpg").write_bytes(b"jpg")
        self.assertTrue(web_catalog._has_local_poster(self.contract, 7))
        self.assertFalse(web_catalog._has_local_poster(self.contract, 8))

        helper = mock.Mock(return_value=True)
        self.contract.has_local_poster = helper
        try:
            self.assertTrue(web_catalog._has_local_poster(self.contract, 8))
            helper.assert_called_once_with(8)
        finally:
            delattr(self.contract, "has_local_poster")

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

        with self.contract.read_connection() as c:
            clause, params = web_catalog.tag_not_hidden_sql(c, "ae.asset_id", "e.normalized_name")
            self.assertEqual((clause, params), ("1", []))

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

    def test_q_facets_materializes_regions_and_entity_facets_accurately(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="SSIS-001", region="jp")
            _insert_video(con, 2, code="PLAIN-002", name="clip.mp4")
            _insert_entity(con, 10, "studio", "KoreaStudio", region="kr")
            _insert_entity(con, 11, "creator", "IndieCreator", region="us")
            _insert_entity(con, 12, "performer", "Alice")
            _insert_entity(con, 13, "tag", "Solo")
            con.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(2,10,'studio','test',1.0),(2,11,'creator','test',1.0),"
                "(1,12,'performer','test',1.0),(1,13,'tag','test',1.0)"
            )
            con.execute(
                "INSERT INTO asset_preference(profile_id,asset_id,liked,reason,updated_at) "
                "VALUES('local-default',1,1,'great','2026-02-01T00:00:00Z')"
            )

        facets = web_catalog.q_facets(self.contract)
        regions = {row["k"]: row["n"] for row in facets["regions"]}
        self.assertEqual(regions, {"jp": 1, "kr": 1})
        self.assertEqual(facets["creators"], [{"k": "IndieCreator", "n": 1}])
        self.assertEqual(facets["tagperformers"], [{"k": "Alice", "n": 1}])
        self.assertEqual([row["k"] for row in facets["tags"]], ["Solo"])
        self.assertEqual(facets["stats"]["flagged"], 1)
        self.assertEqual(facets["stats"]["attributed"], 1)

    def test_q_related_two_stage_preserves_ranking_and_display_fields(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="SSIS-001", studio="S1", region="jp")
            _insert_video(con, 2, code="SSIS-002", studio="S1", region="jp")
            _insert_entity(con, 10, "performer", "Alice")
            _insert_entity(con, 11, "tag", "Solo")
            for aid in (1, 2):
                con.execute(
                    "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                    "VALUES(?,10,'performer','test',1.0)",
                    (aid,),
                )
                con.execute(
                    "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                    "VALUES(?,11,'tag','test',1.0)",
                    (aid,),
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
                "VALUES(1,10,'studio','test',1.0),(2,11,'studio','test',1.0)"
            )

        res = web_entity.q_index(self.contract, "studios")
        by_name = {item["k"]: item for item in res["items"]}
        self.assertEqual(by_name["ParentMaker"]["n"], 2)
        self.assertIn(by_name["ParentMaker"]["rep"], {1, 2})
        self.assertEqual(by_name["ManualEmpty"]["n"], 0)
        self.assertNotIn("ChildLabel", by_name)

    def test_q_suggest_single_pass_returns_exact_work_total_and_is_jav(self):
        with self.contract.write_transaction() as con:
            _insert_video(con, 1, code="ABW-100", name="ABW-100-part1.mp4", studio="Prestige", region="jp")
            _insert_video(con, 2, code="ABW-100", name="ABW-100-part2.mp4", studio="Prestige", region="jp")
            _insert_video(con, 3, code="ABW-200", name="ABW-200.mp4", studio="Prestige", region="jp")

        result = web_entity.q_suggest(self.contract, "ABW", limit=1)
        asset_group = next(g for g in result["groups"] if g["kind"] == "asset")
        self.assertEqual(asset_group["total"], 2)
        self.assertEqual(len(asset_group["items"]), 1)
        self.assertTrue(asset_group["items"][0]["identity"]["is_jav"])

    def test_tag_rows_batches_aliases_in_two_queries(self):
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

    def test_review_community_challenges_reuses_prefetched_assets_and_batches_explicit_ids(self):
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
            for i in range(1, 5)
        ] + [
            {
                "item_key": "asset:5:studio",
                "asset_id": "5",
                "asset_path": r"R:\media\SSIS-005.mp4",
                "code": "SSIS-005",
                "field": "studio",
                "current_value": "S1",
                "candidates": [{"source": "javdb", "display_value": "Other", "value": "Other"}],
            }
        ]
        with self.contract.read_connection() as c:
            with mock.patch.object(
                web_review, "_codes_matching", wraps=web_review._codes_matching
            ) as per_row_scan:
                assets = web_review.code_assets(c, rows)
                dismissed = web_review._community_challenges_to_official_owner(c, rows, assets=assets)
        self.assertEqual(len(dismissed), 5)
        self.assertEqual(per_row_scan.call_count, 0)

    def test_q_tasks_and_q_task_execute_inside_single_outer_read_connection_scope(self):
        run = self.contract.task_runs.start("batch", trigger="manual")
        payload = web_tasks.q_tasks(self.contract, {})
        self.assertTrue(payload["ok"])
        self.assertEqual([item["id"] for item in payload["running"]], [run.id])
        detail = web_tasks.q_task(self.contract, run.id)
        self.assertTrue(detail["ok"])
        self.assertEqual(detail["run"]["id"], run.id)


if __name__ == "__main__":
    unittest.main()
