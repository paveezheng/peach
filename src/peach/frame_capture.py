"""按时间点抽单帧、把若干帧拼成一张接触印相。

九宫格（`scripts/sheets.py`）和时间轴预览（`timeline_sheets`）要的是同一件事：在给定
时间点取一帧、缩到固定宽度、若干帧拼成一张图。两处各写一份的代价不是重复，而是分叉
——网盘上那批坏色彩元数据的片子只在其中一份里被认出来并重试，另一份就永远少一批图，
而失败形态是「这些片子没有预览」，看不出是哪一份的判据少了一条。
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from .fsutil import atomic_path
from .processing_control import checkpoint, deadline_after, ffmpeg_options
from .task_control import run as run_task_process

from PIL import Image

try:
    import av as _av
except Exception:  # noqa: BLE001 - 未安装 PyAV 时自动回退 FFmpeg
    _av = None

#: 卡片悬停预览的 7 段跳跃位置与每段时长（与 `frontend/src/card-art/hover.ts` `SEG` 精确一致）。
HOVER_PREVIEW_SEGMENTS = (0.08, 0.22, 0.36, 0.50, 0.64, 0.78, 0.90)
HOVER_PREVIEW_SEGMENT_SECONDS = 1.4
HOVER_PREVIEW_WIDTH = 480


def _readable_image(path: Path) -> bool:
    """图片须完整可解码；纯色 JPEG 也算有效画面。"""
    try:
        with Image.open(path) as image:
            image.load()
            return image.width > 0 and image.height > 0
    except (OSError, ValueError, Image.DecompressionBombError):
        return False

#: 部分网盘视频把色彩原色写成 reserved（非法值），swscale 会拒绝缩放；声明为 bt709
#: 只是覆盖坏的元数据，不改动像素。
COLOR_OVERRIDE = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]

#: 只有坏色彩元数据才值得用 bt709 覆盖重试。无条件重试会让网盘超时这类必然失败的文件
#: 每帧都白跑第二次：单帧最坏耗时从 45 秒翻到 90 秒，9 帧就是 13.5 分钟。
COLOR_METADATA_ERROR = re.compile(
    r"(reserved|unsupported|invalid)[^\n]{0,60}(color|primaries|trc|space)"
    r"|(color|primaries|trc|space)[^\n]{0,60}(reserved|unsupported|invalid)",
    re.IGNORECASE,
)


def capture_frame(ffmpeg: str, path: str, timestamp: float, destination: Path, *,
                  width: int = 480, color_override: bool = False,
                  timeout: float = 45, diagnostics: dict | None = None,
                  input_options: tuple[str, ...] = ()) -> tuple[bool, str]:
    """抽一帧，返回（是否成功, stderr）。stderr 用于判断值不值得重试。

    `-ss` 在 `-i` 之前：那是输入端 seek，只解目标附近的帧。放到后面就是从头解码到
    那个时间点，两小时的片子抽最后一帧要几分钟。
    """
    destination.unlink(missing_ok=True)
    from .task_resources import media_input
    media_input(path)
    from .smb_media import input_url
    path = input_url(path)
    from .processing_traffic import CURRENT as TRAFFIC, media_statistics
    command = [ffmpeg, "-y", "-v", "verbose" if TRAFFIC.get() is not None else "error", "-rw_timeout", "8000000"]
    checkpoint('frame')
    command += ffmpeg_options(filter_option='-filter_threads')
    if color_override:
        command += COLOR_OVERRIDE
    command += input_options
    command += [
        "-ss", f"{timestamp:.2f}", "-i", path, "-frames:v", "1",
        "-vf", f"scale={int(width)}:'max(1,round(ow/dar))',setsar=1", "-q:v", "4",
        *ffmpeg_options(), str(destination),
    ]
    try:
        completed = run_task_process(command, capture_output=True, timeout=timeout,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except subprocess.TimeoutExpired as error:
        media_statistics(path, error.stderr)
        if diagnostics is not None:
            diagnostics.update(reason='timeout', returncode=None,
                               stderr=(error.stderr or b'').decode('utf-8', 'replace'))
        destination.unlink(missing_ok=True)
        return False, "ffmpeg timeout"
    stderr = (completed.stderr or b'').decode('utf-8', 'replace')
    ok = completed.returncode == 0 and _readable_image(destination)
    media_statistics(path, stderr, kind='frame', successful=ok)
    if diagnostics is not None:
        diagnostics.update(reason='success' if ok else
                           'ffmpeg_error' if completed.returncode else 'no_frame',
                           returncode=completed.returncode, stderr=stderr)
    if not ok:
        destination.unlink(missing_ok=True)
    return ok, stderr


def capture_with_retry(ffmpeg: str, path: str, timestamp: float, destination: Path,
                       *, width: int = 480, timeout: float = 45,
                       diagnostics: dict | None = None,
                       decode_options: tuple[str, ...] | None = None) -> bool:
    """抽一帧；坏色彩元数据可重试一次，同部多帧可复用 decode_options。

    None 表示现场探测，空元组表示软件解码；硬件失败仍在本帧内回退。
    """
    from .smb_media import input_url
    path = input_url(path)
    from .hardware_transcode import frame_decode_options
    deadline = deadline_after(timeout)
    hardware = frame_decode_options(ffmpeg, path) if decode_options is None else decode_options
    attempts, detail, ok = [], {}, False
    for options in ((hardware, ()) if hardware else ((),)):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        detail = {}
        ok, stderr = capture_frame(ffmpeg, path, timestamp, destination, width=width,
                                   timeout=min(10, remaining) if options else remaining,
                                   diagnostics=detail, input_options=options)
        attempts.append(dict(detail, color_override=False, hardware_decode=bool(options)))
        if not ok and COLOR_METADATA_ERROR.search(stderr) and deadline > time.monotonic():
            detail = {}
            ok, _ = capture_frame(ffmpeg, path, timestamp, destination, width=width, color_override=True,
                                  timeout=deadline - time.monotonic(), diagnostics=detail, input_options=options)
            attempts.append(dict(detail, color_override=True, hardware_decode=bool(options)))
        if ok:
            break
    if diagnostics is not None:
        diagnostics.update(detail, timestamp_seconds=timestamp, timeout_seconds=timeout,
                           attempts=attempts)
    elif not ok:
        from .error_reporting import subprocess_failure
        subprocess_failure('frame-capture', tool=ffmpeg, stderr=detail.get('stderr', ''),
                           returncode=detail.get('returncode'), timestamp_seconds=timestamp,
                           timeout_seconds=timeout, reason=detail.get('reason'),
                           attempts=[dict(attempt, stderr=attempt.get('stderr', '')[-4000:]) for attempt in attempts])
    return ok


def tile_frames(ffmpeg: str, pattern: str, columns: int, rows: int, destination: Path,
                *, timeout: float = 60) -> bool:
    """把 `pattern`（形如 `dir/s%02d.jpg`）指的那串帧拼成 columns×rows 一张。

    帧要先按连续序号改好名再进来：`image2` 读的是序号序列，中间缺一个号它就在那里停下，
    于是拼出来的图少了后半段，而命令本身照样退出 0。
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    checkpoint('frame')
    options = ffmpeg_options(filter_option='-filter_complex_threads')
    destination.unlink(missing_ok=True)
    from .error_reporting import subprocess_failure
    try:
        completed = run_task_process(
            [ffmpeg, "-y", "-v", "error", *options, "-i", pattern,
             "-filter_complex", f"tile={int(columns)}x{int(rows)}", "-q:v", "4",
             *ffmpeg_options(), str(destination)],
            capture_output=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        destination.unlink(missing_ok=True)
        subprocess_failure('frame-tile', tool=ffmpeg, error=error, timeout_seconds=timeout)
        raise
    ok = completed.returncode == 0 and _readable_image(destination)
    if not ok:
        destination.unlink(missing_ok=True)
        subprocess_failure('frame-tile', tool=ffmpeg, stderr=completed.stderr,
                           returncode=completed.returncode, reason='tile_unavailable')
    return ok


def tile_images(
    frames: Sequence[Image.Image],
    columns: int,
    rows: int,
    destination: Path,
    *,
    webp: bool | None = None,
    quality: int = 80,
) -> bool:
    """在内存里将已解码帧直接拼成 columns×rows 接触印相，省去临时 JPEG 与二次有损压缩。"""
    if not frames:
        return False
    use_webp = (destination.suffix.lower() == ".webp") if webp is None else bool(webp)
    cell_w, cell_h = frames[0].size
    if cell_w <= 0 or cell_h <= 0:
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet = Image.new("RGB", (cell_w * int(columns), cell_h * int(rows)))
    for idx, frame in enumerate(frames[: int(columns) * int(rows)]):
        img = frame if frame.size == (cell_w, cell_h) else frame.resize((cell_w, cell_h), Image.Resampling.BILINEAR)
        if img.mode != "RGB":
            img = img.convert("RGB")
        sheet.paste(img, ((idx % int(columns)) * cell_w, (idx // int(columns)) * cell_h))
    try:
        from .previews import _pyvips
        if _pyvips is not None:
            vimg = _pyvips.Image.new_from_memory(sheet.tobytes(), sheet.width, sheet.height, 3, "uchar")
            with atomic_path(destination) as temporary:
                if use_webp:
                    vimg.webpsave(os.fspath(temporary), Q=int(quality), effort=2)
                else:
                    vimg.jpegsave(os.fspath(temporary), Q=86, optimize_coding=True)
            return destination.is_file() and destination.stat().st_size > 0
    except Exception:  # noqa: BLE001 - 回退 Pillow 保存
        pass
    try:
        with atomic_path(destination) as temporary:
            if use_webp:
                sheet.save(temporary, "WEBP", quality=int(quality), method=2)
            else:
                sheet.save(temporary, "JPEG", quality=86, optimize=True)
        return destination.is_file() and destination.stat().st_size > 0
    except (OSError, ValueError):
        return False


def capture_timestamps_pyav(
    source: str,
    timestamps: Sequence[float],
    *,
    width: int = 320,
    active=lambda: True,
) -> list[Image.Image | None] | None:
    """用单句柄 PyAV 复用 1 次容器/moov 打开与 1 个解码器顺序 seek 抽多帧，零子进程启动。

    对本机 HDD、SMB 与 CloudDrive/115 仅读取关键帧字节而非整片线性扫描；
    解码器不支持或容器打不开时返回 None，由调用方平滑回退 FFmpeg。
    """
    if _av is None or not timestamps:
        return None
    from .smb_media import input_url
    target_source = input_url(source)
    results: list[Image.Image | None] = []
    try:
        with _av.open(target_source, options={"rw_timeout": "8000000"}) as container:
            if not container.streams.video:
                return None
            stream = container.streams.video[0]
            try:
                stream.codec_context.thread_type = "AUTO"
            except Exception:
                pass
            time_base = float(stream.time_base) if stream.time_base else 0.0
            if time_base <= 0:
                return None
            sar = float(stream.sample_aspect_ratio or 1)
            for ts in timestamps:
                if not active():
                    return None
                checkpoint("frame")
                picked: Image.Image | None = None
                try:
                    pts = max(0, int(ts / time_base))
                    container.seek(pts, stream=stream, backward=True, any_frame=False)
                    for frame in container.decode(stream):
                        dar = (frame.width * sar) / max(1, frame.height)
                        out_h = max(1, round(int(width) / dar))
                        rgb = frame.reformat(width=int(width), height=out_h, format="rgb24")
                        picked = rgb.to_image()
                        break
                except Exception:
                    picked = None
                results.append(picked)
    except Exception:
        return None
    return results


def build_timeline_single_pass_ffmpeg(
    ffmpeg: str,
    source: str,
    duration: float,
    interval: int,
    directory: Path,
    *,
    decode_options: tuple[str, ...] = (),
    width: int = 320,
    columns: int = 10,
    rows: int = 10,
    edge_margin: float = 0.01,
    webp: bool = True,
    timeout: float = 180,
) -> tuple[int, int] | None:
    """本机磁盘单进程 FFmpeg `-discard nokey` 一次扫完关键帧并拼图，可选转存 WebP。"""
    import tempfile
    from .smb_media import input_url
    from .previews import _pyvips

    if duration <= 0 or interval <= 0:
        return None
    expected_frames = max(0, min(columns * rows * 999, int(duration // interval)))
    if expected_frames < 2:
        return None
    target_source = input_url(source)
    directory.mkdir(parents=True, exist_ok=True)
    vf = (
        f"fps=1/{int(interval)}:start_time={duration * edge_margin:.3f},"
        f"scale={int(width)}:'max(1,round(ow/dar))',setsar=1,"
        f"tile={int(columns)}x{int(rows)}"
    )
    with tempfile.TemporaryDirectory(prefix="timeline-1pass-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        out_pattern = str(tmp_root / "%03d.jpg")
        for opts in ((decode_options, ()) if decode_options else ((),)):
            command = [
                ffmpeg, "-y", "-v", "error", "-discard", "nokey",
                *ffmpeg_options(filter_option="-filter_threads"),
                *opts,
                "-i", target_source,
                "-vf", vf,
                "-start_number", "0",
                "-q:v", "4",
                *ffmpeg_options(),
                out_pattern,
            ]
            try:
                completed = run_task_process(
                    command, capture_output=True, timeout=timeout,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            produced_files = sorted(tmp_root.glob("*.jpg"))
            if completed.returncode == 0 and produced_files:
                for idx, jpg_file in enumerate(produced_files):
                    if webp:
                        dest = directory / f"{idx:03d}.webp"
                        try:
                            if _pyvips is not None:
                                vimg = _pyvips.Image.new_from_file(os.fspath(jpg_file), access="sequential")
                                with atomic_path(dest) as tmp_out:
                                    vimg.webpsave(os.fspath(tmp_out), Q=80, effort=2)
                            else:
                                with Image.open(jpg_file) as im, atomic_path(dest) as tmp_out:
                                    im.convert("RGB").save(tmp_out, "WEBP", quality=80, method=2)
                        except Exception:
                            return None
                    else:
                        dest = directory / f"{idx:03d}.jpg"
                        with atomic_path(dest) as tmp_out:
                            tmp_out.write_bytes(jpg_file.read_bytes())
                return expected_frames, len(produced_files)
    return None


def build_hover_preview(
    ffmpeg: str,
    source: str,
    duration: float,
    destination: Path,
    *,
    width: int = HOVER_PREVIEW_WIDTH,
    timeout: float = 45,
) -> bool:
    """生成 480px 静音 H.264 悬停预览片段（严格对齐前端 `SEG` 7 段 × 1.4 秒跳跃）。

    单片段仅 ~350–600 KB，替代悬停时对数 GB 原片发起的 7 次随机 Range 寻道（~15–35 MB I/O），
    且原生兼容 MKV/HEVC/WMV 等 `/stream` 返回 415 的封装。
    """
    from .smb_media import input_url

    target_source = input_url(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    seg_len = HOVER_PREVIEW_SEGMENT_SECONDS
    if duration and duration > seg_len * len(HOVER_PREVIEW_SEGMENTS) + 1.0:
        inputs: list[str] = []
        filters: list[str] = []
        for idx, ratio in enumerate(HOVER_PREVIEW_SEGMENTS):
            start = max(0.0, min(duration - seg_len, duration * ratio))
            inputs.extend(["-ss", f"{start:.2f}", "-t", f"{seg_len:.2f}", "-i", target_source])
            filters.append(
                f"[{idx}:v]scale='min({int(width)},iw)':-2,fps=24,setsar=1,setpts=PTS-STARTPTS[v{idx}]"
            )
        concat_inputs = "".join(f"[v{idx}]" for idx in range(len(HOVER_PREVIEW_SEGMENTS)))
        filter_complex = ";".join(filters) + f";{concat_inputs}concat=n={len(HOVER_PREVIEW_SEGMENTS)}:v=1:a=0[outv]"
        cmd_body = [*inputs, "-filter_complex", filter_complex, "-map", "[outv]"]
    else:
        clip_len = min(seg_len * len(HOVER_PREVIEW_SEGMENTS), duration) if duration and duration > 0 else 9.8
        cmd_body = [
            "-t", f"{max(1.0, clip_len):.2f}", "-i", target_source,
            "-vf", f"scale='min({int(width)},iw)':-2,fps=24,setsar=1",
        ]
    try:
        with atomic_path(destination) as temporary:
            command = [
                ffmpeg, "-y", "-v", "error",
                *cmd_body,
                "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                "-f", "mp4",
                str(temporary),
            ]
            completed = run_task_process(
                command, capture_output=True, timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if completed.returncode != 0 or not temporary.is_file() or temporary.stat().st_size == 0:
                return False
        return destination.is_file() and destination.stat().st_size > 0
    except (OSError, subprocess.TimeoutExpired):
        return False
