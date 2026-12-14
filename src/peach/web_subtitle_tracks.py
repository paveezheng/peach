"""播放器的字幕轨：账本登记的与同目录发现的字幕行、每条能不能播，以及还没选过时默认打开的中文轨。

媒体路由（列字幕、取一条字幕）与字幕记忆路由（自动中文字幕）都要这份清单，放在 web 层，两个路由各自来取。
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import os
import threading
import time
from pathlib import Path

from . import interface_text, media_io, subtitles
from .media import bounded_normalized_path, normalized_path
from .platform import within_root
from .scan import VIDEO


#: 单份字幕的读取上限。两小时的片子字幕撑死几百 KB；比这更大的多半不是字幕，
#: 整份读进内存的代价不该由播放器那一次请求承担。
SUBTITLE_BYTE_LIMIT = 4 * 1024 * 1024
#: 短周期字幕字节 LRU 缓存：列字幕刚从 NAS/网盘读完验码后，紧接的取轨请求直接命中内存，避免双倍回源。
SUBTITLE_CACHE_TTL = 30.0
SUBTITLE_CACHE_MAX_BYTES = 16 * 1024 * 1024
SUBTITLE_CACHE_MAX_ENTRIES = 64
_SUBTITLE_CACHE: OrderedDict[str, tuple[float, tuple[int, int, int] | None, bytes]] = OrderedDict()
_SUBTITLE_CACHE_BYTES = 0
_SUBTITLE_CACHE_LOCK = threading.Lock()


def subtitle_etag(data: bytes) -> str:
    return f'"{hashlib.sha256(data).hexdigest()[:32]}"'


def clear_subtitle_cache() -> None:
    global _SUBTITLE_CACHE_BYTES
    with _SUBTITLE_CACHE_LOCK:
        _SUBTITLE_CACHE.clear()
        _SUBTITLE_CACHE_BYTES = 0


def _cache_get(path_key: str, now: float) -> tuple[tuple[int, int, int] | None, bytes] | None:
    global _SUBTITLE_CACHE_BYTES
    with _SUBTITLE_CACHE_LOCK:
        entry = _SUBTITLE_CACHE.get(path_key)
        if entry is None:
            return None
        cached_at, stamp, data = entry
        if now - cached_at >= SUBTITLE_CACHE_TTL:
            _SUBTITLE_CACHE.pop(path_key, None)
            _SUBTITLE_CACHE_BYTES -= len(data)
            return None
        _SUBTITLE_CACHE.move_to_end(path_key)
        return stamp, data


def _cache_put(path_key: str, stamp: tuple[int, int, int] | None, data: bytes, now: float) -> None:
    global _SUBTITLE_CACHE_BYTES
    size = len(data)
    if size > SUBTITLE_CACHE_MAX_BYTES:
        return
    with _SUBTITLE_CACHE_LOCK:
        prev = _SUBTITLE_CACHE.pop(path_key, None)
        if prev is not None:
            _SUBTITLE_CACHE_BYTES -= len(prev[2])
        while _SUBTITLE_CACHE and (
            _SUBTITLE_CACHE_BYTES + size > SUBTITLE_CACHE_MAX_BYTES
            or len(_SUBTITLE_CACHE) >= SUBTITLE_CACHE_MAX_ENTRIES
        ):
            _, evicted = _SUBTITLE_CACHE.popitem(last=False)
            _SUBTITLE_CACHE_BYTES -= len(evicted[2])
        _SUBTITLE_CACHE[path_key] = (now, stamp, data)
        _SUBTITLE_CACHE_BYTES += size


def _subtitle_rows(state, asset_id: int):
    """资产本身加它的字幕行。资产不存在时抛 `MediaNotFound`，由 `api.py` 收口。

    同目录发现要列正片目录（POSIX 上连路径解析也要问盘），网盘在期限内答不上时只列账本里登记的。
    """
    asset = state.media_engine.asset(asset_id)
    with state.database.read_connection() as connection:
        rows = [dict(row) for row in subtitles.subtitles_for(connection, asset_id)]
    if asset.path:
        try:
            rows.extend(_sidecar_rows(state, asset, rows))
        except TimeoutError:
            pass
    return asset, rows


def _sidecar_rows(state, asset, rows) -> list[dict]:
    video = bounded_normalized_path(asset.path)
    if not any(within_root(video, root) for root in state.media_engine.filesystem.allowed_roots):
        return []
    known = media_io.bounded(media_io.mount_key(video), lambda: {
        str(normalized_path(row["path"])).casefold() for row in rows})
    # 列表一次、每条轨各一次都走这里；目录列举按视频路径缓存，网盘目录不每次列一遍。
    listings = getattr(state, "sidecar_listings", None)
    found = (listings.discover(video, VIDEO) if listings is not None
             else subtitles.discover_sidecars(video, VIDEO))
    return [row for row in found if row["path"].casefold() not in known]


def _subtitle_path(state, asset, row) -> Path | None:
    """字幕文件在本机的位置；逃出正片所在目录或授权根一律拒绝。

    路径来自账本或同目录发现，这一层仍核对当前媒体授权根。
    """
    if not asset.path:
        return None
    directory = bounded_normalized_path(asset.path).parent
    path = bounded_normalized_path(row["path"])
    if str(path.parent).casefold() != str(directory).casefold():
        return None
    if not any(within_root(path, root)
               for root in state.media_engine.filesystem.allowed_roots):
        return None
    return path


def _subtitle_bytes(state, asset, row) -> tuple[bytes | None, str]:
    """字幕文件的内容，以及取不到时的原因 id（`labels.routesMedia.subtitle.<id>`）。原因进列表给人看。"""
    try:
        path = _subtitle_path(state, asset, row)
    except OSError:
        return None, "notFound"
    if path is None:
        return None, "outsideFolder"
    path_key = os.fspath(path).casefold()
    now = time.monotonic()
    cached = _cache_get(path_key, now)

    def read() -> tuple[tuple[int, int, int] | None, bytes | None]:
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size, getattr(st, "st_ino", 0))
        if cached is not None and cached[0] == stamp:
            return stamp, cached[1]
        if st.st_size > SUBTITLE_BYTE_LIMIT:
            return stamp, None
        return stamp, path.read_bytes()

    try:
        stamp, data = media_io.bounded(media_io.mount_key(path), read)
    except OSError:
        return None, "notFound"
    if data is None:
        return None, "tooLarge"
    if cached is None or cached[0] != stamp:
        _cache_put(path_key, stamp, data, now)
    return data, ""


def _subtitle_note(state, asset, row) -> str:
    """这一条为什么不能播的原因 id；能播返回空串。"""
    if not subtitles.is_playable_format(row["format"]):
        return "imageBased"
    data, note = _subtitle_bytes(state, asset, row)
    if data is None:
        return note
    try:
        subtitles.decode(data)
    except subtitles.SubtitleUndecodable:
        return "encodingUnknown"
    return ""


def subtitle_tracks(state, asset_id: int) -> list[dict]:
    """播放器可用的字幕轨：稳定文件身份、旧登记身份、地址与不能播的原因。"""
    asset, rows = _subtitle_rows(state, asset_id)
    tracks = []
    for index, row in enumerate(rows):
        note = _subtitle_note(state, asset, row)
        # 账本里登记成通用中文（`zh`）的旧行，文件名写明简繁（`zh-CN`、`zh-TW`）时按文件名细分，不改账本。
        language = row["language"]
        named = subtitles.language_of(row["name"])
        if not language or (language == "zh" and named.startswith("zh-")):
            language = named or language
        tracks.append({
            "id": f"sidecar:{subtitles.file_key(row['name'])}",
            "legacy_id": f"sidecar:{row['id']}" if isinstance(row["id"], int) else None,
            "index": index,
            "name": row["name"],
            "format": row["format"],
            "language": language,
            "label": subtitles.track_label(row["name"], language, asset.name),
            "pairing": row["pairing"],
            "note": interface_text.text(f"server:labels.routesMedia.subtitle.{note}") if note else "",
            "note_code": f"labels.routesMedia.subtitle.{note}" if note else "",
            "playable": not note,
            "src": f"/api/assets/{asset_id}/subtitles/{index}?track={subtitles.file_key(row['name'])}",
        })
    return tracks


def preferred_chinese(state, asset_id: int) -> str | None:
    """还没选过字幕时默认打开哪一条：可播放的中文轨，按简体、通用中文、繁体的顺序。"""
    candidates = [track for track in subtitle_tracks(state, asset_id)
                  if track["playable"] and (track["language"] or "").lower().split("-")[0] == "zh"]
    order = {"zh-hans": 0, "zh-cn": 0, "zh-sg": 0, "zh": 1}
    chosen = min(candidates, key=lambda track: order.get(track["language"].lower(), 2), default=None)
    return chosen["id"] if chosen else None
