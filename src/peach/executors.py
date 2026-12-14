"""按延迟类型隔离的线程池舱壁，避免慢外网或重 CPU 请求挤占快速本地 API。"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, TypeVar

T = TypeVar("T")

_LOG = logging.getLogger(__name__)

#: 本地 SQLite 与本地磁盘缓存未命中的快速路径线程池。
FAST_LOCAL_THREADS = 16
#: 外部网络请求、AI 服务与远端抓取专用的高延迟线程池。
EXTERNAL_NET_THREADS = 24
#: 图片编解码、压缩等 CPU 密集型任务专用的有界线程池。
MEDIA_CPU_THREADS = 6

_LOCK = threading.Lock()


def _new_fast_local() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=FAST_LOCAL_THREADS, thread_name_prefix="PeachFastLocal")


def _new_external_net() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=EXTERNAL_NET_THREADS, thread_name_prefix="PeachExternalNet")


def _new_media_cpu() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=MEDIA_CPU_THREADS, thread_name_prefix="PeachMediaCpu")


FAST_LOCAL_POOL: ThreadPoolExecutor = _new_fast_local()
EXTERNAL_NET_POOL: ThreadPoolExecutor = _new_external_net()
MEDIA_CPU_POOL: ThreadPoolExecutor = _new_media_cpu()


async def _run_in_pool(pool: ThreadPoolExecutor, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(fn, *args, **kwargs) if (args or kwargs) else fn
    return await loop.run_in_executor(pool, ctx.run, call)


async def run_in_fast_local(fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """在快速本地池运行同步函数，并透传当前 ContextVar。"""
    return await _run_in_pool(FAST_LOCAL_POOL, fn, *args, **kwargs)


async def run_in_external_net(fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """在外部网络池运行慢 I/O 函数，与本地快速请求隔离。"""
    return await _run_in_pool(EXTERNAL_NET_POOL, fn, *args, **kwargs)


async def run_in_media_cpu(fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """在媒体 CPU 池运行同步编解码或压缩任务。"""
    return await _run_in_pool(MEDIA_CPU_POOL, fn, *args, **kwargs)


def run_background(fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> None:
    """异步投递低优先级后台维护（如会话 last_seen 刷新），失败仅记日志不阻塞主请求。"""
    def _runner() -> None:
        try:
            fn(*args, **kwargs)
        except Exception:
            _LOG.debug("background executor task failed", exc_info=True)

    try:
        FAST_LOCAL_POOL.submit(_runner)
    except RuntimeError:
        # 关闭期间池已退场，忽略非关键后台维护。
        pass


def shutdown_executors() -> None:
    """应用关闭时回收全部舱壁线程池并换上惰性新池，便于托盘重启与测试复用。"""
    global FAST_LOCAL_POOL, EXTERNAL_NET_POOL, MEDIA_CPU_POOL
    with _LOCK:
        retired = (FAST_LOCAL_POOL, EXTERNAL_NET_POOL, MEDIA_CPU_POOL)
        FAST_LOCAL_POOL = _new_fast_local()
        EXTERNAL_NET_POOL = _new_external_net()
        MEDIA_CPU_POOL = _new_media_cpu()
    for pool in retired:
        pool.shutdown(wait=False, cancel_futures=True)
