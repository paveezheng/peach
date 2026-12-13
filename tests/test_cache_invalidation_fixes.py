"""目录索引免清空、后台写标记、迁移发现缓存与表级失效声明测试。"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from peach import (
    cover_repair,
    follow_backfill,
    follow_evidence,
    health,
    jav_browser,
    loudness_background,
    migrations,
    repository,
    upgrade_repairs,
    web_entity,
    web_review,
    web_router,
    web_state,
)
from support.ledger import fresh_ledger


class DirectoryIndexAndRevisionTests(unittest.TestCase):
    def test_logo_and_avatar_indexes_survive_cache_bust_while_keeping_ttl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = fresh_ledger(root)
            logos = root / "logos"
            avatars = root / "avatars"
            logos.mkdir()
            avatars.mkdir()
            (logos / "StudioA.img").write_bytes(b"img")
            (avatars / "performer-1.img").write_bytes(b"img")
            old_ns = time.time_ns() - 60 * 1_000_000_000
            os.utime(logos, ns=(old_ns, old_ns))
            os.utime(avatars, ns=(old_ns, old_ns))

            contract = web_state.WebContract(
                db_path, avatar_root=avatars, logo_root=logos, marks_root=root / "empty",
            )
            self.assertTrue(contract.has_logo("StudioA"))
            self.assertTrue(contract.has_entity_image("performer", 1))
            self.assertIn("logo-index", contract.revision_cache_keys)
            self.assertIn("avatar-root-index", contract.revision_cache_keys)

            with patch.object(contract, "_scan_logo_root", side_effect=AssertionError("logo rescan")), \
                    patch.object(contract, "_scan_avatar_root", side_effect=AssertionError("avatar rescan")):
                contract.cache_bust()
                self.assertTrue(contract.has_logo("StudioA"))
                self.assertTrue(contract.has_entity_image("performer", 1))

    def test_table_revisions_reads_ledger_revision_directly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = fresh_ledger(root)
            contract = web_state.WebContract(db_path)
            revisions = contract._table_revisions()
            self.assertIsInstance(revisions, dict)
            self.assertIn("asset", revisions)
            self.assertIn("asset_catalog", revisions)


class BackgroundWriteTaggingTests(unittest.TestCase):
    def test_background_entrypoints_mark_writing_in_background_and_restore_flag(self):
        seen: list[bool] = []
        wrapped = upgrade_repairs.UpgradeRepairs._background_job(
            lambda: seen.append(repository.writing_in_background())
        )
        wrapped()
        self.assertEqual(seen, [True])
        self.assertFalse(repository.writing_in_background())

        seen_loud: list[bool] = []
        idle = loudness_background.IdleLoudness(
            queue=SimpleNamespace(preferences=lambda: {"window": "always", "loudness_idle": False}, first=lambda: None),
            analyzer=SimpleNamespace(background_ready=lambda: False),
            locate=lambda _id: None,
            available=lambda: False,
        )
        idle.step = lambda: seen_loud.append(repository.writing_in_background())  # type: ignore[method-assign]
        idle._run_step()
        self.assertEqual(seen_loud, [True])
        self.assertFalse(repository.writing_in_background())

        # CoverRepair, FollowBackfill, FollowEvidence, JavBrowser all mark background writer
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = fresh_ledger(root)
            contract = web_state.WebContract(db_path)

            seen_cover: list[bool] = []
            cr = cover_repair.CoverRepair(
                root / "covers", root / "state", contract.database, root / "secrets",
            )
            cr._run_body = lambda: seen_cover.append(repository.writing_in_background())  # type: ignore[method-assign]
            cr._run()
            self.assertEqual(seen_cover, [True])
            self.assertFalse(repository.writing_in_background())

            seen_bf: list[bool] = []
            bf = follow_backfill.Backfill(contract.database)
            bf._run_body = lambda *a: seen_bf.append(repository.writing_in_background())  # type: ignore[method-assign]
            bf._run(follow_backfill.VIDEO, [], None, None, False)
            self.assertEqual(seen_bf, [True])
            self.assertFalse(repository.writing_in_background())

            seen_ev: list[bool] = []
            ev = follow_evidence.Reclaim(root / "sources", contract.database)
            ev._run_body = lambda: seen_ev.append(repository.writing_in_background())  # type: ignore[method-assign]
            ev._run()
            self.assertEqual(seen_ev, [True])
            self.assertFalse(repository.writing_in_background())

            seen_jb: list[bool] = []
            contract.downloads = SimpleNamespace(credentials=None)
            jb = jav_browser.JavBrowser(contract, search=lambda *_a, **_kw: [])
            jb.want_on_no_match = lambda: True  # type: ignore[method-assign]
            orig_tx = contract.database.write_transaction

            def spy_tx(*args, **kwargs):
                seen_jb.append(repository.writing_in_background())
                return orig_tx(*args, **kwargs)

            with patch.object(contract.database, "write_transaction", side_effect=spy_tx):
                jb._want_unmatched("ABC-123", complete=True)
            self.assertEqual(seen_jb, [True])
            self.assertFalse(repository.writing_in_background())


class MigrationDiscoverAndHealthTests(unittest.TestCase):
    def test_discover_caches_hashing_and_detects_edits_and_database_status_skips_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mig_dir = root / "migrations"
            mig_dir.mkdir()
            sql_file = mig_dir / "0001_init.sql"
            sql_file.write_text("CREATE TABLE demo(id INT);", encoding="utf-8")

            with patch.object(migrations.hashlib, "sha256", wraps=migrations.hashlib.sha256) as spy:
                first = migrations.discover(mig_dir)
                second = migrations.discover(mig_dir)
                self.assertEqual(spy.call_count, 1)
            self.assertEqual(first, second)

            sql_file.write_text("CREATE TABLE demo(id INT, name TEXT);", encoding="utf-8")
            updated = migrations.discover(mig_dir)
            self.assertNotEqual(updated[0].checksum, first[0].checksum)

            db_path = fresh_ledger(root)
            with patch.object(health, "inspect_schema", side_effect=AssertionError("must not inspect schema")):
                self.assertEqual(health.database_status(db_path), "available")


class PlayCountAndTableDeclarationTests(unittest.TestCase):
    def test_table_declarations_use_asset_catalog_and_preserve_cache_across_playback_updates(self):
        self.assertIn("asset_catalog", web_review.REVIEW_TABLES)
        self.assertNotIn("asset", web_review.REVIEW_TABLES)
        self.assertIn("asset_catalog", web_entity.INDEX_TABLES)
        self.assertNotIn("asset", web_entity.INDEX_TABLES)
        self.assertIn("asset", web_router.RELATED_UNREAD_TABLES)
        self.assertIn("asset_catalog", web_router.ENTITY_SHAPE_FEED_TABLES)
        self.assertIn("asset_catalog", web_router.SUGGEST_TABLES)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = fresh_ledger(root)
            contract = web_state.WebContract(
                db_path,
                cover_root=root / "covers",
                avatar_root=root / "avatars",
                logo_root=root / "logos",
                candidate_root=root / "generated",
                marks_root=root / "empty",
            )
            with contract.write_transaction() as conn:
                conn.execute(
                    "INSERT INTO entity(id,kind,canonical_name,normalized_name,created_at,updated_at) "
                    "VALUES(1,'performer','Alice','alice','2026-01-01','2026-01-01')"
                )
                conn.execute(
                    "INSERT INTO asset(id,location,path,name,medium,size,code,duration,play_count,first_seen) "
                    "VALUES(1,'local','R:\\Media\\ABC-001.mp4','ABC-001.mp4','video',100,'ABC-001',120,0,'2026-01-01')"
                )
                conn.execute(
                    "INSERT INTO asset_entity(asset_id,entity_id,role,source,first_seen_at,last_seen_at) "
                    "VALUES(1,1,'performer','scan','2026-01-01','2026-01-01')"
                )

            # Warm caches
            web_review.q_review(contract)
            web_entity.q_index(contract, "performers", limit=30)
            web_router._get_related(contract, {"id": "1", "limit": "12"})
            web_router._get_suggest(contract, {"q": "Ali"})
            web_router._get_entity_shapes(contract, {})

            # Playback-only update does not invalidate catalog-scoped caches
            with contract.write_transaction() as conn:
                conn.execute("UPDATE asset SET play_count = play_count + 1 WHERE id = 1")

            with patch.object(web_review, "read_candidates", side_effect=AssertionError("review recomputed")), \
                    patch.object(web_entity, "_index_rows", side_effect=AssertionError("index recomputed")), \
                    patch.object(web_router, "q_related", side_effect=AssertionError("related recomputed")), \
                    patch.object(web_router, "q_suggest", side_effect=AssertionError("suggest recomputed")), \
                    patch.object(web_router, "entity_shape_feed", side_effect=AssertionError("feed shapes recomputed")):
                web_review.q_review(contract)
                web_entity.q_index(contract, "performers", limit=30)
                web_router._get_related(contract, {"id": "1", "limit": "12"})
                web_router._get_suggest(contract, {"q": "Ali"})
                web_router._get_entity_shapes(contract, {})


if __name__ == "__main__":
    unittest.main()
