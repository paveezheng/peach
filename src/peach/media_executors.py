from __future__ import annotations

import asyncio
import atexit
import contextvars
import functools
import os
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email.utils import formatdate
from hashlib import md5
from pathlib import Path
from typing import Any, Callable, TypeVar

from starlette.responses import Response

T = TypeVar("T")


class CachedFileResponse(Response):
    """事件循环热内存字节响应，保留 `.path` 属性以兼容期待 `FileResponse` 接口的调用方。"""

    def __init__(self, path: Path, content: bytes, **kwargs: Any) -> None:
        super().__init__(content=content, **kwargs)
        self.path = path

#: CPU 密集型媒体任务池（Pillow 缩略图/裁切、WebP 编码、YuNet 人脸探测、本地预览合成）。
#: 独立于 AnyIO 默认 40 线程池，避免突发媒体生成拖慢普通目录与健康检查请求。
MEDIA_CPU_WORKERS = min(8, max(4, os.cpu_count() or 4))

#: 外部网络拉图池（/follow-image、/cover-image、/follow-avatar、/work-icon、/link-mark、/jav-image）。
#: 上游源慢或超时时只占外部网络池，不挤占本地命中路径与 API 线程池。
MEDIA_NET_WORKERS = 24

#: 热缩略图字节 LRU 缓存上限（32 MiB）与单文件上限（256 KiB）。
HOT_MEDIA_CACHE_MAX_BYTES = 32 * 1024 * 1024
HOT_MEDIA_MAX_ENTRY_BYTES = 256 * 1024

_POOL_LOCK = threading.Lock()
_CPU_POOL: ThreadPoolExecutor | None = None
_NET_POOL: ThreadPoolExecutor | None = None


def media_cpu_pool() -> ThreadPoolExecutor:
    global _CPU_POOL
    pool = _CPU_POOL
    if pool is None:
        with _POOL_LOCK:
            pool = _CPU_POOL
            if pool is None:
                pool = ThreadPoolExecutor(
                    max_workers=MEDIA_CPU_WORKERS,
                    thread_name_prefix="peach-media-cpu",
                )
                _CPU_POOL = pool
    return pool


def media_net_pool() -> ThreadPoolExecutor:
    global _NET_POOL
    pool = _NET_POOL
    if pool is None:
        with _POOL_LOCK:
            pool = _NET_POOL
            if pool is None:
                pool = ThreadPoolExecutor(
                    max_workers=MEDIA_NET_WORKERS,
                    thread_name_prefix="peach-media-net",
                )
                _NET_POOL = pool
    return pool


def shutdown_media_executors() -> None:
    """进程退出或测试收尾时回收隔离线程池。"""
    global _CPU_POOL, _NET_POOL
    with _POOL_LOCK:
        cpu, net = _CPU_POOL, _NET_POOL
        _CPU_POOL = None
        _NET_POOL = None
    for pool in (cpu, net):
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=False)


atexit.register(shutdown_media_executors)


async def run_media_cpu(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """在隔离的媒体 CPU 池执行阻塞函数，并保留当前上下文变量。"""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(func, *args, **kwargs)
    return await loop.run_in_executor(media_cpu_pool(), ctx.run, call)


async def run_media_net(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """在隔离的外部媒体网络池执行阻塞函数，并保留当前上下文变量。"""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(func, *args, **kwargs)
    return await loop.run_in_executor(media_net_pool(), ctx.run, call)


def stat_token(stat_result: os.stat_result) -> tuple[int, int, int]:
    """文件代际三元组 `(mtime_ns, size, ino)`：同大小同秒原子替换也能立即识别。"""
    return (stat_result.st_mtime_ns, stat_result.st_size, stat_result.st_ino)


def starlette_etag(stat_result: os.stat_result) -> str:
    """与 Starlette `FileResponse` 一致的 ETag 算法，保证热缓存路径与磁盘回落 ETag 相同。"""
    etag_base = f"{stat_result.st_mtime}-{stat_result.st_size}"
    return f'"{md5(etag_base.encode(), usedforsecurity=False).hexdigest()}"'


def http_last_modified(stat_result: os.stat_result) -> str:
    return formatdate(stat_result.st_mtime, usegmt=True)


@dataclass(frozen=True, slots=True)
class HotMediaEntry:
    data: bytes
    media_type: str | None
    etag: str
    last_modified: str
    mtime_ns: int
    size: int
    source_token: tuple[int, int, int] | None = None


class HotMediaByteCache:
    """热缩略图与小图标的内存字节 LRU 缓存。

    以 `(path_str, mtime_ns, size, ino)` 为键；文件被替换或修改时自动未命中，
    避免事件循环外频繁开闭小文件与多次线程池切换。
    """

    def __init__(
        self,
        max_bytes: int = HOT_MEDIA_CACHE_MAX_BYTES,
        max_entry_bytes: int = HOT_MEDIA_MAX_ENTRY_BYTES,
    ) -> None:
        self.max_bytes = max_bytes
        self.max_entry_bytes = max_entry_bytes
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[str, int, int, int], HotMediaEntry] = OrderedDict()
        self._total_bytes = 0
        self.hits = 0
        self.misses = 0

    def get(
        self,
        path: Path | str,
        stat_result: os.stat_result,
        *,
        source_token: tuple[int, int, int] | None = None,
    ) -> HotMediaEntry | None:
        key = (os.fspath(path), stat_result.st_mtime_ns, stat_result.st_size, stat_result.st_ino)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self.misses += 1
                return None
            if source_token is not None and entry.source_token != source_token:
                self.misses += 1
                return None
            self._entries.move_to_end(key)
            self.hits += 1
            return entry

    def put(
        self,
        path: Path | str,
        stat_result: os.stat_result,
        data: bytes,
        media_type: str | None,
        *,
        source_token: tuple[int, int, int] | None = None,
    ) -> HotMediaEntry:
        entry = HotMediaEntry(
            data=data,
            media_type=media_type,
            etag=starlette_etag(stat_result),
            last_modified=http_last_modified(stat_result),
            mtime_ns=stat_result.st_mtime_ns,
            size=stat_result.st_size,
            source_token=source_token,
        )
        size = len(data)
        if size > self.max_entry_bytes or size > self.max_bytes:
            return entry
        key = (os.fspath(path), stat_result.st_mtime_ns, stat_result.st_size, stat_result.st_ino)
        with self._lock:
            existing = self._entries.pop(key, None)
            if existing is not None:
                self._total_bytes -= len(existing.data)
            while self._entries and self._total_bytes + size > self.max_bytes:
                _, evicted = self._entries.popitem(last=False)
                self._total_bytes -= len(evicted.data)
            self._entries[key] = entry
            self._total_bytes += size
        return entry

    def get_or_load(
        self,
        path: Path,
        stat_result: os.stat_result,
        media_type: str | None,
        *,
        source_token: tuple[int, int, int] | None = None,
    ) -> HotMediaEntry | None:
        """命中直接返回内存字节；未命中且不超单文件上限时读入缓存，超大文件返回 None 走流式响应。"""
        if stat_result.st_size > self.max_entry_bytes:
            return None
        cached = self.get(path, stat_result, source_token=source_token)
        if cached is not None:
            return cached
        try:
            data = path.read_bytes()
        except OSError:
            return None
        if len(data) != stat_result.st_size:
            return None
        return self.put(path, stat_result, data, media_type, source_token=source_token)

    def invalidate_path(self, path: Path | str) -> None:
        target = os.fspath(path)
        with self._lock:
            stale = [key for key in self._entries if key[0] == target]
            for key in stale:
                removed = self._entries.pop(key)
                self._total_bytes -= len(removed.data)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0
            self.hits = 0
            self.misses = 0

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return self._total_bytes


HOT_MEDIA_CACHE = HotMediaByteCache()
