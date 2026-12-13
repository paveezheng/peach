"""HTTP 压缩等级、样式表与主包预压缩缓存、大聚合预序列化以及异步路由线程池下沉测试。"""
from __future__ import annotations

import gzip
import importlib.util
import inspect
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from peach.config import PeachSettings
from support.ledger import fresh_ledger

HAS_DEPS = all(importlib.util.find_spec(name) for name in ("fastapi", "httpx"))
if HAS_DEPS:
    import httpx
    from starlette.middleware.gzip import GZipMiddleware
    from peach import routes_api, routes_auth, routes_configuration, routes_pages, routes_subtitles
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
class HttpCompressionAndSerializedCacheTests(unittest.IsolatedAsyncioTestCase):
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

    async def test_gzip_middleware_uses_balanced_level_and_thread_threshold(self):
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

            head = await self.client.head("/app.css?t=secret", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(head.status_code, 200)
            self.assertEqual(head.content, b"")
            self.assertEqual(head.headers.get("content-length"), first.headers.get("content-length"))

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

    async def test_large_cached_json_aggregate_reuses_serialized_and_gzipped_bytes(self):
        contract = self.app.state.web_contract
        big_payload = {"items": [{"code": f"ABC-{i:04d}", "title": "作品样本" * 8} for i in range(600)]}
        stored = contract.cached("big-aggregate-test", lambda: big_payload)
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

        contract.cache_bust()
        self.assertFalse(contract.is_cached_object(big_payload))

    async def test_blocking_sync_work_runs_off_the_event_loop_thread(self):
        self.assertFalse(inspect.iscoroutinefunction(routes_api.item_cover_restore))

        loop_thread = threading.get_ident()
        seen_threads: list[int] = []

        def fake_convert(data, fmt):
            seen_threads.append(threading.get_ident())
            return "WEBVTT\n\n00:00.000 --> 00:01.000\nhello\n"

        with patch.object(routes_subtitles.subtitle_search, "convert", side_effect=fake_convert):
            resp = await self.client.post(
                "/api/subtitles/convert?name=demo.srt&t=secret",
                content=b"1\n00:00:00,000 --> 00:00:01,000\nhello\n",
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(seen_threads), 1)
        self.assertNotEqual(seen_threads[0], loop_thread)

        # Repair center offload verification
        repair_threads: list[int] = []

        def fake_repair_center(_req):
            repair_threads.append(threading.get_ident())
            return {"items": [], "history": [], "available": True}

        with patch.object(routes_configuration, "local_only", return_value=None), \
                patch.object(routes_configuration, "same_origin", return_value=None), \
                patch.object(routes_configuration, "_repair_center", side_effect=fake_repair_center), \
                patch.object(self.app.state.upgrade_repairs, "apply_confirmed", return_value=None):
            self.app.state.upgrade_repairs.available = True
            rep = await self.client.post("/api/configuration/repairs/sample?t=secret")
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(len(repair_threads), 1)
        self.assertNotEqual(repair_threads[0], loop_thread)

        # Login submit offloads access.load
        login_threads: list[int] = []
        real_load = routes_auth.access.load

        def track_load(path):
            login_threads.append(threading.get_ident())
            return real_load(path)

        with patch.object(routes_auth.access, "load", side_effect=track_load):
            login = await self.client.post(
                "/login",
                data={"token": "secret", "next": "/"},
                headers={"Origin": "http://testserver"},
            )
        self.assertEqual(login.status_code, 303)
        self.assertTrue(login_threads)
        self.assertTrue(all(tid != loop_thread for tid in login_threads))


if __name__ == "__main__":
    unittest.main()
