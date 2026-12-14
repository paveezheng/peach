"""HTTP 压缩缓存、图片强缓存/304、鉴权/迁移缓存、目录索引、后台标记与 media_io 优化测试。"""
from __future__ import annotations

import gzip
import importlib.util
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from peach import (
    access,
    artifact_rules,
    brand_marks,
    cover_artwork,
    media,
    media_io,
    migrations,
    repository,
    tunnel,
    web_state,
    web_stats,
)
from peach.config import PeachSettings
from peach.repository import MediaAsset
from support.ledger import fresh_ledger

HAS_DEPS = all(importlib.util.find_spec(name) for name in ("fastapi", "httpx"))
if HAS_DEPS:
    import httpx
    from starlette.middleware.gzip import GZipMiddleware
    from peach import routes_api, routes_auth, routes_pages
    from peach.api import create_app


def _settings(root: Path, page: Path, **overrides) -> PeachSettings:
    return PeachSettings(
        db_path=root / "ledger.db",
        token="secret",
        page_path=page,
        vendor_path=root / "vendor",
        allowed_media_roots=(root / "media",),
        snapshot_root=root / "snapshots",
        cover_root=root / "covers",
        poster_root=root / "posters",
        avatar_root=root / "avatars",
        logo_root=root / "logos",
        transcode_root=root / "transcodes",
        stream_root=root / "stream",
        photo_root=root / "photos",
        candidate_root=root / "generated",
        ffmpeg_root=root / "ffmpeg",
        follow_state_root=root / "state",
        taste_history_store=root / "taste.sqlite",
        taste_history_import_root=root / "taste-imports",
        taste_history_output_root=root / "taste-output",
        taste_history_manifest=root / "taste-manifest.json",
        configured=True,
        **overrides,
    )


@unittest.skipUnless(HAS_DEPS, "FastAPI/httpx 尚未安装")
class HttpCompressionAndRoutesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        for folder in ("dist", "css", "media", "snapshots", "covers", "posters", "avatars",
                       "logos", "transcodes", "stream", "photos", "generated", "state"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        (self.root / "css" / "01-base.css").write_text(
            "body{margin:0}\n" + "/* padding */\n" * 120, encoding="utf-8",
        )
        (self.root / "css" / "02-cards.css").write_text(".card{display:grid}\n", encoding="utf-8")
        (self.root / "dist" / "peach-app.js").write_text(
            "export const v = '" + "peach " * 400 + "';\n", encoding="utf-8",
        )
        (self.root / "dist" / "peach-app.css").write_text(".a{}\n", encoding="utf-8")
        (self.root / "dist" / "peach-pages.js").write_text("export {};\n", encoding="utf-8")
        (self.root / "dist" / "peach-pages.css").write_text(".p{}\n", encoding="utf-8")
        page = self.root / "index.html"
        page.write_text("<!doctype html><title>Peach</title>", encoding="utf-8")
        fresh_ledger(self.root)
        self.settings = _settings(self.root, page)
        self.app = create_app(self.settings)
        self.addCleanup(self.app.state.http_transport.close)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver",
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_gzip_middleware_uses_level_4_and_32k_thread_threshold(self):
        gzip_mw = next((mw for mw in self.app.user_middleware if mw.cls is GZipMiddleware), None)
        self.assertIsNotNone(gzip_mw)
        self.assertEqual(gzip_mw.kwargs.get("compresslevel"), 4)
        self.assertEqual(gzip_mw.kwargs.get("minimum_size"), 1024)
        self.assertEqual(gzip_mw.kwargs.get("thread_minimum_size"), 32768)

    async def test_app_css_caches_merged_and_gzipped_bytes_until_partition_changes(self):
        with patch.object(routes_pages.gzip, "compress", wraps=gzip.compress) as spy:
            first = await self.client.get("/app.css?t=secret", headers={"Accept-Encoding": "gzip"})
            second = await self.client.get("/app.css?t=secret", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(first.status_code, 200)
            self.assertEqual(second.status_code, 200)
            self.assertEqual(first.headers.get("content-encoding"), "gzip")
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(spy.call_args.kwargs.get("compresslevel"), 4)

            not_modified = await self.client.get(
                "/app.css?t=secret",
                headers={"Accept-Encoding": "gzip", "If-None-Match": first.headers["etag"]},
            )
            self.assertEqual(not_modified.status_code, 304)
            self.assertEqual(spy.call_count, 1)

            part = self.root / "css" / "02-cards.css"
            part.write_text(".card{display:flex}\n", encoding="utf-8")
            updated = await self.client.get(
                "/app.css?t=secret",
                headers={"Accept-Encoding": "gzip", "If-None-Match": first.headers["etag"]},
            )
            self.assertEqual(updated.status_code, 200)
            self.assertIn(".card{display:flex}", updated.text)
            self.assertEqual(spy.call_count, 2)

    async def test_gzipped_bundle_singleflights_concurrent_compression(self):
        target = self.root / "dist" / "peach-app.js"
        st = target.stat()
        with routes_pages._GZIP_LOCK:
            routes_pages._GZIPPED.pop(str(target), None)
        started = threading.Event()
        release = threading.Event()
        calls = 0
        real_compress = gzip.compress

        def slow_compress(data, **kwargs):
            nonlocal calls
            calls += 1
            started.set()
            release.wait(2)
            return real_compress(data, **kwargs)

        results: list[bytes] = []
        with patch.object(routes_pages.gzip, "compress", side_effect=slow_compress):
            t1 = threading.Thread(target=lambda: results.append(routes_pages._gzipped(target, st)))
            t1.start()
            self.assertTrue(started.wait(2))
            t2 = threading.Thread(target=lambda: results.append(routes_pages._gzipped(target, st)))
            t2.start()
            time.sleep(0.05)
            release.set()
            t1.join(2)
            t2.join(2)
        self.assertEqual(calls, 1)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])

    async def test_setup_assets_allowlist_is_public_and_supports_304(self):
        served = await self.client.get("/setup-assets/macbook.png")
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served.headers["content-type"], "image/png")
        self.assertEqual(served.headers["cache-control"], "public, max-age=86400")
        cached = await self.client.get(
            "/setup-assets/macbook.png", headers={"If-None-Match": served.headers["etag"]},
        )
        self.assertEqual(cached.status_code, 304)
        for denied in ("README.md", "..%2fpeach-logo.png", "unknown.webp"):
            res = await self.client.get(f"/setup-assets/{denied}")
            self.assertEqual(res.status_code, 404, denied)

    async def test_bootstrap_aggregates_sources_settings_libraries_and_tutorial(self):
        unauth = await self.client.get("/api/bootstrap")
        self.assertEqual(unauth.status_code, 401)
        boot = await self.client.get("/api/bootstrap?t=secret")
        self.assertEqual(boot.status_code, 200)
        payload = boot.json()
        self.assertEqual(set(payload.keys()), {"sources", "settings", "libraries", "tutorial_progress"})
        self.assertEqual(payload["sources"], (await self.client.get("/api/sources?t=secret")).json())
        self.assertEqual(payload["settings"], (await self.client.get("/api/settings?t=secret")).json())
        self.assertEqual(payload["libraries"], (await self.client.get("/api/libraries?t=secret")).json())
        self.assertEqual(
            payload["tutorial_progress"],
            (await self.client.get("/api/tutorial-progress?t=secret")).json(),
        )

    async def test_large_cached_json_aggregate_reuses_serialized_and_gzipped_bytes(self):
        contract = self.app.state.web_contract
        big_payload = {"items": [{"code": f"ABC-{i:04d}", "title": "作品样本" * 8} for i in range(600)]}
        stored = contract.cached("big-review-test", lambda: big_payload)
        self.assertIs(stored, big_payload)
        self.assertTrue(contract.is_cached_object(big_payload))

        with patch.object(routes_api.json, "dumps", wraps=routes_api.json.dumps) as dumps_spy, \
                patch.object(routes_api.gzip, "compress", wraps=gzip.compress) as gz_spy:
            r1 = routes_api._json(big_payload, contract=contract, accepts_gzip=True)
            r2 = routes_api._json(big_payload, contract=contract, accepts_gzip=True)
            r3 = routes_api._json(big_payload, contract=contract, accepts_gzip=False)
        self.assertEqual(dumps_spy.call_count, 1)
        self.assertEqual(gz_spy.call_count, 1)
        self.assertEqual(r1.headers.get("content-encoding"), "gzip")
        self.assertEqual(r1.body, r2.body)
        self.assertEqual(gzip.decompress(r1.body), r3.body)

    async def test_item_cover_restore_is_sync_endpoint(self):
        import inspect
        self.assertFalse(inspect.iscoroutinefunction(routes_api.item_cover_restore))


@unittest.skipUnless(HAS_DEPS, "FastAPI/httpx 尚未安装")
class MediaCachingAnd304Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        for folder in ("dist", "css", "media", "snapshots", "covers", "posters", "avatars",
                       "logos", "transcodes", "stream", "photos", "generated", "state"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        page = self.root / "index.html"
        page.write_text("<!doctype html>", encoding="utf-8")
        fresh_ledger(self.root)
        self.settings = _settings(self.root, page)
        self.app = create_app(self.settings)
        self.addCleanup(self.app.state.http_transport.close)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver",
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_versioned_cover_and_logo_emit_immutable_and_support_304(self):
        cover_file = self.root / "covers" / "ABC-123.jpg"
        cover_file.write_bytes(b"\xff\xd8\xff\xd9")
        cover_ver = f"{cover_file.stat().st_mtime_ns:x}"

        # Unversioned keeps private, no-cache
        plain = await self.client.get("/cover?code=ABC-123&t=secret")
        self.assertEqual(plain.status_code, 200)
        self.assertEqual(plain.headers["cache-control"], "private, no-cache")

        # Mismatched ?v= stays private, no-cache
        stale = await self.client.get("/cover?code=ABC-123&v=deadbeef&t=secret")
        self.assertEqual(stale.headers["cache-control"], "private, no-cache")

        # Matching ?v= emits immutable
        imm = await self.client.get(f"/cover?code=ABC-123&v={cover_ver}&t=secret")
        self.assertEqual(imm.status_code, 200)
        self.assertEqual(imm.headers["cache-control"], "private, max-age=31536000, immutable")
        reval = await self.client.get(
            f"/cover?code=ABC-123&v={cover_ver}&t=secret",
            headers={"If-None-Match": imm.headers["etag"]},
        )
        self.assertEqual(reval.status_code, 304)

        # Logo: unversioned public, no-cache + 304; versioned public immutable
        logo_file = self.root / "logos" / "StudioOne.img"
        logo_file.write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.root / "logos" / "StudioOne.img.ct").write_text("image/png", encoding="utf-8")
        logo_ver = f"{logo_file.stat().st_mtime_ns:x}"

        logo_plain = await self.client.get("/logo?studio=StudioOne&t=secret")
        self.assertEqual(logo_plain.status_code, 200)
        self.assertEqual(logo_plain.headers["cache-control"], "public, no-cache")
        logo_304 = await self.client.get(
            "/logo?studio=StudioOne&t=secret",
            headers={"If-None-Match": logo_plain.headers["etag"]},
        )
        self.assertEqual(logo_304.status_code, 304)

        logo_imm = await self.client.get(f"/logo?studio=StudioOne&v={logo_ver}&t=secret")
        self.assertEqual(logo_imm.status_code, 200)
        self.assertEqual(logo_imm.headers["cache-control"], "public, max-age=31536000, immutable")

    async def test_site_mark_and_subtitle_track_return_304_on_etag_match(self):
        mark = await self.client.get("/site-mark?source=javdb&t=secret")
        self.assertEqual(mark.status_code, 200)
        self.assertEqual(mark.headers["cache-control"], "public, no-cache")
        mark_304 = await self.client.get(
            "/site-mark?source=javdb&t=secret",
            headers={"If-None-Match": mark.headers["etag"]},
        )
        self.assertEqual(mark_304.status_code, 304)

        # Subtitle track 304
        with self.app.state.database.write_transaction() as conn:
            conn.execute(
                "INSERT INTO asset(id,location,path,name,medium) VALUES(1,'local','R:/a.mp4','a.mp4','video')"
            )
        from peach import subtitle_memory
        mem = subtitle_memory.SubtitleMemory(self.root / "state" / "player-subtitles", "item:1")
        saved = mem.patch({
            "selected": "file:zh",
            "track": {"key": "file:zh", "name": "中文", "text": "WEBVTT\n\n00:00.000 --> 00:01.000\n你好\n"},
        })
        fname = saved["tracks"][0]["file"]
        track = await self.client.get(f"/api/subtitles/memory/track/{fname}?video=item:1&t=secret")
        self.assertEqual(track.status_code, 200)
        track_304 = await self.client.get(
            f"/api/subtitles/memory/track/{fname}?video=item:1&t=secret",
            headers={"If-None-Match": track.headers["etag"]},
        )
        self.assertEqual(track_304.status_code, 304)


class HelperAndIoCachingTests(unittest.TestCase):
    def test_brand_marks_cover_artwork_and_artifact_rules_caches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            # brand_marks.find caches directory scan
            marks = root / "marks"
            marks.mkdir()
            (marks / "Alpha.png").write_bytes(b"png")
            with patch.object(brand_marks.os, "scandir", wraps=os.scandir) as scan_spy:
                self.assertEqual(brand_marks.find("alpha", marks), marks / "Alpha.png")
                self.assertEqual(brand_marks.find("ALPHA", marks), marks / "Alpha.png")
                self.assertEqual(scan_spy.call_count, 1)

            # cover_artwork.has_javdb_source caches .scraping.json parses
            cover = root / "ABC-1.jpg"
            cover.write_bytes(b"jpg")
            sidecar = root / "ABC-1.scraping.json"
            sidecar.write_text(json.dumps({"source": "javdb"}), encoding="utf-8")
            with patch.object(cover_artwork.json, "loads", wraps=json.loads) as loads_spy:
                self.assertTrue(cover_artwork.has_javdb_source(cover))
                self.assertTrue(cover_artwork.has_javdb_source(cover))
                self.assertEqual(loads_spy.call_count, 1)
            sidecar.write_text(json.dumps({"source": "javdb", "watermarked": True}), encoding="utf-8")
            self.assertFalse(cover_artwork.has_javdb_source(cover))

            # artifact_rules.read_rule caches .rule reads
            derived = root / "thumb.webp"
            derived.write_bytes(b"webp")
            artifact_rules.remember(derived, source=cover)
            with patch.object(artifact_rules.json, "loads", wraps=json.loads) as rule_spy:
                self.assertTrue(artifact_rules.current(derived, source=cover))
                self.assertTrue(artifact_rules.current(derived, source=cover))
                self.assertEqual(rule_spy.call_count, 1)

    def test_access_load_tunnel_running_and_sessions_lazy_client_info(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            policy_path = root / "access.json"
            saved = access.save(policy_path, "very-secret-pw")
            with patch.object(access.json, "loads", wraps=json.loads) as loads_spy:
                p1 = access.load(policy_path)
                p2 = access.load(policy_path)
                self.assertEqual(loads_spy.call_count, 1)
            self.assertEqual(p1["revision"], saved["revision"])
            p1["mode"] = "mutated"
            self.assertEqual(p2["mode"], "password")
            self.assertEqual(access.load(policy_path)["mode"], "password")

            # Sessions.check skips client_info when within ACTIVITY_INTERVAL
            sessions = access.Sessions(access.sessions_path(policy_path))
            token, _ = access.issue(saved, 1, sessions, device="Chrome · Linux", network="loopback")
            called = 0

            def client_info():
                nonlocal called
                called += 1
                return {"device": "Firefox · Linux", "network": "loopback", "remote": False}

            self.assertTrue(access.valid_session(saved, token, sessions, client_info=client_info))
            self.assertEqual(called, 0)

            # TunnelManager.is_running() does zero disk IO when stopped
            mgr = tunnel.TunnelManager(root / "tunnel-state", root / "tunnel-logs")
            with patch.object(tunnel, "_read_state", side_effect=AssertionError("must not read disk")):
                self.assertFalse(tunnel.running(mgr))

    def test_migrations_discover_caches_file_reads_and_detects_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp).resolve()
            f1 = mig_dir / "0001_init.sql"
            f1.write_text("CREATE TABLE t1(id INT);", encoding="utf-8")
            with patch.object(migrations.hashlib, "sha256", wraps=migrations.hashlib.sha256) as hash_spy:
                first = migrations.discover(mig_dir)
                second = migrations.discover(mig_dir)
                self.assertEqual(hash_spy.call_count, 1)
            self.assertEqual(first, second)
            f1.write_text("CREATE TABLE t1(id INT, extra TEXT);", encoding="utf-8")
            updated = migrations.discover(mig_dir)
            self.assertNotEqual(updated[0].checksum, first[0].checksum)

    def test_web_state_directory_indexes_survive_cache_bust_and_cache_avatar_focus(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = fresh_ledger(root)
            logos = root / "logos"
            avatars = root / "avatars"
            snapshots = root / "snapshots"
            posters = root / "posters"
            for d in (logos, avatars, snapshots, posters):
                d.mkdir()
            (logos / "S1.img").write_bytes(b"img")
            (avatars / "performer-1.img").write_bytes(b"img")
            face_file = avatars / "performer-1.face.json"
            face_file.write_text(json.dumps({
                "ratio": 1.0,
                "px": [400, 400],
                "face": {"cx": 0.5, "cy": 0.25, "w": 0.2, "h": 0.2, "score": 0.9},
                "focus": {"axis": "y", "pct": 25},
            }), encoding="utf-8")
            snap_file = snapshots / "10.jpg"
            snap_file.write_bytes(b"jpg")
            (posters / "10_4.jpg").write_bytes(b"jpg")
            old_ns = time.time_ns() - 60 * 1_000_000_000
            for target in (logos, avatars, snapshots, posters, face_file, snap_file):
                os.utime(target, ns=(old_ns, old_ns))

            contract = web_state.WebContract(
                db_path,
                snapshot_root=snapshots,
                avatar_root=avatars,
                logo_root=logos,
                marks_root=root / "empty-marks",
                poster_root=posters,
            )
            self.assertTrue(contract.has_logo("S1"))
            self.assertTrue(contract.has_entity_image("performer", 1))
            self.assertTrue(contract.has_snapshot(str(snap_file)))
            self.assertTrue(contract.has_local_poster(10))

            with patch.object(contract, "_scan_logo_root", side_effect=AssertionError("logo rescan")), \
                    patch.object(contract, "_scan_avatar_root", side_effect=AssertionError("avatar rescan")), \
                    patch.object(contract, "_scan_snapshot_root", side_effect=AssertionError("snapshot rescan")), \
                    patch.object(contract, "_scan_poster_root", side_effect=AssertionError("poster rescan")):
                contract.cache_bust()
                self.assertTrue(contract.has_logo("S1"))
                self.assertTrue(contract.has_entity_image("performer", 1))
                self.assertTrue(contract.has_snapshot(str(snap_file)))
                self.assertTrue(contract.has_local_poster(10))

            # avatar_focus caches .face.json parse and skips absent files when settled
            with patch.object(web_state.json, "loads", wraps=json.loads) as loads_spy:
                f1 = contract.avatar_focus("performer", 1)
                f2 = contract.avatar_focus("performer", 1)
                self.assertIsNotNone(f1)
                self.assertEqual(f1, f2)
                self.assertEqual(loads_spy.call_count, 1)
                self.assertIsNone(contract.avatar_focus("performer", 999))
                self.assertEqual(loads_spy.call_count, 1)

            # _table_revisions reads ledger_revision directly
            revs = contract._table_revisions()
            self.assertIsInstance(revs, dict)

    def test_background_wrappers_set_writing_in_background(self):
        from peach import upgrade_repairs, loudness_background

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

    def test_media_io_bounded_reuses_pool_and_short_circuits_local_thumbnails(self):
        # 首次调用按需拉起池内工作线程，后续调用必须复用池线程、不再新建 OS 线程。
        self.assertEqual(media_io.bounded("pool-test", lambda x: x + 1, 0), 1)
        with patch.object(threading, "Thread", side_effect=AssertionError("must reuse pool")):
            for i in range(5):
                self.assertEqual(media_io.bounded("pool-test", lambda x: x + 1, i), i + 1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            snaps = root / "snapshots"
            snaps.mkdir()
            snap = snaps / "7.jpg"
            snap.write_bytes(b"thumb")
            backend = media.FilesystemBackend([root / "media"], snaps)
            _ = backend.snapshot_root  # prime root resolution
            with patch.object(media_io, "bounded", side_effect=AssertionError("local thumb must bypass bounded")):
                located, st = backend.located(MediaAsset(7, str(root / "media" / "7.mp4"), str(snap)), thumbnail=True)
            self.assertEqual(located, snap)
            self.assertIsNotNone(st)

    def test_volume_usage_local_statvfs_and_fuse_dedup(self):
        self.assertEqual(web_stats.STORAGE_CACHE_TTL, 300)
        with tempfile.TemporaryDirectory() as tmp:
            local_dir = Path(tmp).resolve()
            if os.name == "posix" and media_io.is_local_non_fuse(local_dir):
                with patch.object(media_io.subprocess, "run", side_effect=AssertionError("must not spawn")):
                    usage = media_io.volume_usage(local_dir, system=False)
                self.assertTrue(usage["online"])
                self.assertGreater(usage["total"], 0)

            # Deduplicate multiple libraries pointing to the same FUSE mountpoint
            calls: list[Path] = []

            def fake_volume(path, *, system, timeout):
                calls.append(path)
                return {"online": True, "free": 10, "total": 100, "device": 999}

            def fake_mount_info(path):
                text = os.fspath(path)
                if text.startswith("/mnt/clouddrive"):
                    return ("/mnt/clouddrive", "0:99", "fuse.clouddrive")
                return ("/", "252:0", "ext4")

            declarations = {
                "115": ("/mnt/clouddrive/115/libA", "/mnt/clouddrive/115/libB"),
                "pikpak": ("/mnt/clouddrive/pikpak/libC",),
            }
            with patch.object(web_stats, "LOCATION_ROOT_DECLARATIONS", declarations), \
                    patch.object(web_stats, "system_volume", return_value=Path("/")), \
                    patch.object(web_stats, "translate_ledger_path", side_effect=lambda v: Path(v)), \
                    patch.object(media_io, "mount_info", side_effect=fake_mount_info), \
                    patch.object(web_stats, "volume_usage", side_effect=fake_volume):
                rows = web_stats._storage_volumes()
            # 1 probe for system (/), 1 deduplicated probe for all 3 CloudDrive FUSE roots!
            self.assertEqual(len(calls), 2)
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(row["online"] for row in rows))


@unittest.skipUnless(HAS_DEPS, "FastAPI/httpx 尚未安装")
class Http100xWireBootSseBulkheadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        for folder in ("dist", "css", "media", "snapshots", "covers", "posters", "avatars",
                       "logos", "transcodes", "stream", "photos", "generated", "state"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        (self.root / "css" / "01-base.css").write_text(
            "body{margin:0}\n" + "/* padding */\n" * 120, encoding="utf-8",
        )
        (self.root / "dist" / "peach-app.js").write_text(
            "export const v = '" + "peach " * 400 + "';\n", encoding="utf-8",
        )
        (self.root / "dist" / "peach-app.css").write_text(".a{color:#fff}\n" * 80, encoding="utf-8")
        (self.root / "dist" / "peach-pages.js").write_text("export {};\n", encoding="utf-8")
        (self.root / "dist" / "peach-pages.css").write_text(".p{}\n", encoding="utf-8")
        (self.root / "board.css").write_text(".board{}\n" * 40, encoding="utf-8")
        page = self.root / "index.html"
        page.write_text(
            '<!doctype html><html><head>'
            '<link rel="stylesheet" href="/dist/peach-app.css">'
            '<link rel="stylesheet" href="/app.css">'
            '<script type="module" src="/dist/peach-app.js"></script>'
            '</head><body><div id="app"></div></body></html>',
            encoding="utf-8",
        )
        fresh_ledger(self.root)
        self.settings = _settings(self.root, page)
        self.app = create_app(self.settings)
        self.addCleanup(self.app.state.http_transport.close)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver",
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_cacheable_apis_emit_etag_304_zstd_and_l1_hit_while_secrets_keep_no_store(self):
        import compression.zstd as zstd

        with self.app.state.database.write_transaction() as conn:
            for idx in range(1, 35):
                conn.execute(
                    "INSERT INTO asset(id,location,path,name,medium) VALUES(?,?,?,?,?)",
                    (idx, "local", f"R:/video_{idx}.mp4", f"video_{idx:03d} " + "样本" * 12, "video"),
                )
        self.app.state.web_contract.cache_bust()

        # Cold GET with Accept-Encoding: zstd, gzip -> 200 + ETag + zstd + private, no-cache
        first = await self.client.get(
            "/api/items?limit=60&t=secret",
            headers={"Accept-Encoding": "zstd, gzip"},
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers.get("cache-control"), "private, no-cache")
        self.assertIn("Accept-Encoding", first.headers.get("vary", ""))
        etag = first.headers.get("etag")
        self.assertTrue(etag and etag.startswith('"'))
        self.assertEqual(first.headers.get("content-encoding"), "zstd")
        raw_json = zstd.decompress(first.read()) if first.read().startswith(b"\x28\xb5\x2f\xfd") else first.content
        decoded = json.loads(raw_json)
        self.assertEqual(decoded["total"], 34)

        # Warm L1 hit + 304 Not Modified: zero dispatch_api_get calls!
        with patch.object(routes_api.web_contract, "dispatch_api_get", side_effect=AssertionError("L1 must hit")):
            reval = await self.client.get(
                "/api/items?limit=60&t=secret",
                headers={"Accept-Encoding": "zstd, gzip", "If-None-Match": etag},
            )
            warm = await self.client.get(
                "/api/items?limit=60&t=secret",
                headers={"Accept-Encoding": "zstd, gzip"},
            )
        self.assertEqual(reval.status_code, 304)
        self.assertEqual(reval.content, b"")
        self.assertEqual(reval.headers.get("etag"), etag)
        self.assertEqual(warm.status_code, 200)
        self.assertEqual(warm.headers.get("etag"), etag)

        # Cacheable aggregate endpoints also emit strong ETag + 304
        for path in ("/api/entity/shapes", "/api/facets", "/api/bootstrap", "/api/index"):
            res = await self.client.get(f"{path}?t=secret", headers={"Accept-Encoding": "zstd"})
            self.assertEqual(res.status_code, 200, path)
            self.assertEqual(res.headers.get("cache-control"), "private, no-cache", path)
            self.assertTrue(res.headers.get("etag"), path)
            r304 = await self.client.get(f"{path}?t=secret", headers={"If-None-Match": res.headers["etag"]})
            self.assertEqual(r304.status_code, 304, path)

        # Sensitive / dynamic endpoints strictly keep Cache-Control: no-store
        for secret_path in ("/api/ai-library/connections?t=secret", "/api/follow/credentials?t=secret", "/healthz"):
            resp = await self.client.get(secret_path)
            self.assertIn("no-store", resp.headers.get("cache-control", ""), secret_path)

    async def test_items_daily_sort_wire_version_and_l1_invalidate_across_midnight(self):
        from peach import web_router

        contract = self.app.state.web_contract
        with self.app.state.database.write_transaction() as conn:
            for idx in range(1, 12):
                conn.execute(
                    "INSERT INTO asset(id,location,path,name,medium) VALUES(?,?,?,?,?)",
                    (idx, "local", f"R:/daily_{idx}.mp4", f"daily_{idx:02d}", "video"),
                )
        contract.cache_bust()

        with patch.object(web_router, "daily_ordinal", return_value=739700):
            v_day1_default = web_router.route_wire_version(contract, "/api/items", {})
            v_day1_daily = web_router.route_wire_version(contract, "/api/items", {"sort": "daily"})
            v_day1_new = web_router.route_wire_version(contract, "/api/items", {"sort": "new"})
            r_day1 = await self.client.get("/api/items?sort=daily&limit=10&t=secret")
            self.assertEqual(r_day1.status_code, 200)
            etag_day1 = r_day1.headers["etag"]

        with patch.object(web_router, "daily_ordinal", return_value=739701):
            v_day2_default = web_router.route_wire_version(contract, "/api/items", {})
            v_day2_daily = web_router.route_wire_version(contract, "/api/items", {"sort": "daily"})
            v_day2_new = web_router.route_wire_version(contract, "/api/items", {"sort": "new"})
            self.assertNotEqual(v_day1_default, v_day2_default)
            self.assertNotEqual(v_day1_daily, v_day2_daily)
            self.assertEqual(v_day1_new, v_day2_new)

            # Crossing midnight must miss L1 and re-dispatch instead of returning stale 304
            with patch.object(routes_api.web_contract, "dispatch_api_get", wraps=routes_api.web_contract.dispatch_api_get) as spy:
                await self.client.get(
                    "/api/items?sort=daily&limit=10&t=secret",
                    headers={"If-None-Match": etag_day1},
                )
            self.assertEqual(spy.call_count, 1)

    async def test_boot_shell_inlines_escaped_bootstrap_versioned_immutable_assets_and_preloads(self):
        # Inject '</script><img src=x>' into inline sources payload to verify HTML-safe \u003c escaping
        from peach import web_entry
        real_sources = web_entry.sources_payload

        def xss_sources(req):
            data = dict(real_sources(req))
            data["xss_probe"] = "</script><img src=x>"
            return data

        with patch.object(web_entry, "sources_payload", side_effect=xss_sources):
            shell = await self.client.get(
                "/?t=secret", headers={"Accept-Encoding": "zstd, gzip"}, follow_redirects=True,
            )
        self.assertEqual(shell.status_code, 200)
        self.assertIn("no-store", shell.headers.get("cache-control", ""))
        html = shell.text
        self.assertIn('<script type="application/json" id="peach-bootstrap">', html)
        self.assertIn('<link rel="modulepreload" href="/dist/peach-app.js?v=', html)
        self.assertNotIn('rel="preload" href="/api/entity/shapes"', html)
        self.assertNotIn("</script><img src=x>", html)

        # Extract and validate inline bootstrap JSON schema
        marker = '<script type="application/json" id="peach-bootstrap">'
        start = html.index(marker) + len(marker)
        end = html.index("</script>", start)
        boot_json = json.loads(html[start:end])
        self.assertEqual(boot_json["sources"]["xss_probe"], "</script><img src=x>")
        self.assertEqual(
            set(boot_json.keys()),
            {"sources", "settings", "libraries", "tutorial_progress", "configurable", "result_versions"},
        )

        # Matching ?v= emits immutable, unversioned or mismatched stays no-cache
        import re
        match = re.search(r'/dist/peach-app\.js\?v=([0-9a-f-]+)', html)
        self.assertIsNotNone(match)
        ver = match.group(1)
        imm = await self.client.get(f"/dist/peach-app.js?v={ver}&t=secret", headers={"Accept-Encoding": "zstd"})
        self.assertEqual(imm.status_code, 200)
        self.assertEqual(imm.headers.get("cache-control"), "private, max-age=31536000, immutable")
        self.assertEqual(imm.headers.get("content-encoding"), "zstd")

        plain = await self.client.get("/dist/peach-app.js?t=secret")
        self.assertEqual(plain.headers.get("cache-control"), "no-cache")
        stale = await self.client.get("/dist/peach-app.js?v=deadbeef&t=secret")
        self.assertEqual(stale.headers.get("cache-control"), "no-cache")

    async def test_sse_event_bus_emits_baseline_pushes_immediately_and_dedups_throttled_noop(self):
        import asyncio
        contract = self.app.state.web_contract

        class _FakeReq:
            async def is_disconnected(self):
                return False

        received: list[dict] = []

        async def collect():
            async for chunk in contract.events.stream(
                contract,
                _FakeReq(),
                include_task_notices=True,
                heartbeat_seconds=30.0,
                reconcile_seconds=30.0,
                coalesce_seconds=0.01,
                max_events=2,
            ):
                if chunk.startswith(b"data: "):
                    received.append(json.loads(chunk[6:].strip()))

        task = asyncio.create_task(collect())
        for _ in range(50):
            if received:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(len(received), 1)
        first = received[0]
        for field in ("ok", "result_versions", "ingest_notices", "busy", "running_tasks",
                      "task_notices", "tasks_seq", "notices_seq", "migration_seq", "seq"):
            self.assertIn(field, first)

        # Triggering a task run wakes SSE immediately with incremented tasks_seq
        run = contract.task_runs.start("batch", trigger="manual")
        self.assertIsNotNone(run)
        await asyncio.wait_for(task, timeout=2.0)
        self.assertEqual(len(received), 2)
        self.assertGreater(received[1]["tasks_seq"], first["tasks_seq"])
        self.assertTrue(received[1]["busy"])
        contract.task_runs.finish(run.id, "succeeded")

    async def test_healthz_reuses_pooled_connection_and_single_database_inspection(self):
        from peach import api as api_mod
        with patch.object(sqlite3, "connect", side_effect=AssertionError("healthz must reuse pooled read_connection")), \
                patch.object(api_mod, "inspect_database", wraps=api_mod.inspect_database) as inspect_spy:
            resp = await self.client.get("/healthz")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["ok"], True)
        self.assertEqual(inspect_spy.call_count, 1)

    async def test_bulkhead_fast_local_pool_stays_responsive_under_external_pool_saturation(self):
        import asyncio
        from peach import executors

        gate = threading.Event()
        entered = threading.Event()
        started_count = 0
        lock = threading.Lock()

        def block_external():
            nonlocal started_count
            with lock:
                started_count += 1
                if started_count >= executors.EXTERNAL_NET_THREADS:
                    entered.set()
            gate.wait(3.0)

        hog_tasks = [
            asyncio.create_task(executors.run_in_external_net(block_external))
            for _ in range(executors.EXTERNAL_NET_THREADS)
        ]
        try:
            await asyncio.to_thread(entered.wait, 2.0)
            t0 = time.perf_counter()
            val = await executors.run_in_fast_local(lambda: 42)
            elapsed = time.perf_counter() - t0
            self.assertEqual(val, 42)
            self.assertLess(elapsed, 0.25)
        finally:
            gate.set()
            await asyncio.gather(*hog_tasks)

    async def test_require_auth_cookie_cache_and_instant_revocation(self):
        import inspect
        self.assertTrue(inspect.iscoroutinefunction(routes_auth.require_auth))
        policy_path = self.root / "state" / "access.json"
        saved = access.save(policy_path, "strong-pass-123")
        sessions = access.Sessions(access.sessions_path(policy_path))
        token, _ = access.issue(saved, 1, sessions, device="Chrome", network="loopback")
        ok, _ = access.verify_request_cookie(policy_path, "", token)
        self.assertTrue(ok)

        # Warm path hits verified cookie LRU without calling valid_session / HMAC / disk reads
        with patch.object(access, "valid_session", side_effect=AssertionError("verified cookie LRU must hit")):
            ok2, _ = access.verify_request_cookie(policy_path, "", token)
        self.assertTrue(ok2)

        # Instant revocation on session revoke
        rows = sessions.rows(saved["revision"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(sessions.revoke(saved["revision"], session_id=rows[0]["id"]), 1)
        ok3, _ = access.verify_request_cookie(policy_path, "", token)
        self.assertFalse(ok3)

        # Instant revocation on password/policy save
        token2, _ = access.issue(saved, 1, sessions, device="Chrome", network="loopback")
        self.assertTrue(access.verify_request_cookie(policy_path, "", token2)[0])
        access.save(policy_path, "new-pass-456")
        self.assertFalse(access.verify_request_cookie(policy_path, "", token2)[0])

    def test_m5_nested_snapshot_bucket_cache_and_d6_entity_shape_narrowing(self):
        from peach import web_router

        contract = self.app.state.web_contract
        bucket = self.root / "snapshots" / "115" / "ab"
        bucket.mkdir(parents=True, exist_ok=True)
        snap = bucket / "abc123.jpg"
        snap.write_bytes(b"\xff\xd8\xff\xd9")
        old_ns = time.time_ns() - 60 * 1_000_000_000
        os.utime(bucket, ns=(old_ns, old_ns))
        os.utime(snap, ns=(old_ns, old_ns))

        # M5: local nested bucket path resolves cleanly and bypasses media_io.bounded
        with patch.object(media_io, "bounded", side_effect=AssertionError("nested local snapshot must bypass bounded")):
            self.assertEqual(contract.snapshot_file(str(snap)), snap)
            self.assertEqual(contract.snapshot_file(str(snap)), snap)
            self.assertIsNone(contract.snapshot_file(str(bucket / "missing.jpg")))
        # Non-snapshot_root external path still falls back safely through media_io.bounded
        outside = self.root / "covers" / "outside.jpg"
        outside.write_bytes(b"x")
        self.assertEqual(contract.snapshot_file(str(outside)), outside)

        # D6: ENTITY_SHAPE_REST_TABLES excludes unrelated tables like play_count / asset_tag
        self.assertEqual(
            web_router.ENTITY_SHAPE_REST_TABLES,
            ("asset_catalog", "asset_entity", "entity", "entity_alias",
             "entity_classification", "performer_profile", "entity_external_ref"),
        )
        with contract.database.write_transaction() as conn:
            conn.execute(
                "INSERT INTO asset(id,location,path,name,medium) VALUES(901,'local','R:/p.mp4','p.mp4','video')"
            )
        contract.cache_bust()
        v_before = web_router.route_wire_version(contract, "/api/entity/shapes", {})
        with contract.database.write_transaction() as conn:
            conn.execute("UPDATE asset SET play_count=play_count+1 WHERE id=901")
        contract.cache_bust()
        v_after_play = web_router.route_wire_version(contract, "/api/entity/shapes", {})
        self.assertEqual(v_before, v_after_play)
        with contract.database.write_transaction() as conn:
            conn.execute(
                "INSERT INTO entity(kind,canonical_name,normalized_name,created_at,updated_at) "
                "VALUES('performer','TestStar','teststar','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')"
            )
        contract.cache_bust()
        v_after_entity = web_router.route_wire_version(contract, "/api/entity/shapes", {})
        self.assertNotEqual(v_before, v_after_entity)

    def test_task_control_o1_cleanup_throttled_prune_and_loudness_queue_cache(self):
        from peach import loudness_background, task_control

        contract = self.app.state.web_contract
        run = contract.task_runs.start("batch", trigger="manual")
        self.assertIsNotNone(run)
        ctrl_root = task_control._root(self.settings.db_path)
        ctrl_root.mkdir(parents=True, exist_ok=True)
        obs = ctrl_root / f"{run.id}.observed.json"
        res = ctrl_root / f"{run.id}.resources.json"
        obs.write_text("{}", encoding="utf-8")
        res.write_text("{}", encoding="utf-8")

        # finish() unlinks observed/resources in O(1) without scanning task-controls/
        with patch.object(task_control, "prune_controls", side_effect=AssertionError("finish must not glob")):
            self.assertTrue(contract.task_runs.finish(run.id, "succeeded"))
        self.assertFalse(obs.exists())
        self.assertFalse(res.exists())

        # prune_controls_throttled skips redundant scans within min_interval
        task_control.prune_controls(contract.task_runs)
        with patch.object(task_control, "prune_controls", side_effect=AssertionError("throttled must skip")):
            self.assertEqual(task_control.prune_controls_throttled(contract.task_runs, min_interval=60.0), 0)

        # LoudnessQueue caches read path lock-free and refreshes immediately on configure()
        queue = loudness_background.LoudnessQueue(self.settings.db_path)
        queue.configure({"loudness_idle": True, "images_idle": True})
        with patch.object(queue, "lock", side_effect=AssertionError("cached reads must skip FileLock")):
            prefs = queue.preferences()
            self.assertTrue(prefs["loudness_idle"])
            self.assertTrue(prefs["images_idle"])
            self.assertIsNone(queue.first())


if __name__ == "__main__":
    unittest.main()
