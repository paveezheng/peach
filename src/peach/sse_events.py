"""多路复用 SSE 事件总线：将轮询转为进程内脏计数推送，兼顾跨进程与只读副本对账。"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import AsyncIterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .executors import run_in_fast_local
from .ingest_notices import NOTICES

try:
    import msgspec as _msgspec
    _MSGSPEC_ENCODER = _msgspec.json.Encoder()
except ImportError:  # pragma: no cover
    _msgspec = None
    _MSGSPEC_ENCODER = None

try:
    import orjson as _orjson
except ImportError:  # pragma: no cover
    _orjson = None

#: 无变更时的 SSE 保活注释帧，9 字节且不会触发前端事件处理。
HEARTBEAT_FRAME = b": ping\n\n"
#: 默认保活周期（秒）。
DEFAULT_HEARTBEAT_SECONDS = 30.0
#: 只读副本或外部 CLI 写入的文件 stat 对账间隔（秒）；文件未变时不执行任何 SQL。
DEFAULT_RECONCILE_SECONDS = 5.0
#: 单次推送后短合并窗口（秒），避免批量写账本时连续刷屏。
DEFAULT_COALESCE_SECONDS = 0.05


def _encode_json(payload: Any) -> bytes:
    if _MSGSPEC_ENCODER is not None:
        try:
            return _MSGSPEC_ENCODER.encode(payload)
        except TypeError:
            pass
    if _orjson is not None:
        try:
            return _orjson.dumps(payload)
        except TypeError:
            pass
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


class EventBus:
    """进程内 SSE 事件总线。

    每个 WebContract / 应用实例持有一份独立总线：
    - 进程内写入（`cache_bust`、`TaskRunStore`、目录监视器、账本迁移）通过 `notify()`
      递增单调计数并立即唤醒全部异步订阅者；
    - 外部 CLI 或只读副本同步通过共享的 `(ledger.db, ledger.db-wal)` stat 签名探测，
      文件未变时保持 0 SQL 查询；
    - 完整保留 `1fd0fa77b` 的按版本键 30 秒节流窗口与立即放行语义。
    """

    def __init__(self, db_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._db_path = Path(db_path) if db_path is not None else None
        self._result_seq = 1
        self._tasks_seq = 1
        self._notices_seq = 1
        self._migration_seq = 1
        self._closed = False
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self._last_db_check = 0.0
        self._db_sig: tuple[tuple[int, int] | None, tuple[int, int] | None] | None = None
        if self._db_path is not None:
            self._db_sig = self._read_db_sig()
        # 共享快照合并缓存：(include_task_notices -> (counters, payload_bytes, dedup_key, next_flush_at))
        self._snapshot_cache: dict[bool, tuple[tuple[Any, ...], bytes, tuple[Any, ...], float | None]] = {}

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def _read_db_sig(self) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
        assert self._db_path is not None
        wal = Path(f"{self._db_path}-wal")
        return (_file_sig(self._db_path), _file_sig(wal))

    def snapshot_counters(self) -> tuple[int, int, int, int, str, int]:
        with self._lock:
            return (
                self._result_seq,
                self._tasks_seq,
                self._notices_seq,
                self._migration_seq,
                NOTICES.epoch,
                NOTICES._next,
            )

    def notify(self, topic: str = "result") -> int:
        """标记某个主题有更新，线程安全地唤醒全部等待中的 SSE 订阅者。"""
        with self._lock:
            if topic in ("result", "all"):
                self._result_seq += 1
            if topic in ("tasks", "all"):
                self._tasks_seq += 1
            if topic in ("notices", "all"):
                self._notices_seq += 1
            if topic in ("migration", "all"):
                self._migration_seq += 1
            if self._db_path is not None and topic in ("result", "tasks", "all"):
                self._db_sig = self._read_db_sig()
                self._last_db_check = time.monotonic()
            self._snapshot_cache.clear()
            seq = self._result_seq + self._tasks_seq + self._notices_seq + self._migration_seq
            subscribers = list(self._subscribers)
        self._wake(subscribers)
        return seq

    def reconcile_external(self, *, min_interval: float = DEFAULT_RECONCILE_SECONDS) -> bool:
        """仅靠两次 stat 核对外部进程或只读副本是否改过账本；多标签页共享同一检查节拍。"""
        if self._db_path is None:
            return False
        now = time.monotonic()
        with self._lock:
            if now - self._last_db_check < min_interval:
                return False
            self._last_db_check = now
        sig = self._read_db_sig()
        with self._lock:
            if self._db_sig == sig:
                return False
            self._db_sig = sig
            self._result_seq += 1
            self._tasks_seq += 1
            self._snapshot_cache.clear()
            subscribers = list(self._subscribers)
        self._wake(subscribers)
        return True

    def close(self) -> None:
        with self._lock:
            self._closed = True
            subscribers = list(self._subscribers)
        self._wake(subscribers)

    @staticmethod
    def _wake(subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]) -> None:
        for loop, event in subscribers:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass

    @contextmanager
    def _subscribe(self):
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        token = (loop, event)
        with self._lock:
            closed = self._closed
            if not closed:
                self._subscribers.add(token)
        if closed:
            event.set()
        try:
            yield event
        finally:
            with self._lock:
                self._subscribers.discard(token)

    def _next_throttle_flush(self, contract: Any, now: float) -> float | None:
        """若存在被 30 秒节流窗暂扣的版本键或空闲衔接窗，计算最早到期时刻以便按时补推。"""
        from .web_tasks import RESULT_UPDATE_INTERVAL

        earliest: float | None = None
        idle_until = getattr(contract, "idle_batch_until", 0.0)
        if not getattr(contract, "idle_batch_active", False) and idle_until > now:
            earliest = idle_until
        with contract.cache_lock:
            published = contract.published_versions
        if published is None:
            return earliest
        entries, _ = published
        for published_at, _ in entries.values():
            due = published_at + RESULT_UPDATE_INTERVAL
            if due > now and (earliest is None or due < earliest):
                earliest = due
        return earliest

    def _compute_payload(self, contract: Any, *, include_task_notices: bool) -> tuple[bytes, tuple[Any, ...], float | None]:
        from .web_state import revision_snapshot
        from .web_tasks import q_result_updates

        counters = self.snapshot_counters()
        now = time.monotonic()
        with self._lock:
            cached = self._snapshot_cache.get(include_task_notices)
            if cached is not None:
                cached_counters, cached_bytes, cached_dedup, cached_flush = cached
                if cached_counters == counters and (cached_flush is None or now < cached_flush):
                    return cached_bytes, cached_dedup, cached_flush

        args = {"task_notices": "1"} if include_task_notices else {}
        with revision_snapshot():
            data = q_result_updates(contract, args)
        result_seq, tasks_seq, notices_seq, migration_seq, _, _ = counters
        dedup_key = (_encode_json(data), tasks_seq, notices_seq, migration_seq)
        payload = {
            **data,
            "tasks_seq": tasks_seq,
            "notices_seq": notices_seq,
            "migration_seq": migration_seq,
            "seq": result_seq + tasks_seq + notices_seq + migration_seq,
        }
        encoded = _encode_json(payload)
        next_flush = (
            self._next_throttle_flush(contract, time.monotonic())
            if (data.get("busy") or contract.is_idle_batch_active(time.monotonic()))
            else None
        )
        with self._lock:
            self._snapshot_cache[include_task_notices] = (counters, encoded, dedup_key, next_flush)
        return encoded, dedup_key, next_flush

    async def stream(
        self,
        contract: Any,
        request: Any,
        *,
        include_task_notices: bool = False,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        reconcile_seconds: float = DEFAULT_RECONCILE_SECONDS,
        coalesce_seconds: float = DEFAULT_COALESCE_SECONDS,
        max_events: int | None = None,
    ) -> AsyncIterator[bytes]:
        """生成 SSE 字节流：首帧立即下发基线，后续仅在状态变化时推送，空闲时每 30 秒发保活帧。"""
        sent_events = 0
        last_sent_dedup: tuple[Any, ...] | None = None
        last_counters: tuple[Any, ...] | None = None
        next_flush: float | None = None
        last_heartbeat = time.monotonic()
        with self._subscribe() as wake_event:
            while not self.closed:
                if await request.is_disconnected():
                    break
                now = time.monotonic()
                current_counters = self.snapshot_counters()
                flush_due = next_flush is not None and now >= next_flush
                if last_counters is None or current_counters != last_counters or flush_due:
                    payload, dedup_key, next_flush = await run_in_fast_local(
                        self._compute_payload,
                        contract,
                        include_task_notices=include_task_notices,
                    )
                    last_counters = self.snapshot_counters()
                    if dedup_key != last_sent_dedup:
                        last_sent_dedup = dedup_key
                        last_heartbeat = time.monotonic()
                        yield b"data: " + payload + b"\n\n"
                        sent_events += 1
                        if max_events is not None and sent_events >= max_events:
                            break
                if self.closed or await request.is_disconnected():
                    break

                # 计算下一次需要醒来的最短时间（保活、只读副本 stat 对账、或 30 秒节流窗到期）。
                now = time.monotonic()
                hb_wait = max(0.05, heartbeat_seconds - (now - last_heartbeat))
                wait_for = min(hb_wait, max(0.2, reconcile_seconds))
                if next_flush is not None:
                    wait_for = min(wait_for, max(0.05, next_flush - now))

                wake_event.clear()
                # 避免 clear 之前刚到达的通知被睡过。
                if self.closed or self.snapshot_counters() != last_counters:
                    continue
                try:
                    await asyncio.wait_for(wake_event.wait(), timeout=wait_for)
                    if coalesce_seconds > 0 and not self.closed:
                        await asyncio.sleep(coalesce_seconds)
                except asyncio.TimeoutError:
                    if self.closed or await request.is_disconnected():
                        break
                    # 仅靠两次 stat 探测外部写入；若无变化则不触发线程池与 SQL。
                    changed = self.reconcile_external(min_interval=reconcile_seconds)
                    now_after = time.monotonic()
                    if not changed and now_after - last_heartbeat >= heartbeat_seconds:
                        last_heartbeat = now_after
                        yield HEARTBEAT_FRAME
