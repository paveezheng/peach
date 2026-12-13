"""首屏启动聚合接口、外置引导页资源与版本化媒体强缓存回归测试。"""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from peach.config import PeachSettings
from support.ledger import fresh_ledger

HAS_DEPS = all(importlib.util.find_spec(name) for name in ("fastapi", "httpx"))
if HAS_DEPS:
    import httpx
    from peach.api import create_app


def _settings(root: Path, page: Path) -> PeachSettings:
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
    )


@unittest.skipUnless(HAS_DEPS, "FastAPI/httpx 尚未安装")
class BootstrapAndImmutableMediaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        for folder in (
            "dist", "css", "media", "snapshots", "covers", "posters", "avatars",
            "logos", "transcodes", "stream", "photos", "generated", "state",
        ):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        (self.root / "dist" / "peach-app.js").write_text("export {};\n", encoding="utf-8")
        (self.root / "dist" / "peach-app.css").write_text(".a{}\n", encoding="utf-8")
        (self.root / "dist" / "peach-pages.js").write_text("export {};\n", encoding="utf-8")
        (self.root / "dist" / "peach-pages.css").write_text(".p{}\n", encoding="utf-8")
        page = self.root / "index.html"
        page.write_text("<!doctype html><title>Peach</title>", encoding="utf-8")
        fresh_ledger(self.root)
        self.app = create_app(_settings(self.root, page))
        self.addCleanup(self.app.state.http_transport.close)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver",
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_bootstrap_aggregates_initial_endpoints_and_requires_auth(self):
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

    async def test_setup_assets_serves_allowlisted_webp_and_png_publicly(self):
        for name, expected_type in (
            ("macbook.webp", "image/webp"),
            ("iphone.webp", "image/webp"),
            ("macbook.png", "image/png"),
            ("iphone.png", "image/png"),
        ):
            served = await self.client.get(f"/setup-assets/{name}")
            self.assertEqual(served.status_code, 200, name)
            self.assertEqual(served.headers["content-type"], expected_type, name)
            self.assertEqual(served.headers["cache-control"], "public, max-age=86400", name)
            self.assertGreater(len(served.content), 0, name)
            cached = await self.client.get(
                f"/setup-assets/{name}", headers={"If-None-Match": served.headers["etag"]},
            )
            self.assertEqual(cached.status_code, 304, name)
            head = await self.client.head(f"/setup-assets/{name}")
            self.assertEqual(head.status_code, 200, name)

        for denied in ("README.md", "..%2fpeach-logo.png", "unknown.webp"):
            res = await self.client.get(f"/setup-assets/{denied}")
            self.assertEqual(res.status_code, 404, denied)

    async def test_cover_and_logo_emit_immutable_only_when_version_matches(self):
        cover_file = self.root / "covers" / "ABC-123.jpg"
        cover_file.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9")
        cover_ver = f"{cover_file.stat().st_mtime_ns:x}"

        plain = await self.client.get("/cover?code=ABC-123&t=secret")
        self.assertEqual(plain.status_code, 200)
        self.assertEqual(plain.headers["cache-control"], "private, no-cache")

        mismatched = await self.client.get("/cover?code=ABC-123&v=deadbeef&t=secret")
        self.assertEqual(mismatched.status_code, 200)
        self.assertEqual(mismatched.headers["cache-control"], "private, no-cache")

        versioned = await self.client.get(f"/cover?code=ABC-123&v={cover_ver}&t=secret")
        self.assertEqual(versioned.status_code, 200)
        self.assertEqual(versioned.headers["cache-control"], "private, max-age=31536000, immutable")
        reval = await self.client.get(
            f"/cover?code=ABC-123&v={cover_ver}&t=secret",
            headers={"If-None-Match": versioned.headers["etag"]},
        )
        self.assertEqual(reval.status_code, 304)
        self.assertEqual(reval.headers["cache-control"], "private, max-age=31536000, immutable")

        logo_file = self.root / "logos" / "StudioOne.img"
        logo_file.write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.root / "logos" / "StudioOne.img.ct").write_text("image/png", encoding="utf-8")
        logo_ver = f"{logo_file.stat().st_mtime_ns:x}"

        logo_plain = await self.client.get("/logo?studio=StudioOne&t=secret")
        self.assertEqual(logo_plain.status_code, 200)
        self.assertEqual(logo_plain.headers["cache-control"], "public, no-cache")

        logo_mismatched = await self.client.get("/logo?studio=StudioOne&v=deadbeef&t=secret")
        self.assertEqual(logo_mismatched.status_code, 200)
        self.assertEqual(logo_mismatched.headers["cache-control"], "public, no-cache")

        logo_versioned = await self.client.get(f"/logo?studio=StudioOne&v={logo_ver}&t=secret")
        self.assertEqual(logo_versioned.status_code, 200)
        self.assertEqual(logo_versioned.headers["cache-control"], "public, max-age=31536000, immutable")


if __name__ == "__main__":
    unittest.main()
