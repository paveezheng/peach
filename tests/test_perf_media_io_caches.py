"""媒体 304 复验、热路径元信息缓存、目录索引与卷探测去重测试。"""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from peach import (
    access,
    artifact_rules,
    brand_marks,
    cover_artwork,
    link_marks,
    media,
    media_io,
    previews,
    routes_media,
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
    from peach import subtitle_memory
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
class Media304AndNoCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        for folder in (
            "dist", "css", "media", "snapshots", "covers", "posters", "avatars",
            "logos", "transcodes", "stream", "photos", "generated", "state",
        ):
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

    async def test_logo_and_cover_return_304_and_keep_no_cache_policy(self):
        cover_file = self.root / "covers" / "ABC-123.jpg"
        cover_file.write_bytes(b"\xff\xd8\xff\xd9")
        cover_ver = f"{cover_file.stat().st_mtime_ns:x}"

        plain = await self.client.get(f"/cover?code=ABC-123&v={cover_ver}&t=secret")
        self.assertEqual(plain.status_code, 200)
        self.assertEqual(plain.headers["cache-control"], "private, no-cache")
        reval = await self.client.get(
            f"/cover?code=ABC-123&v={cover_ver}&t=secret",
            headers={"If-None-Match": plain.headers["etag"]},
        )
        self.assertEqual(reval.status_code, 304)
        self.assertEqual(reval.headers["cache-control"], "private, no-cache")

        logo_file = self.root / "logos" / "StudioOne.img"
        logo_file.write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.root / "logos" / "StudioOne.img.ct").write_text("image/png", encoding="utf-8")
        logo_ver = f"{logo_file.stat().st_mtime_ns:x}"

        logo_res = await self.client.get(f"/logo?studio=StudioOne&v={logo_ver}&t=secret")
        self.assertEqual(logo_res.status_code, 200)
        self.assertEqual(logo_res.headers["cache-control"], "public, no-cache")
        logo_304 = await self.client.get(
            f"/logo?studio=StudioOne&v={logo_ver}&t=secret",
            headers={"If-None-Match": logo_res.headers["etag"]},
        )
        self.assertEqual(logo_304.status_code, 304)
        self.assertEqual(logo_304.headers["cache-control"], "public, no-cache")

    async def test_site_mark_link_mark_and_subtitle_track_return_304(self):
        mark = await self.client.get("/site-mark?source=javdb&t=secret")
        self.assertEqual(mark.status_code, 200)
        self.assertEqual(mark.headers["cache-control"], "public, no-cache")
        mark_304 = await self.client.get(
            "/site-mark?source=javdb&t=secret",
            headers={"If-None-Match": mark.headers["etag"]},
        )
        self.assertEqual(mark_304.status_code, 304)
        self.assertEqual(mark_304.headers["cache-control"], "public, no-cache")

        # /link-mark 走 _site_mark_response，携带匹配 ETag 返回 304。
        link_marks_dir = self.root / "generated" / "link-marks"
        link_marks_dir.mkdir(parents=True, exist_ok=True)
        url = "https://example.org/profile"
        cached_mark = link_marks.cached_path(link_marks_dir, url)
        self.assertIsNotNone(cached_mark)
        cached_mark.write_bytes(b"\x89PNG\r\n\x1a\n")
        with self.app.state.database.write_transaction() as conn:
            conn.execute(
                "INSERT INTO entity(id,kind,canonical_name,normalized_name,created_at,updated_at) "
                "VALUES(1,'performer','Alice','alice','2026-01-01','2026-01-01')"
            )
            conn.execute(
                "INSERT INTO entity_link(id,entity_id,link_kind,label,url,created_at,updated_at) "
                "VALUES(1,1,'official','Official',?,'2026-01-01','2026-01-01')",
                (url,),
            )
        with patch.object(routes_media, "GENERATED_DIR", self.root / "generated"):
            link_res = await self.client.get("/link-mark?id=1&t=secret")
            self.assertEqual(link_res.status_code, 200)
            self.assertEqual(link_res.headers["cache-control"], "public, no-cache")
            link_304 = await self.client.get(
                "/link-mark?id=1&t=secret",
                headers={"If-None-Match": link_res.headers["etag"]},
            )
            self.assertEqual(link_304.status_code, 304)
            self.assertEqual(link_304.headers["cache-control"], "public, no-cache")

        with self.app.state.database.write_transaction() as conn:
            conn.execute(
                "INSERT INTO asset(id,location,path,name,medium,last_played) "
                "VALUES(1,'local','R:/a.mp4','a.mp4','video','1700000000')"
            )
        mem = subtitle_memory.SubtitleMemory(self.root / "state" / "player-subtitles", "item:1")
        saved = mem.patch({
            "selected": "file:zh",
            "track": {"key": "file:zh", "name": "中文", "text": "WEBVTT\n\n00:00.000 --> 00:01.000\n你好\n"},
        })
        fname = saved["tracks"][0]["file"]
        track = await self.client.get(f"/api/subtitles/memory/track/{fname}?video=item:1&t=secret")
        self.assertEqual(track.status_code, 200)
        self.assertEqual(track.headers["cache-control"], "private, no-cache")
        track_304 = await self.client.get(
            f"/api/subtitles/memory/track/{fname}?video=item:1&t=secret",
            headers={"If-None-Match": track.headers["etag"]},
        )
        self.assertEqual(track_304.status_code, 304)
        self.assertEqual(track_304.headers["cache-control"], "private, no-cache")

        # recent_playback 经 contract.has_local_poster 判断本地海报存在性。
        (self.root / "posters" / "1_4.jpg").write_bytes(b"poster")
        with patch.object(
            self.app.state.web_contract,
            "has_local_poster",
            wraps=self.app.state.web_contract.has_local_poster,
        ) as poster_spy:
            recent = await self.client.get("/api/player/recent?t=secret")
        self.assertEqual(recent.status_code, 200)
        self.assertEqual(poster_spy.call_count, 1)
        self.assertTrue(recent.json()["items"][0]["has_local_poster"])


class MediaMetaAndIoCachingTests(unittest.TestCase):
    def test_brand_marks_previews_cover_artwork_and_artifact_rules_caches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            marks = root / "marks"
            logos = root / "logos"
            marks.mkdir()
            logos.mkdir()
            (marks / "Alpha.png").write_bytes(b"png")
            with patch.object(brand_marks.os, "scandir", wraps=os.scandir) as scan_spy:
                self.assertEqual(brand_marks.find("alpha", marks), marks / "Alpha.png")
                self.assertEqual(brand_marks.find("ALPHA", marks), marks / "Alpha.png")
                self.assertIn("alpha", brand_marks.installed_stems(("icon", "wordmark"), marks))
                self.assertEqual(scan_spy.call_count, 1)

            logo_file = logos / "Beta.img"
            logo_file.write_bytes(b"\x89PNG\r\n\x1a\n")
            (logos / "Beta.img.ct").write_text("image/png", encoding="utf-8")
            svc = previews.PreviewService(
                None,
                None,
                root / "snapshots",
                root / "posters",
                root / "avatars",
                logos,
                marks_root=marks,
            )
            with patch.object(previews.os, "scandir", wraps=os.scandir) as logo_scan_spy:
                p1, ct1 = svc.logo("Beta")
                p2, ct2 = svc.logo("beta")
                self.assertEqual((p1, ct1), (logo_file, "image/png"))
                self.assertEqual((p2, ct2), (logo_file, "image/png"))
                self.assertEqual(logo_scan_spy.call_count, 1)
            # _logo_file 兼容 list[Path] 调用口径。
            self.assertEqual(svc._logo_file([logo_file], "beta.img"), logo_file)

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

            sessions = access.Sessions(access.sessions_path(policy_path))
            token, _ = access.issue(saved, 1, sessions, device="Chrome · Linux", network="loopback")
            called = 0

            def client_info():
                nonlocal called
                called += 1
                return {"device": "Firefox · Linux", "network": "loopback", "remote": False}

            self.assertTrue(access.valid_session(saved, token, sessions, client_info=client_info))
            self.assertEqual(called, 0)

            mgr = tunnel.TunnelManager(root / "tunnel-state", root / "tunnel-logs")
            with patch.object(tunnel, "_read_state", side_effect=AssertionError("must not read disk")):
                self.assertFalse(tunnel.running(mgr))

    def test_web_state_avatar_focus_provenance_and_snapshot_poster_indexes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = fresh_ledger(root)
            avatars = root / "avatars"
            snapshots = root / "snapshots"
            posters = root / "posters"
            for folder in (avatars, snapshots, posters):
                folder.mkdir()
            (avatars / "performer-1.img").write_bytes(b"img")
            face_file = avatars / "performer-1.face.json"
            face_file.write_text(json.dumps({
                "ratio": 1.0,
                "px": [400, 400],
                "face": {"cx": 0.5, "cy": 0.25, "w": 0.2, "h": 0.2, "score": 0.9},
                "focus": {"axis": "y", "pct": 25},
            }), encoding="utf-8")
            prov_file = avatars / "performer-1.img.provenance.json"
            prov_file.write_text(json.dumps({"user_selected": True}), encoding="utf-8")
            snap_file = snapshots / "10.jpg"
            snap_file.write_bytes(b"jpg")
            (posters / "10_4.jpg").write_bytes(b"jpg")
            old_ns = time.time_ns() - 60 * 1_000_000_000
            for target in (avatars, snapshots, posters, face_file, prov_file, snap_file):
                os.utime(target, ns=(old_ns, old_ns))

            contract = web_state.WebContract(
                db_path,
                snapshot_root=snapshots,
                avatar_root=avatars,
                logo_root=root / "logos",
                marks_root=root / "empty-marks",
                poster_root=posters,
            )
            self.assertIn("performer-1", contract.avatar_root_index().face_files)
            with patch.object(web_state.json, "loads", wraps=json.loads) as loads_spy:
                f1 = contract.avatar_focus("performer", 1)
                f2 = contract.avatar_focus("performer", 1)
                self.assertIsNotNone(f1)
                self.assertEqual(f1, f2)
                self.assertEqual(loads_spy.call_count, 1)
                self.assertIsNone(contract.avatar_focus("performer", 999))
                self.assertEqual(loads_spy.call_count, 1)

                self.assertTrue(contract.user_entity_image("performer", 1))
                self.assertTrue(contract.user_entity_image("performer", 1))
                self.assertEqual(loads_spy.call_count, 2)

            self.assertEqual(contract.snapshot_file(str(snap_file)), snap_file)
            self.assertTrue(contract.has_snapshot(str(snap_file)))
            self.assertFalse(contract.has_snapshot(str(snapshots / "missing.jpg")))
            self.assertTrue(contract.has_local_poster(10))
            self.assertFalse(contract.has_local_poster(999))

    def test_media_io_bounded_pool_reuse_and_local_thumbnail_short_circuit(self):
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
            _ = backend.snapshot_root
            with patch.object(media_io, "bounded", side_effect=AssertionError("local thumb must bypass bounded")):
                located, st = backend.located(MediaAsset(7, str(root / "media" / "7.mp4"), str(snap)), thumbnail=True)
            self.assertEqual(located, snap)
            self.assertIsNotNone(st)

    def test_volume_usage_local_statvfs_and_fuse_mountpoint_dedup(self):
        self.assertEqual(web_stats.STORAGE_CACHE_TTL, 300)
        with tempfile.TemporaryDirectory() as tmp:
            local_dir = Path(tmp).resolve()
            if os.name == "posix" and media_io.is_local_non_fuse(local_dir):
                with patch.object(media_io.subprocess, "run", side_effect=AssertionError("must not spawn")):
                    usage = media_io.volume_usage(local_dir, system=False)
                self.assertTrue(usage["online"])
                self.assertGreater(usage["total"], 0)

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
            self.assertEqual(len(calls), 2)
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(row["online"] for row in rows))


if __name__ == "__main__":
    unittest.main()
