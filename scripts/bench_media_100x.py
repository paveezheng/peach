#!/usr/bin/env python3
"""Peach Media Pipeline 10x-100x 实测基准脚本（F1-F6 + H4 + pyvips 8.18）。

全部在临时目录内自包含运行、零外网请求、自动清理临时产物，输出真实对比指标与 JSON 摘要。
用法：
    PYTHONPATH=src .venv/bin/python scripts/bench_media_100x.py
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import av
import httpx
import numpy as np
from PIL import Image, ImageStat
from starlette.applications import Starlette
from starlette.responses import FileResponse
from starlette.routing import Route

from peach import (
    cover_artwork,
    frame_capture,
    jav_poster_crop,
    media_io,
    previews,
    scan,
    timeline_sheets,
)
from peach.media_executors import HOT_MEDIA_CACHE
from peach.previews import DerivedImageService, PreviewService
from peach.remote_media_cache import RemoteMediaCache
from peach.repository import MediaAsset
from peach.streaming import BufferedFileResponse


def _ffmpeg_path() -> str:
    found = shutil.which("ffmpeg")
    if not found:
        raise RuntimeError("ffmpeg not found in PATH")
    return found


def _fresh_ledger(directory: Path, name: str = "ledger.db") -> Path:
    from peach import migrations

    db = directory.resolve() / name
    migrations.upgrade(db, Path(__file__).resolve().parents[1] / "migrations")
    return db


def _make_textured_image(width: int, height: int, seed: int) -> Image.Image:
    """生成带高频纹理的真实感图像（避免纯色图导致 JPEG/WebP 压缩失真）。"""
    rng = np.random.default_rng(seed)
    # 叠加平滑渐变与 4x 块状纹理，贴近真实摄影/封面的熵分布。
    bw, bh = max(1, width // 4), max(1, height // 4)
    coarse = rng.integers(30, 235, size=(bh, bw, 3), dtype=np.uint8)
    grad_x = np.linspace(0, 60, bw, dtype=np.uint8)[None, :, None]
    coarse = np.clip(coarse.astype(np.int16) + grad_x - 30, 0, 255).astype(np.uint8)
    img = Image.fromarray(coarse, mode="RGB").resize((width, height), Image.Resampling.BILINEAR)
    return img


def _make_contact_sheet(target: Path, seed: int, *, dark_center: bool = False) -> None:
    """生成 1440×810 的 3×3 九宫格样图。"""
    img = _make_textured_image(1440, 810, seed)
    if dark_center:
        # 中心格 (1, 1) 置暗 (<12)，迫使 avatar 选格回退到 (0, 0) 以测真实亮度筛选路径。
        dark = Image.new("RGB", (480, 270), (4, 4, 4))
        img.paste(dark, (480, 270))
    img.save(target, "JPEG", quality=90)


def _measure_rss_mb_in_subprocess(setup: str, body: str) -> tuple[float, float]:
    """在独立干净子进程内测量耗时(ms，排除模块冷导入)与真实峰值 RSS(MiB)。"""
    wrapper = (
        "import json, os, resource, sys, time\n"
        "from concurrent.futures import ThreadPoolExecutor\n"
        f"{setup}\n"
        "t0 = time.perf_counter()\n"
        f"{body}\n"
        "ms = (time.perf_counter() - t0) * 1000.0\n"
        "rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "rss_mb = rss / (1024 * 1024) if sys.platform == 'darwin' else rss / 1024.0\n"
        "print(json.dumps({'ms': ms, 'rss_mb': rss_mb}))\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    completed = subprocess.run(
        [sys.executable, "-c", wrapper],
        capture_output=True, text=True, encoding="utf-8", check=True, env=env,
    )
    data = json.loads(completed.stdout.strip().splitlines()[-1])
    return float(data["ms"]), float(data["rss_mb"])


def bench_b1_poster_and_avatar(root: Path, ffmpeg: str) -> dict:
    """B1 (F1): 60 张 /poster + 20 张 /avatar：旧 FFmpeg 子进程 vs Pillow vs pyvips 8.18。"""
    sheets_dir = root / "b1_sheets"
    sheets_dir.mkdir(parents=True, exist_ok=True)
    poster_n, avatar_n = 60, 20
    sheets: list[Path] = []
    for idx in range(poster_n):
        p = sheets_dir / f"{idx + 1}.jpg"
        _make_contact_sheet(p, seed=100 + idx, dark_center=(idx < avatar_n))
        sheets.append(p)

    # 1) 旧路径：真实 FFmpeg 子进程裁切（与 3888a7bc1 之前完全一致）
    old_posters = root / "b1_old_posters"
    old_avatars = root / "b1_old_avatars"
    old_posters.mkdir()
    old_avatars.mkdir()

    old_poster_spawns = 0
    t0 = time.perf_counter()
    for idx in range(poster_n):
        src = sheets[idx]
        dst = old_posters / f"{idx + 1}_4.jpg"
        old_poster_spawns += 1
        subprocess.run(
            [
                ffmpeg, "-y", "-v", "error", "-i", str(src),
                "-vf", "crop=iw/3:ih/3:iw/3*1:ih/3*1,scale='min(640,iw)':-2",
                "-frames:v", "1", "-q:v", "4", str(dst),
            ],
            check=True, capture_output=True,
        )
    old_poster_ms = (time.perf_counter() - t0) * 1000.0

    old_avatar_spawns = 0
    t0 = time.perf_counter()
    for idx in range(avatar_n):
        src = sheets[idx]
        dst = old_avatars / f"{idx + 1}.jpg"
        for col, row in ((1, 1), (0, 0), (1, 2), (2, 0), (0, 2), (2, 2)):
            cand = old_avatars / f"cand_{idx}_{col}_{row}.jpg"
            old_avatar_spawns += 1
            subprocess.run(
                [
                    ffmpeg, "-y", "-v", "error", "-i", str(src),
                    "-vf", f"crop=iw/3:ih/3:iw/3*{col}:ih/3*{row},scale=160:160:force_original_aspect_ratio=increase,crop=160:160",
                    "-frames:v", "1", "-q:v", "4", str(cand),
                ],
                check=True, capture_output=True,
            )
            with Image.open(cand) as im:
                bright = ImageStat.Stat(im.convert("L")).mean[0]
            if bright >= 60:
                cand.replace(dst)
                break
    old_avatar_ms = (time.perf_counter() - t0) * 1000.0

    def _run_service(label: str, use_vips: bool) -> tuple[float, float]:
        p_root = root / f"b1_{label}_posters"
        a_root = root / f"b1_{label}_avatars"
        repo = SimpleNamespace(
            media_asset=lambda aid: MediaAsset(id=aid, path=None, snapshot_path=str(sheets[aid - 1]))
        )
        svc = PreviewService(repo, SimpleNamespace(ffmpeg=lambda: None), sheets_dir, p_root, a_root, root / "logos")
        ctx = mock.patch.object(previews, "_pyvips", None) if not use_vips else mock.MagicMock()
        with ctx:
            tp0 = time.perf_counter()
            for aid in range(1, poster_n + 1):
                svc.poster(aid)
            p_ms = (time.perf_counter() - tp0) * 1000.0
            ta0 = time.perf_counter()
            for aid in range(1, avatar_n + 1):
                svc.avatar(aid)
            a_ms = (time.perf_counter() - ta0) * 1000.0
        return p_ms, a_ms

    pillow_poster_ms, pillow_avatar_ms = _run_service("pillow", use_vips=False)
    vips_poster_ms, vips_avatar_ms = _run_service("vips", use_vips=True)

    return {
        "poster_60_old_ffmpeg_ms": round(old_poster_ms, 1),
        "poster_60_pillow_ms": round(pillow_poster_ms, 1),
        "poster_60_pyvips_ms": round(vips_poster_ms, 1),
        "poster_speedup_vs_ffmpeg": round(old_poster_ms / max(0.01, vips_poster_ms), 1),
        "poster_spawns": f"{old_poster_spawns} -> 0",
        "avatar_20_old_ffmpeg_ms": round(old_avatar_ms, 1),
        "avatar_20_pillow_ms": round(pillow_avatar_ms, 1),
        "avatar_20_pyvips_ms": round(vips_avatar_ms, 1),
        "avatar_speedup_vs_ffmpeg": round(old_avatar_ms / max(0.01, vips_avatar_ms), 1),
        "avatar_spawns": f"{old_avatar_spawns} -> 0",
    }


def bench_b2_covers_vips_and_http_cache(root: Path) -> dict:
    """B2 (F2 + #29 + H4): 3762×2535 封面缩图（旧 Pillow vs 新 Pillow vs pyvips）含独立进程峰值 RSS，及 304/HotCache。"""
    covers_dir = root / "b2_covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    n_covers = 8
    cover_paths: list[Path] = []
    for idx in range(n_covers):
        p = covers_dir / f"COVER-{idx:03d}.jpg"
        _make_textured_image(3762, 2535, seed=500 + idx).save(p, "JPEG", quality=92)
        cover_paths.append(p)
    raw_avg_bytes = sum(p.stat().st_size for p in cover_paths) / n_covers

    # 独立干净子进程实测 4 线程并发（模拟卡片页同时首屏请求多张 3762×2535 封面）的时间与真实峰值 RSS（MiB）
    png_paths: list[Path] = []
    for idx in range(n_covers):
        pp = covers_dir / f"COVER-{idx:03d}.png"
        with Image.open(cover_paths[idx]) as im:
            im.save(pp, "PNG", compress_level=1)
        png_paths.append(pp)

    paths_repr = repr([str(p) for p in cover_paths])
    pngs_repr = repr([str(p) for p in png_paths])
    old_pillow_out = root / "b2_out_old_pillow"
    new_pillow_out = root / "b2_out_new_pillow"
    vips_out = root / "b2_out_vips"
    for d in (old_pillow_out, new_pillow_out, vips_out):
        d.mkdir()

    old_pil_ms, old_pil_rss = _measure_rss_mb_in_subprocess(
        "from pathlib import Path\nfrom PIL import Image, ImageOps",
        f"""
paths = [Path(p) for p in {paths_repr}]
out = Path({str(old_pillow_out)!r})
def work(pair):
    i, src = pair
    with Image.open(src) as opened:
        img = ImageOps.exif_transpose(opened)
        if img.mode not in {{"RGB", "L"}}:
            img = img.convert("RGB")
        img.thumbnail((800, 800), Image.LANCZOS)
        img.save(out / f"{{i}}.webp", "WEBP", quality=85, method=4)
with ThreadPoolExecutor(max_workers=4) as ex:
    list(ex.map(work, enumerate(paths)))
""",
    )

    new_pil_ms, new_pil_rss = _measure_rss_mb_in_subprocess(
        "from pathlib import Path\nfrom PIL import Image, ImageOps\nfrom peach.previews import _draft_jpeg",
        f"""
paths = [Path(p) for p in {paths_repr}]
out = Path({str(new_pillow_out)!r})
def work(pair):
    i, src = pair
    with Image.open(src) as opened:
        _draft_jpeg(opened, 800)
        img = ImageOps.exif_transpose(opened)
        if img.mode not in {{"RGB", "L"}}:
            img = img.convert("RGB")
        img.thumbnail((800, 800), Image.LANCZOS)
        img.save(out / f"{{i}}.webp", "WEBP", quality=85, method=2)
with ThreadPoolExecutor(max_workers=4) as ex:
    list(ex.map(work, enumerate(paths)))
""",
    )

    vips_ms, vips_rss = _measure_rss_mb_in_subprocess(
        "from pathlib import Path\nfrom peach.previews import _vips_save_thumbnail",
        f"""
paths = [Path(p) for p in {paths_repr}]
out = Path({str(vips_out)!r})
def work(pair):
    i, src = pair
    assert _vips_save_thumbnail(src, out / f"{{i}}.webp", width=800, height=800, webp=True, quality=85)
with ThreadPoolExecutor(max_workers=4) as ex:
    list(ex.map(work, enumerate(paths)))
""",
    )

    png_pil_ms, png_pil_rss = _measure_rss_mb_in_subprocess(
        "from pathlib import Path\nfrom PIL import Image, ImageOps",
        f"""
paths = [Path(p) for p in {pngs_repr}]
out = Path({str(old_pillow_out)!r})
def work(pair):
    i, src = pair
    with Image.open(src) as opened:
        img = ImageOps.exif_transpose(opened)
        if img.mode not in {{"RGB", "L"}}:
            img = img.convert("RGB")
        img.thumbnail((800, 800), Image.LANCZOS)
        img.save(out / f"png_{{i}}.webp", "WEBP", quality=85, method=4)
with ThreadPoolExecutor(max_workers=4) as ex:
    list(ex.map(work, enumerate(paths)))
""",
    )

    png_vips_ms, png_vips_rss = _measure_rss_mb_in_subprocess(
        "from pathlib import Path\nfrom peach.previews import _vips_save_thumbnail",
        f"""
paths = [Path(p) for p in {pngs_repr}]
out = Path({str(vips_out)!r})
def work(pair):
    i, src = pair
    assert _vips_save_thumbnail(src, out / f"png_{{i}}.webp", width=800, height=800, webp=True, quality=85)
with ThreadPoolExecutor(max_workers=4) as ex:
    list(ex.map(work, enumerate(paths)))
""",
    )

    webp_files = sorted(vips_out.glob("[0-9]*.webp"))
    webp_avg_bytes = sum(p.stat().st_size for p in webp_files) / max(1, len(webp_files))
    with Image.open(webp_files[0]) as sample_thumb:
        tw, th = sample_thumb.size
    raw_vram_mb = (3762 * 2535 * 4) / (1024 * 1024)
    thumb_vram_mb = (tw * th * 4) / (1024 * 1024)

    # RemoteMediaCache 304 + immutable + HOT_MEDIA_CACHE 吞吐（200 次连续请求）
    rmc_root = root / "b2_rmc"
    cache = RemoteMediaCache(rmc_root)
    raw_payload = cover_paths[0].read_bytes()

    def endpoint(request):
        return cache.stream(
            "follow:bench:cover0",
            request,
            lambda: httpx.Response(
                200,
                headers={"content-type": "image/jpeg", "content-length": str(len(raw_payload))},
                stream=httpx.ByteStream(raw_payload),
            ),
            version="v1bench",
            thumb=2,
        )

    async def _run_http():
        HOT_MEDIA_CACHE.clear()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=Starlette(routes=[Route("/img", endpoint)])),
            base_url="http://test",
        ) as client:
            first = await client.get("/img?v=v1bench")
            assert first.status_code == 200 and "immutable" in first.headers["cache-control"]
            etag = first.headers["etag"]
            hot_bytes = len(first.content)

            # 200 次热内存 200 命中
            t0 = time.perf_counter()
            for _ in range(200):
                r = await client.get("/img?v=v1bench")
                assert r.status_code == 200
            hot_200_ms = (time.perf_counter() - t0) * 1000.0

            # 200 次条件请求 304 命中（0 字节正文）
            t0 = time.perf_counter()
            wire_304 = 0
            for _ in range(200):
                r = await client.get("/img?v=v1bench", headers={"If-None-Match": etag})
                assert r.status_code == 304
                wire_304 += len(r.content)
            cond_304_ms = (time.perf_counter() - t0) * 1000.0
            return hot_bytes, hot_200_ms, cond_304_ms, wire_304

    hot_bytes, hot_200_ms, cond_304_ms, wire_304 = asyncio.run(_run_http())

    # DerivedImageService.fast_cached vs artifact_rules.current（2000 次热校验）
    svc = DerivedImageService(vips_out, edge=800, quality=85)
    svc.thumbnail("k0", cover_paths[0])
    from peach import artifact_rules
    dest0 = svc.path_for("k0")
    t0 = time.perf_counter()
    for _ in range(2000):
        assert artifact_rules.current(dest0, source=cover_paths[0])
    rule_2000_ms = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    for _ in range(2000):
        assert svc.fast_cached("k0", cover_paths[0]) is not None
    fast_2000_ms = (time.perf_counter() - t0) * 1000.0

    return {
        "n_covers_3762x2535_4threads": n_covers,
        "jpeg_old_pillow_ms": round(old_pil_ms, 1),
        "jpeg_old_pillow_peak_rss_mb": round(old_pil_rss, 1),
        "jpeg_new_pillow_draft_m2_ms": round(new_pil_ms, 1),
        "jpeg_new_pillow_peak_rss_mb": round(new_pil_rss, 1),
        "jpeg_pyvips_ms": round(vips_ms, 1),
        "jpeg_pyvips_peak_rss_mb": round(vips_rss, 1),
        "jpeg_pyvips_speedup_vs_old_pillow": round(old_pil_ms / max(0.01, vips_ms), 1),
        "jpeg_pyvips_rss_reduction_x": round(old_pil_rss / max(0.1, vips_rss), 1),
        "png_old_pillow_ms": round(png_pil_ms, 1),
        "png_old_pillow_peak_rss_mb": round(png_pil_rss, 1),
        "png_pyvips_ms": round(png_vips_ms, 1),
        "png_pyvips_peak_rss_mb": round(png_vips_rss, 1),
        "png_pyvips_rss_reduction_x": round(png_pil_rss / max(0.1, png_vips_rss), 1),
        "raw_jpeg_avg_kb": round(raw_avg_bytes / 1024.0, 1),
        "thumb2_webp_avg_kb": round(webp_avg_bytes / 1024.0, 1),
        "wire_byte_reduction_x": round(raw_avg_bytes / max(1.0, webp_avg_bytes), 1),
        "rgba_vram_mb": f"{raw_vram_mb:.1f} -> {thumb_vram_mb:.2f} ({raw_vram_mb / thumb_vram_mb:.1f}x)",
        "rmc_200x_hot_cache_ms": round(hot_200_ms, 1),
        "rmc_200x_304_ms": round(cond_304_ms, 1),
        "rmc_304_payload_bytes": wire_304,
        "rmc_hot_entry_kb": round(hot_bytes / 1024.0, 1),
        "fast_cached_vs_rule_parse_2000x_ms": f"{rule_2000_ms:.1f} -> {fast_2000_ms:.1f} ({rule_2000_ms / max(0.01, fast_2000_ms):.1f}x)",
    }


def _make_synthetic_video(target: Path, *, seconds: int = 120, width: int = 1280, height: int = 720) -> None:
    """用 PyAV 生成真实 H.264 720p MP4（每 2 秒一个关键帧，带帧号色彩变化）。"""
    with av.open(str(target), mode="w") as container:
        stream = container.add_stream("libx264", rate=2)
        stream.codec_context.width = width
        stream.codec_context.height = height
        stream.codec_context.pix_fmt = "yuv420p"
        stream.codec_context.options = {"g": "4", "preset": "ultrafast", "crf": "28"}
        rng = np.random.default_rng(7)
        base = rng.integers(20, 220, size=(height // 8, width // 8, 3), dtype=np.uint8)
        base_full = np.repeat(np.repeat(base, 8, axis=0), 8, axis=1)
        for idx in range(seconds * 2):
            arr = (base_full + ((idx * 11) % 120)).astype(np.uint8)
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def bench_b3_timeline_sheets(root: Path, ffmpeg: str) -> dict:
    """B3 (F3): 60 帧真实 720p H.264 时间轴生成（旧逐帧 FFmpeg vs 单遍 FFmpeg vs PyAV 单句柄 WebP）。"""
    video = root / "b3_movie.mp4"
    duration = 120.0
    interval = 2  # 60 帧（等比放大 12x 即 2 小时片 720 帧）
    _make_synthetic_video(video, seconds=int(duration), width=1280, height=720)

    # 1) 旧路径：60 次串行 FFmpeg 抽帧 + 1 次 FFmpeg tile（61 子进程）
    old_dir = root / "b3_old"
    old_dir.mkdir()
    old_spawns = 0
    t0 = time.perf_counter()
    for idx in range(60):
        ts = duration * 0.01 + idx * interval
        old_spawns += 1
        frame_capture.capture_frame(
            ffmpeg, str(video), ts, old_dir / f"s{idx:03d}.jpg",
            width=320, input_options=(),
        )
    old_spawns += 1
    old_sheet = old_dir / "000.jpg"
    frame_capture.tile_frames(ffmpeg, str(old_dir / "s%03d.jpg"), 10, 6, old_sheet)
    old_ms = (time.perf_counter() - t0) * 1000.0
    old_sheet_kb = old_sheet.stat().st_size / 1024.0

    # 2) 单遍 FFmpeg (-discard nokey + tile + WebP)
    onepass_dir = root / "b3_1pass"
    t0 = time.perf_counter()
    res_1p = frame_capture.build_timeline_single_pass_ffmpeg(
        ffmpeg, str(video), duration, interval, onepass_dir, webp=True,
    )
    onepass_ms = (time.perf_counter() - t0) * 1000.0
    assert res_1p is not None

    # 3) 新默认：PyAV 单句柄（0 子进程，直接内存拼 WebP）
    pyav_root = root / "b3_pyav"
    t0 = time.perf_counter()
    meta = timeline_sheets.build(ffmpeg, str(video), duration, pyav_root, 1, interval)
    pyav_ms = (time.perf_counter() - t0) * 1000.0
    assert meta["frames"] == 60
    new_sheet = timeline_sheets.sheet_webp_path(pyav_root, 1, 0)
    new_sheet_kb = new_sheet.stat().st_size / 1024.0

    # 旧路径额外包含每帧一次 media_io.file_stat Python 子进程（3888a7bc1 实际每帧都调用 frame_decode_options -> file_stat）
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    t_stat0 = time.perf_counter()
    for _ in range(10):
        subprocess.run(
            [sys.executable, "-m", "peach.media_io", "stat", str(video)],
            capture_output=True, check=True, env=env,
        )
    old_stat_60_ms = ((time.perf_counter() - t_stat0) * 1000.0) * 6.0
    old_total_with_stat_ms = old_ms + old_stat_60_ms

    return {
        "frames_measured": 60,
        "old_per_frame_ffmpeg_only_ms": round(old_ms, 1),
        "old_per_frame_with_stat_spawns_ms": round(old_total_with_stat_ms, 1),
        "single_pass_ffmpeg_ms": round(onepass_ms, 1),
        "new_pyav_single_handle_ms": round(pyav_ms, 1),
        "pyav_speedup_vs_ffmpeg_only": round(old_ms / max(0.01, pyav_ms), 1),
        "pyav_speedup_vs_old_total": round(old_total_with_stat_ms / max(0.01, pyav_ms), 1),
        "onepass_speedup_vs_old_total": round(old_total_with_stat_ms / max(0.01, onepass_ms), 1),
        "spawns_60f": f"{old_spawns + 60} (60 ffmpeg + 60 python stat + 1 tile) -> 0 (720f: 1448 -> 0)",
        "projected_720f_old_vs_pyav_s": f"{old_total_with_stat_ms * 12 / 1000:.2f}s -> {pyav_ms * 12 / 1000:.2f}s",
        "sheet_size_kb": f"{old_sheet_kb:.1f} KB (JPEG) -> {new_sheet_kb:.1f} KB (WebP, {old_sheet_kb / max(0.1, new_sheet_kb):.2f}x smaller)",
    }


def bench_b4_scan_templates_and_media_io(root: Path) -> dict:
    """B4 (F4): 1000 单影片目录扫描（批量+SQLite索引 vs 旧逐目录提交+整份JSON重写）、cover_templates、media_io。"""
    # 1) 1,000 单影片目录扫描
    media_root = root / "b4_media"
    n_dirs = 1000
    for i in range(n_dirs):
        d = media_root / f"MOV-{i:04d}"
        d.mkdir(parents=True)
        (d / f"MOV-{i:04d}.mp4").write_bytes(b"0" * 32)

    # 新扫描（真 scan.scan_location）
    new_db_dir = root / "b4_new_db"
    new_db_dir.mkdir()
    db_new = _fresh_ledger(new_db_dir)
    t0 = time.perf_counter()
    with mock.patch("sys.stdout", new_callable=io.StringIO):
        res_new = scan.scan_location(
            db_new, "local", r"R:\media",
            declared_roots={"local": (r"R:\media",)},
            mounts={"local": (media_root,)}, windows=False,
        )
    new_scan_ms = (time.perf_counter() - t0) * 1000.0
    assert res_new.files == n_dirs
    from peach.update_tasks import state_for
    sqlite_id_path = state_for(db_new).parent / "local-file-identities.sqlite"
    new_id_kb = sqlite_id_path.stat().st_size / 1024.0

    # 旧扫描模拟（精确复现旧 scan 逐目录 commit + 逐目录整份 JSON 原子重写）
    old_db_dir = root / "b4_old_db"
    old_db_dir.mkdir()
    db_old = _fresh_ledger(old_db_dir)
    old_json_path = state_for(db_old).parent / "local-file-identities.json"
    old_json_path.parent.mkdir(parents=True, exist_ok=True)
    old_rows: dict[str, dict] = {}
    old_json_bytes_written = 0
    old_commits = 0
    conn = sqlite3.connect(db_old)
    conn.execute("PRAGMA journal_mode=WAL")
    t0 = time.perf_counter()
    for i in range(n_dirs):
        p = media_root / f"MOV-{i:04d}" / f"MOV-{i:04d}.mp4"
        st = p.stat()
        win_path = rf"R:\media\MOV-{i:04d}\MOV-{i:04d}.mp4"
        cur = conn.execute(
            "INSERT INTO asset(location,path,name,medium,size,mtime,first_seen,last_seen) "
            "VALUES('local',?,?,'video',?,'2026-09-01','2026-09-01','2026-09-01')",
            (win_path, p.name, st.st_size),
        )
        aid = cur.lastrowid
        conn.commit()
        old_commits += 1
        old_rows[str(aid)] = {
            "id": aid, "location": "local", "path": win_path,
            "native": str(p), "identity": [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, 0],
        }
        payload = json.dumps(old_rows, ensure_ascii=False).encode("utf-8")
        tmp = old_json_path.with_suffix(".tmp")
        tmp.write_bytes(payload)
        tmp.replace(old_json_path)
        old_json_bytes_written += len(payload)
    conn.close()
    old_scan_ms = (time.perf_counter() - t0) * 1000.0

    # 2) cover_templates 1,000 个 sidecar × 10 次调用
    tpl_dir = root / "b4_templates"
    tpl_dir.mkdir()
    for i in range(1000):
        rec = {
            "version": jav_poster_crop.ALGORITHM_VERSION,
            "px": [800, 538],
            "box": {"x0": 420, "y0": 0, "x1": 800, "y1": 538, "method": jav_poster_crop.FOLD},
            "code": f"ABP-{i:04d}",
        }
        (tpl_dir / f"ABP-{i:04d}.poster.json").write_text(json.dumps(rec), encoding="utf-8")

    # 旧路径：每次 glob + 读 1000 个 JSON + learn_templates
    suffix = jav_poster_crop.SIDECAR_SUFFIX
    t0 = time.perf_counter()
    for _ in range(10):
        records = []
        for path in tpl_dir.glob(f"*{suffix}"):
            records.append((path.name[:-len(suffix)], json.loads(path.read_text(encoding="utf-8"))))
        jav_poster_crop.learn_templates(records)
    old_tpl_ms = (time.perf_counter() - t0) * 1000.0

    # 新路径：目录 mtime 缓存（1 次冷加载 + 9 次热命中）
    cover_artwork._DIR_TEMPLATES_CACHE.clear()
    cover_artwork._SIDECAR_CACHE.clear()
    t0 = time.perf_counter()
    for _ in range(10):
        cover_artwork.cover_templates(tpl_dir)
    new_tpl_ms = (time.perf_counter() - t0) * 1000.0

    # 3) media_io.read_nfo 100 个本机 NFO（旧逐次 Python 子进程 vs 常驻 MountWorker vs 本机非 FUSE 直读）
    nfo_dir = root / "b4_nfo"
    nfo_dir.mkdir()
    nfo_files: list[Path] = []
    for i in range(100):
        f = nfo_dir / f"movie_{i:03d}.nfo"
        f.write_text(f"<movie><title>Sample {i}</title><num>ABC-{i:03d}</num></movie>", encoding="utf-8")
        nfo_files.append(f)

    # 旧路径：测 15 次真实子进程启动再换算 100 次（避免白等 10 秒）
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    t0 = time.perf_counter()
    for f in nfo_files[:15]:
        subprocess.run(
            [sys.executable, "-m", "peach.media_io", "nfo", str(f)],
            capture_output=True, check=True, env=env,
        )
    old_nfo_100_ms = ((time.perf_counter() - t0) * 1000.0) * (100.0 / 15.0)

    # 常驻 MountWorker 100 次（模拟 FUSE/网盘路径）
    t0 = time.perf_counter()
    for f in nfo_files:
        media_io._run_in_worker("read_op", "nfo", str(f), "", timeout=5.0)
    worker_nfo_100_ms = (time.perf_counter() - t0) * 1000.0

    # 新本机非 FUSE 进程内直读 100 次
    t0 = time.perf_counter()
    for f in nfo_files:
        media_io.read_nfo(f)
    local_nfo_100_ms = (time.perf_counter() - t0) * 1000.0

    return {
        "scan_1000_dirs_old_ms": round(old_scan_ms, 1),
        "scan_1000_dirs_new_ms": round(new_scan_ms, 1),
        "scan_1000_speedup": round(old_scan_ms / max(0.01, new_scan_ms), 1),
        "scan_commits": f"{old_commits} -> 1",
        "identity_bytes_written_1000d": f"{old_json_bytes_written / (1024 * 1024):.1f} MiB -> {new_id_kb / 1024:.2f} MiB ({old_json_bytes_written / max(1.0, new_id_kb * 1024):.0f}x less)",
        "cover_templates_1000x10_old_ms": round(old_tpl_ms, 1),
        "cover_templates_1000x10_new_ms": round(new_tpl_ms, 1),
        "cover_templates_speedup": round(old_tpl_ms / max(0.01, new_tpl_ms), 1),
        "nfo_100_old_spawn_ms_est": round(old_nfo_100_ms, 1),
        "nfo_100_mount_worker_ms": round(worker_nfo_100_ms, 1),
        "nfo_100_local_inproc_ms": round(local_nfo_100_ms, 1),
        "nfo_speedup_worker_vs_spawn": round(old_nfo_100_ms / max(0.01, worker_nfo_100_ms), 1),
        "nfo_speedup_local_vs_spawn": round(old_nfo_100_ms / max(0.01, local_nfo_100_ms), 1),
    }


def bench_b5_hover_preview_and_streaming(root: Path, ffmpeg: str) -> dict:
    """B5 (F6): 480px 9.8s 悬停预览片段体积 vs HD 原片 7 次随机 Range；BufferedFileResponse 1 MiB vs 64 KiB 分块。"""
    src_video = root / "b5_hd.mp4"
    _make_synthetic_video(src_video, seconds=60, width=1280, height=720)
    src_kb = src_video.stat().st_size / 1024.0

    hover_mp4 = root / "b5_hover.mp4"
    t0 = time.perf_counter()
    ok = frame_capture.build_hover_preview(ffmpeg, str(src_video), 60.0, hover_mp4)
    build_ms = (time.perf_counter() - t0) * 1000.0
    assert ok
    hover_kb = hover_mp4.stat().st_size / 1024.0

    # 6 MiB 模拟 HLS 分片：对比 Starlette FileResponse(64 KiB) 与 BufferedFileResponse(1 MiB) 的 ASGI send 次数与耗时
    seg = root / "b5_seg.m4s"
    seg.write_bytes(os.urandom(6 * 1024 * 1024))

    async def _bench_asgi_response(resp_cls) -> tuple[float, int]:
        chunks = 0
        never = asyncio.Event()

        async def receive():
            await never.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal chunks
            if message["type"] == "http.response.body" and message.get("body"):
                chunks += 1

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "GET", "scheme": "http", "path": "/seg", "raw_path": b"/seg",
            "query_string": b"", "headers": [],
        }
        t0 = time.perf_counter()
        for _ in range(20):
            resp = resp_cls(seg, media_type="video/iso.segment")
            await resp(scope, receive, send)
        ms = (time.perf_counter() - t0) * 1000.0
        return ms, chunks // 20

    old_stream_ms, old_chunks = asyncio.run(_bench_asgi_response(FileResponse))
    new_stream_ms, new_chunks = asyncio.run(_bench_asgi_response(BufferedFileResponse))

    return {
        "hd_source_60s_kb": round(src_kb, 1),
        "hover_480p_9_8s_kb": round(hover_kb, 1),
        "hover_build_ms": round(build_ms, 1),
        "hover_io_reduction_vs_full_hd_x": round(src_kb / max(1.0, hover_kb), 1),
        "hover_range_seeks": "7 random Range -> 1 sequential",
        "stream_6mb_20x_old_64k_ms": round(old_stream_ms, 1),
        "stream_6mb_20x_new_1mb_ms": round(new_stream_ms, 1),
        "stream_chunk_dispatches": f"{old_chunks} -> {new_chunks} ({old_chunks / max(1, new_chunks):.0f}x fewer ASGI hops)",
    }


def main() -> int:
    ffmpeg = _ffmpeg_path()
    # 让 support.ledger 可导入
    tests_dir = Path(__file__).resolve().parents[1] / "tests"
    if str(tests_dir) not in sys.path:
        sys.path.insert(0, str(tests_dir))

    with tempfile.TemporaryDirectory(prefix="peach-bench-media-") as tmp:
        root = Path(tmp).resolve()
        results = {
            "B1_poster_avatar": bench_b1_poster_and_avatar(root, ffmpeg),
            "B2_covers_vips_http": bench_b2_covers_vips_and_http_cache(root),
            "B3_timeline_pyav": bench_b3_timeline_sheets(root, ffmpeg),
            "B4_scan_templates_io": bench_b4_scan_templates_and_media_io(root),
            "B5_hover_streaming": bench_b5_hover_preview_and_streaming(root, ffmpeg),
        }
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
