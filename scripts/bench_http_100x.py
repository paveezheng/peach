"""Peach 后端 HTTP/ASGI/线级缓存/目录快照/隔离池/SSE/任务控制 100x 性能基准脚本。

所有测试均在临时目录与临时账本上执行，不触碰真实媒体与真实 ledger.db。
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import datetime
import gzip
import json
import os
import socket
import ssl
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TESTS = ROOT / "tests"
for entry in (str(SRC), str(TESTS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import compression.zstd as zstd  # noqa: E402
import httpx  # noqa: E402
import msgspec  # noqa: E402
import orjson  # noqa: E402

from peach import (  # noqa: E402
    access,
    diagnostics,
    executors,
    health,
    jobs,
    listening,
    loudness_background,
    media_io,
    migrations,
    routes_api,
    task_control,
    web_state,
)
from peach.api import create_app  # noqa: E402
from peach.config import PeachSettings  # noqa: E402
from peach.genre_taxonomy import CONTENT_GENRES  # noqa: E402


def _fresh_ledger(directory: Path, name: str = "ledger.db") -> Path:
    db = directory.resolve() / name
    migrations.upgrade(db, ROOT / "migrations")
    return db


def _make_settings(root: Path, page: Path) -> PeachSettings:
    return PeachSettings(
        db_path=root / "ledger.db",
        token="bench-secret",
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


def _seed_temp_app(root: Path, *, asset_count: int = 1200, entity_count: int = 400):
    for folder in (
        "dist", "css", "media", "snapshots", "covers", "posters", "avatars",
        "logos", "transcodes", "stream", "photos", "generated", "state",
    ):
        (root / folder).mkdir(parents=True, exist_ok=True)
    (root / "css" / "01-base.css").write_text("body{margin:0}\n" * 200, encoding="utf-8")
    (root / "dist" / "peach-app.js").write_text("export const x = '" + "peach" * 2000 + "';\n", encoding="utf-8")
    (root / "dist" / "peach-app.css").write_text(".a{color:#fff}\n" * 200, encoding="utf-8")
    (root / "dist" / "peach-pages.js").write_text("export {};\n", encoding="utf-8")
    (root / "dist" / "peach-pages.css").write_text(".p{}\n", encoding="utf-8")
    page = root / "index.html"
    page.write_text(
        '<!doctype html><html><head>'
        '<link rel="stylesheet" href="/dist/peach-app.css">'
        '<link rel="stylesheet" href="/app.css">'
        '<script type="module" src="/dist/peach-app.js"></script>'
        '</head><body><div id="app"></div></body></html>',
        encoding="utf-8",
    )
    _fresh_ledger(root)
    settings = _make_settings(root, page)
    app = create_app(settings)
    with app.state.database.write_transaction() as conn:
        for i in range(1, asset_count + 1):
            conn.execute(
                "INSERT INTO asset(id,location,path,name,medium,duration,size) VALUES(?,?,?,?,?,?,?)",
                (i, "local", f"R:/Lib/ABC-{i:04d}.mp4", f"ABC-{i:04d} Sample Title {i}", "video", 3600.0, 1024 * 1024 * 800),
            )
        for i in range(1, entity_count + 1):
            conn.execute(
                "INSERT INTO entity(kind,canonical_name,normalized_name,created_at,updated_at) "
                "VALUES('performer',?,?,?,?)",
                (f"Performer {i:03d}", f"performer {i:03d}", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
            )
            conn.execute(
                "INSERT INTO asset_entity(asset_id,entity_id,role,source,confidence) "
                "VALUES(?,?,'performer','manual',1.0)",
                (((i - 1) % asset_count) + 1, i),
            )
    app.state.web_contract.cache_bust()
    return app, settings


async def _raw_asgi_get(app, path: str, query: bytes, headers: list[tuple[bytes, bytes]]) -> tuple[int, int]:
    status = 0
    body_len = 0
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query,
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8900),
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        nonlocal status, body_len
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            body_len += len(message.get("body") or b"")

    await app(scope, receive, send)
    return status, body_len


async def bench_h2_wire_and_etag(app) -> dict:
    # Measure realistic /api/items?limit=60 & /api/entity/shapes via direct ASGI (zero httpx client noise)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        r_items = await client.get("/api/items?limit=60&t=bench-secret", headers={"Accept-Encoding": "zstd"})
        items_etag = r_items.headers["etag"].encode("ascii")
        items_raw_bytes = len(r_items.text.encode("utf-8"))
        items_zstd_bytes = int(r_items.headers.get("content-length") or len(r_items.content))

        r_shapes = await client.get("/api/entity/shapes?t=bench-secret", headers={"Accept-Encoding": "zstd"})
        shapes_etag = r_shapes.headers["etag"].encode("ascii")
        shapes_raw_bytes = len(r_shapes.text.encode("utf-8"))
        shapes_zstd_bytes = int(r_shapes.headers.get("content-length") or len(r_shapes.content))

    hdr_zstd = [(b"host", b"127.0.0.1:8900"), (b"accept-encoding", b"zstd")]
    hdr_items_304 = [*hdr_zstd, (b"if-none-match", items_etag)]
    hdr_shapes_304 = [*hdr_zstd, (b"if-none-match", shapes_etag)]

    cold_items = []
    for _ in range(10):
        app.state.web_contract.cache_bust()
        with routes_api._WIRE_LOCK:
            routes_api._WIRE_CACHE.clear()
        t0 = time.perf_counter()
        st, _ = await _raw_asgi_get(app, "/api/items", b"limit=60&t=bench-secret", hdr_zstd)
        cold_items.append((time.perf_counter() - t0) * 1000)
        assert st == 200

    warm_items_200 = []
    for _ in range(300):
        t0 = time.perf_counter()
        st, _ = await _raw_asgi_get(app, "/api/items", b"limit=60&t=bench-secret", hdr_zstd)
        warm_items_200.append((time.perf_counter() - t0) * 1000)
        assert st == 200

    warm_items_304 = []
    for _ in range(300):
        t0 = time.perf_counter()
        st, blen = await _raw_asgi_get(app, "/api/items", b"limit=60&t=bench-secret", hdr_items_304)
        warm_items_304.append((time.perf_counter() - t0) * 1000)
        assert st == 304 and blen == 0

    cold_shapes = []
    for _ in range(10):
        app.state.web_contract.cache_bust()
        with routes_api._WIRE_LOCK:
            routes_api._WIRE_CACHE.clear()
        t0 = time.perf_counter()
        st, _ = await _raw_asgi_get(app, "/api/entity/shapes", b"t=bench-secret", hdr_zstd)
        cold_shapes.append((time.perf_counter() - t0) * 1000)
        assert st == 200

    warm_shapes_304 = []
    for _ in range(300):
        t0 = time.perf_counter()
        st, blen = await _raw_asgi_get(app, "/api/entity/shapes", b"t=bench-secret", hdr_shapes_304)
        warm_shapes_304.append((time.perf_counter() - t0) * 1000)
        assert st == 304 and blen == 0

    med = lambda xs: sorted(xs)[len(xs) // 2]
    ci, wi200, wi304 = med(cold_items), med(warm_items_200), med(warm_items_304)
    cs, ws304 = med(cold_shapes), med(warm_shapes_304)
    return {
        "items_cold_200_ms": round(ci, 3),
        "items_l1_200_zstd_ms": round(wi200, 3),
        "items_l1_304_ms": round(wi304, 3),
        "items_speedup_200": round(ci / max(wi200, 1e-6), 1),
        "items_speedup_304": round(ci / max(wi304, 1e-6), 1),
        "items_raw_bytes": items_raw_bytes,
        "items_zstd_bytes": items_zstd_bytes,
        "items_compression_ratio": round(items_raw_bytes / max(items_zstd_bytes, 1), 1),
        "shapes_cold_200_ms": round(cs, 3),
        "shapes_l1_304_ms": round(ws304, 3),
        "shapes_speedup_304": round(cs / max(ws304, 1e-6), 1),
        "shapes_raw_bytes": shapes_raw_bytes,
        "shapes_zstd_bytes": shapes_zstd_bytes,
    }


def bench_h2_encode_compress() -> dict:
    sample_tags = [*list(CONTENT_GENRES)[:2], "4K", list(CONTENT_GENRES)[2]]
    payload = {
        "ok": True,
        "total": 2000,
        "items": [
            {
                "id": i,
                "code": f"SSIS-{i:04d}",
                "title": f"Sample Title {i:04d} — High Resolution Collection",
                "duration": 7215.5,
                "location": "115",
                "tags": sample_tags,
                "performers": [{"id": i % 200 + 1, "name": f"Performer {i % 200 + 1}"}],
                "cover_version": f"{1790000000000000 + i:x}",
            }
            for i in range(600)
        ],
    }
    enc = msgspec.json.Encoder()
    iters = 30

    t0 = time.perf_counter()
    for _ in range(iters):
        b_std = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        gz = gzip.compress(b_std, compresslevel=4, mtime=0)
    std_gz_ms = (time.perf_counter() - t0) * 1000 / iters

    t0 = time.perf_counter()
    for _ in range(iters):
        b_or = orjson.dumps(payload)
        zs_or = zstd.compress(b_or, level=3)
    orjson_zstd_ms = (time.perf_counter() - t0) * 1000 / iters

    t0 = time.perf_counter()
    for _ in range(iters):
        b_ms = enc.encode(payload)
        zs_ms = zstd.compress(b_ms, level=3)
    msgspec_zstd_ms = (time.perf_counter() - t0) * 1000 / iters

    return {
        "raw_bytes": len(b_ms),
        "gzip_bytes": len(gz),
        "zstd_bytes": len(zs_ms),
        "stdlib_json_gzip_ms": round(std_gz_ms, 3),
        "orjson_zstd_ms": round(orjson_zstd_ms, 3),
        "msgspec_zstd_ms": round(msgspec_zstd_ms, 3),
        "speedup_msgspec_zstd_vs_stdlib_gzip": round(std_gz_ms / max(msgspec_zstd_ms, 1e-6), 1),
        "wire_savings_pct_vs_gzip": round((1 - len(zs_ms) / max(len(gz), 1)) * 100, 1),
        "orjson_zstd_bytes": len(zs_or),
    }


def bench_h3_m5_dir_and_snapshots(root: Path, settings: PeachSettings) -> dict:
    snaps = root / "snapshots"
    covers = root / "covers"
    avatars = root / "avatars"
    old_ns = time.time_ns() - 120 * 1_000_000_000

    snap_paths: list[str] = []
    for b in range(20):
        bucket = snaps / "115" / f"{b:02x}"
        bucket.mkdir(parents=True, exist_ok=True)
        for j in range(50):
            f = bucket / f"{b:02x}{j:04d}.jpg"
            f.write_bytes(b"\xff\xd8\xff\xd9")
            os.utime(f, ns=(old_ns, old_ns))
            snap_paths.append(str(f))
        os.utime(bucket, ns=(old_ns, old_ns))

    for i in range(1, 201):
        c = covers / f"ABC-{i:03d}.jpg"
        c.write_bytes(b"\xff\xd8\xff\xd9")
        os.utime(c, ns=(old_ns, old_ns))
        a = avatars / f"performer-{i}.img"
        a.write_bytes(b"\x89PNG")
        os.utime(a, ns=(old_ns, old_ns))
    for d in (snaps, covers, avatars):
        os.utime(d, ns=(old_ns, old_ns))

    contract = web_state.WebContract(
        settings.db_path,
        snapshot_root=snaps,
        cover_root=covers,
        avatar_root=avatars,
        logo_root=root / "logos",
        poster_root=root / "posters",
        marks_root=root / "empty-marks",
    )

    # Baseline: uncached media_io.bounded + is_file per nested snapshot (1000 lookups)
    t0 = time.perf_counter()
    for p in snap_paths:
        path = media_io.bounded("local", Path, p)
        assert media_io.bounded("local", path.is_file)
    baseline_ms = (time.perf_counter() - t0) * 1000

    # Prime bucket index & dir snapshots
    contract.start_dir_watcher()
    try:
        with web_state.revision_snapshot():
            for p in snap_paths:
                assert contract.snapshot_file(p) is not None
            for i in range(1, 201):
                assert contract.cover_meta(f"ABC-{i:03d}") is not None
                assert contract.entity_image_version("performer", i) is not None

        # Warm lookup inside revision_snapshot() — count os.stat calls
        stat_calls = 0
        real_stat = os.stat

        def counting_stat(*a, **kw):
            nonlocal stat_calls
            stat_calls += 1
            return real_stat(*a, **kw)

        os.stat = counting_stat  # type: ignore[assignment]
        try:
            t0 = time.perf_counter()
            with web_state.revision_snapshot():
                for p in snap_paths:
                    assert contract.snapshot_file(p) is not None
                for i in range(1, 201):
                    assert contract.cover_meta(f"ABC-{i:03d}") is not None
                    assert contract.entity_image_version("performer", i) is not None
            opt_ms = (time.perf_counter() - t0) * 1000
        finally:
            os.stat = real_stat  # type: ignore[assignment]
    finally:
        contract.stop_background_jobs()

    return {
        "lookups": len(snap_paths) + 400,
        "baseline_bounded_1000_ms": round(baseline_ms, 3),
        "optimized_bucket_and_dir_1400_ms": round(opt_ms, 3),
        "warm_os_stat_calls": stat_calls,
        "speedup": round(baseline_ms / max(opt_ms, 1e-6), 1),
    }


async def bench_h3_healthz(app, settings: PeachSettings) -> dict:
    # Baseline: unpooled inspect_database x2 + uncached migrations.discover + uncached health_components
    mounts = app.state.mount_reachability.summary()
    iters = 30
    t0 = time.perf_counter()
    for _ in range(iters):
        with migrations._DISCOVER_LOCK:
            migrations._PACKAGED_MIGRATIONS_CACHE.clear()
            migrations._DIR_FILES_CACHE.clear()
            migrations._FILE_MIGRATION_CACHE.clear()
        health.inspect_database(settings.db_path)
        diagnostics.health_components(settings, mounts)
    base_ms = (time.perf_counter() - t0) * 1000 / iters

    # Optimized /healthz endpoint
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        await client.get("/healthz")  # prime
        t0 = time.perf_counter()
        for _ in range(iters):
            r = await client.get("/healthz")
            assert r.status_code == 200
        opt_ms = (time.perf_counter() - t0) * 1000 / iters

    return {
        "baseline_ms": round(base_ms, 3),
        "optimized_healthz_ms": round(opt_ms, 3),
        "speedup": round(base_ms / max(opt_ms, 1e-6), 1),
    }


def bench_h3_auth(root: Path) -> dict:
    policy_path = root / "state" / "bench-access.json"
    saved = access.save(policy_path, "bench-password-12345")
    sessions = access.Sessions(access.sessions_path(policy_path))
    token, _ = access.issue(saved, 7, sessions, device="Chrome · macOS", network="loopback")
    iters = 2000

    # Baseline: cold load + HMAC + SHA256 + Sessions.check
    t0 = time.perf_counter()
    for _ in range(iters):
        with access._POLICY_CACHE_LOCK:
            access._POLICY_CACHE.clear()
        with access._CACHE_LOCK:
            access._CACHE.clear()
        pol = access.load(policy_path)
        assert access.valid_session(pol, token, sessions)
    base_us = (time.perf_counter() - t0) * 1e6 / iters

    # Optimized: verified cookie LRU with watchdog/stat guard
    assert access.verify_request_cookie(policy_path, "", token)[0]
    t0 = time.perf_counter()
    for _ in range(iters):
        assert access.verify_request_cookie(policy_path, "", token)[0]
    opt_us = (time.perf_counter() - t0) * 1e6 / iters

    return {
        "baseline_us": round(base_us, 2),
        "optimized_lru_us": round(opt_us, 2),
        "speedup": round(base_us / max(opt_us, 1e-6), 1),
    }


async def bench_h4_bulkheads() -> dict:
    # Baseline: shared 40-worker ThreadPool saturated by 40 slow (60ms) external calls
    shared_pool = concurrent.futures.ThreadPoolExecutor(max_workers=40)
    loop = asyncio.get_running_loop()
    try:
        slow_futs = [loop.run_in_executor(shared_pool, time.sleep, 0.06) for _ in range(40)]
        await asyncio.sleep(0.005)
        shared_latencies = []
        for _ in range(10):
            t0 = time.perf_counter()
            await loop.run_in_executor(shared_pool, lambda: 1 + 1)
            shared_latencies.append((time.perf_counter() - t0) * 1000)
        await asyncio.gather(*slow_futs)
    finally:
        shared_pool.shutdown(wait=True)

    # Optimized: EXTERNAL_NET_POOL saturated while FAST_LOCAL_POOL handles local requests
    ext_futs = [
        asyncio.create_task(executors.run_in_external_net(time.sleep, 0.06))
        for _ in range(executors.EXTERNAL_NET_THREADS + 16)
    ]
    await asyncio.sleep(0.005)
    fast_latencies = []
    for _ in range(10):
        t0 = time.perf_counter()
        await executors.run_in_fast_local(lambda: 1 + 1)
        fast_latencies.append((time.perf_counter() - t0) * 1000)
    await asyncio.gather(*ext_futs)

    base_p99 = max(shared_latencies)
    opt_p99 = max(fast_latencies)
    return {
        "shared_pool_p99_ms": round(base_p99, 2),
        "bulkhead_fast_local_p99_ms": round(opt_p99, 2),
        "speedup": round(base_p99 / max(opt_p99, 1e-6), 1),
    }


def bench_h5_tasks_jobs_loudness(root: Path, app) -> dict:
    store = app.state.web_contract.task_runs
    db = store.database.db_path
    ctrl_root = task_control._root(db)
    ctrl_root.mkdir(parents=True, exist_ok=True)

    # 1. 200-followup prune: O(N^2) full prune_controls per finish vs O(1) cleanup_runtime_files + throttled prune
    n_followups = 200
    for i in range(1000, 1000 + n_followups):
        (ctrl_root / f"{i}.speed.json").write_text('{"speed_mode":"standard","at":1}', encoding="utf-8")
        (ctrl_root / f"{i}.observed.json").write_text('{"state":"running"}', encoding="utf-8")

    # Baseline: full prune_controls each time (keep active files to simulate 200 active siblings)
    t0 = time.perf_counter()
    for _ in range(50):
        task_control.prune_controls(store)
    full_prune_50_ms = (time.perf_counter() - t0) * 1000

    # Optimized: O(1) cleanup_runtime_files + throttled prune across 50 completions
    for i in range(2000, 2050):
        (ctrl_root / f"{i}.observed.json").write_text('{"state":"running"}', encoding="utf-8")
        (ctrl_root / f"{i}.resources.json").write_text('{"cpu":1}', encoding="utf-8")
    task_control.prune_controls(store)
    t0 = time.perf_counter()
    for i in range(2000, 2050):
        task_control.cleanup_runtime_files(db, i)
        task_control.prune_controls_throttled(store, min_interval=60.0)
    opt_prune_50_ms = (time.perf_counter() - t0) * 1000

    # 2. task_control._read() cached vs cold raw read
    old_ns = time.time_ns() - 60 * 1_000_000_000
    os.utime(ctrl_root, ns=(old_ns, old_ns))
    probe_file = ctrl_root / "999999.request.json"
    task_control._read(probe_file)  # prime
    t0 = time.perf_counter()
    for _ in range(2000):
        task_control._read_raw(probe_file, attempts=1)
    raw_read_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    for _ in range(2000):
        task_control._read(probe_file)
    cached_read_ms = (time.perf_counter() - t0) * 1000

    # 3. BackgroundJob.snapshot() _fast_copy vs copy.deepcopy on 1,000-row state
    job = jobs.BackgroundJob("bench-job")
    job.state = {
        "job_id": "bench-1",
        "status": "running",
        "checked": 1000,
        "total": 2000,
        "results": [{"id": i, "code": f"ABC-{i:04d}", "ok": True, "errors": []} for i in range(1000)],
    }
    t0 = time.perf_counter()
    for _ in range(50):
        copy.deepcopy(job.state)
    deepcopy_ms = (time.perf_counter() - t0) * 1000 / 50
    t0 = time.perf_counter()
    for _ in range(50):
        job.snapshot()
    fast_copy_ms = (time.perf_counter() - t0) * 1000 / 50

    # 4. LoudnessQueue preferences() + first(): _read_cached vs FileLock + json.loads
    lq = loudness_background.LoudnessQueue(db)
    lq.configure({"loudness_idle": True, "images_idle": False})
    t0 = time.perf_counter()
    for _ in range(500):
        with lq.lock:
            json.loads(lq.path.read_text(encoding="utf-8"))
    lq_base_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    for _ in range(500):
        lq.preferences()
        lq.first()
    lq_opt_ms = (time.perf_counter() - t0) * 1000

    return {
        "prune_50_baseline_ms": round(full_prune_50_ms, 2),
        "prune_50_o1_throttled_ms": round(opt_prune_50_ms, 2),
        "prune_speedup": round(full_prune_50_ms / max(opt_prune_50_ms, 1e-6), 1),
        "checkpoint_2000_raw_ms": round(raw_read_ms, 2),
        "checkpoint_2000_cached_ms": round(cached_read_ms, 2),
        "checkpoint_speedup": round(raw_read_ms / max(cached_read_ms, 1e-6), 1),
        "job_snapshot_deepcopy_ms": round(deepcopy_ms, 3),
        "job_snapshot_fast_copy_ms": round(fast_copy_ms, 3),
        "job_snapshot_speedup": round(deepcopy_ms / max(fast_copy_ms, 1e-6), 1),
        "loudness_500_filelock_ms": round(lq_base_ms, 2),
        "loudness_500_cached_ms": round(lq_opt_ms, 2),
        "loudness_speedup": round(lq_base_ms / max(lq_opt_ms, 1e-6), 1),
    }


def _generate_ephemeral_tls(root: Path) -> tuple[Path, Path]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    import ipaddress

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = root / "bench-cert.pem"
    key_path = root / "bench-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


async def bench_h1_live_h2_vs_h1(root: Path) -> dict:
    """对比真实 TLS 回路上 Granian HTTP/2（单连接多路复用）与 Uvicorn HTTP/1.1（浏览器 6 连接上限）。"""
    cert_path, key_path = _generate_ephemeral_tls(root)

    # 模拟每张缩略图 8ms 后端异步响应，展示 HTTP/1.1 6-connection 队列阻塞 vs HTTP/2 60 并发流
    async def mock_thumb_app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        await asyncio.sleep(0.008)
        body = b"\xff\xd8\xff\xe0" + b"0" * 4096
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"image/jpeg"), (b"content-length", str(len(body)).encode())],
        })
        await send({"type": "http.response.body", "body": body})

    ssl_ctx = ssl.create_default_context(cafile=str(cert_path))

    async def measure_server(kind: str, concurrency: int = 60) -> tuple[float, str]:
        sock = socket.create_server(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        if kind == "granian":
            server = listening.build_granian_server(
                mock_thumb_app, sock, ssl_certfile=str(cert_path), ssl_keyfile=str(key_path),
            )
            serve_task = asyncio.create_task(server.serve())
            stop_fn = server.stop
        else:
            import uvicorn
            cfg = uvicorn.Config(
                mock_thumb_app, host="127.0.0.1", port=port, log_level="error",
                ssl_certfile=str(cert_path), ssl_keyfile=str(key_path), timeout_keep_alive=65,
            )
            server = uvicorn.Server(cfg)
            serve_task = asyncio.create_task(server.serve(sockets=[sock]))
            stop_fn = lambda: setattr(server, "should_exit", True)

        try:
            await asyncio.sleep(0.25)
            limits = httpx.Limits(max_connections=6 if kind == "uvicorn" else 1, max_keepalive_connections=6)
            async with httpx.AsyncClient(
                http2=(kind == "granian"), verify=ssl_ctx, limits=limits, trust_env=False, timeout=5.0,
            ) as client:
                # Warm connection + TLS handshake
                warm = await client.get(f"https://127.0.0.1:{port}/thumb/0")
                proto = warm.http_version
                t0 = time.perf_counter()
                resps = await asyncio.gather(*(client.get(f"https://127.0.0.1:{port}/thumb/{i}") for i in range(concurrency)))
                elapsed_ms = (time.perf_counter() - t0) * 1000
                assert all(r.status_code == 200 for r in resps)
                return elapsed_ms, proto
        finally:
            stop_fn()
            try:
                await asyncio.wait_for(serve_task, timeout=3.0)
            except Exception:
                serve_task.cancel()
            sock.close()

    try:
        h1_ms, h1_proto = await measure_server("uvicorn")
        h2_ms, h2_proto = await measure_server("granian")
        return {
            "concurrency": 60,
            "uvicorn_h1_6conn_ms": round(h1_ms, 2),
            "uvicorn_proto": h1_proto,
            "granian_h2_1conn_ms": round(h2_ms, 2),
            "granian_proto": h2_proto,
            "speedup": round(h1_ms / max(h2_ms, 1e-6), 2),
        }
    except Exception as exc:
        return {"skipped_reason": f"{type(exc).__name__}: {exc}"}


async def main() -> None:
    h1_only = "--h1-only" in sys.argv[1:]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        if h1_only:
            print(json.dumps({"h1_live_h2_vs_h1": await bench_h1_live_h2_vs_h1(root)}, indent=2))
            return
        app, settings = _seed_temp_app(root)
        try:
            results = {
                "python": sys.version.split()[0],
                "h2_wire_etag": await bench_h2_wire_and_etag(app),
                "h2_encode_compress": bench_h2_encode_compress(),
                "h3_m5_dir_snapshots": bench_h3_m5_dir_and_snapshots(root, settings),
                "h3_healthz": await bench_h3_healthz(app, settings),
                "h3_auth_lru": bench_h3_auth(root),
                "h4_bulkheads": await bench_h4_bulkheads(),
                "h5_tasks_jobs_loudness": bench_h5_tasks_jobs_loudness(root, app),
                "h1_live_h2_vs_h1": await bench_h1_live_h2_vs_h1(root),
            }
        finally:
            app.state.http_transport.close()
            executors.shutdown_executors()
        print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=listening.preferred_loop_factory())
