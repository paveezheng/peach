from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
import weakref
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .catalog_rules import is_jav_code, normalise_code_key, sql_is_local_extra
from .entities import normalize_entity_name
from .migrations import readonly_uri
from .regions import infer_region
from .user_messages import UserFacingError

LOGGER = logging.getLogger(__name__)

#: 没给 `timeout` 的写入在进程内写锁上最多排队多久。正常事务都是毫秒到秒级；
#: 等满还没轮到，说明持有者卡在锁里做了不该做的事（比如网盘 IO），排下去只会让全进程写入陪着停。
WRITE_LOCK_SECONDS = 120.0

#: 空闲只读连接池上限。每个长连接保留已解析的 schema、UDF 与 64 MiB 页缓存，
#: 避免每次只读查询反复 `sqlite3.connect` 重解析 170+ 触发器与 70+ 索引。
READ_POOL_MAX = 16

#: 单连接页缓存（64 MiB）与安全上限内存映射（256 MiB，关闭与恢复时全部释放以避免 Windows 占锁）。
SQLITE_CACHE_SIZE = -65536
SQLITE_MMAP_SIZE = 268_435_456
SQLITE_DEFAULT_BUSY_TIMEOUT_MS = 30_000

#: 当前线程是不是后台写入者，见 `in_background`。
_WRITER = threading.local()


class _PooledWriteConnection(sqlite3.Connection):
    """持久写连接子类：事务已在 `write_transaction` 开启 `BEGIN IMMEDIATE`，忽略调用方重复的 `BEGIN` 语句。"""

    def execute(self, sql, parameters=()):
        if (
            self.in_transaction
            and isinstance(sql, str)
            and sql.lstrip()[:5].upper() == "BEGIN"
            and sql.strip().rstrip(";").upper() in (
                "BEGIN", "BEGIN IMMEDIATE", "BEGIN DEFERRED", "BEGIN EXCLUSIVE",
            )
        ):
            return self.cursor()
        return super().execute(sql, parameters) if parameters != () else super().execute(sql)


def _close_connection(connection: sqlite3.Connection | None) -> None:
    if connection is None:
        return
    try:
        connection.close()
    except sqlite3.Error:
        pass


def _close_pools(
    lock: threading.Lock,
    idle: list[tuple[tuple, sqlite3.Connection]],
    write_slot: list[tuple[tuple, sqlite3.Connection, int] | None],
) -> None:
    with lock:
        connections = [connection for _, connection in idle]
        idle.clear()
        write_entry = write_slot[0]
        write_slot[0] = None
    for connection in connections:
        _close_connection(connection)
    if write_entry is not None:
        _close_connection(write_entry[1])


def flush_fts_dirty(connection: sqlite3.Connection) -> int:
    """将事务内累积的 `fts_dirty` 一次性刷新到 `asset_search`（只在写事务提交前调用）。"""
    dirty_ids = [int(row[0]) for row in connection.execute("SELECT asset_id FROM fts_dirty")]
    if not dirty_ids:
        return 0
    # FTS5 的 `WHERE rowid IN (SELECT ...)` 会退化为全虚表扫描；改逐行 `WHERE rowid=?` 走 O(1) 点删。
    connection.executemany("DELETE FROM asset_search WHERE rowid=?", [(aid,) for aid in dirty_ids])
    connection.execute(
        "INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms) "
        "SELECT asset_id,asset_id,name,code,entities,search_terms "
        "FROM asset_search_source WHERE asset_id IN (SELECT asset_id FROM fts_dirty)"
    )
    connection.execute("DELETE FROM fts_dirty")
    return len(dirty_ids)


class LedgerWriteBusy(UserFacingError, sqlite3.OperationalError):
    """进程内写锁等到期限仍没轮到。仍是 `sqlite3.OperationalError` 且标成 `SQLITE_BUSY`：
    任务重试、结算重试和诊断分类都按「数据库忙」接住它。"""

    status_code = 503

    def __init__(self, seconds: float):
        super().__init__("errors.ledger.writeBusy", {"seconds": round(seconds)})
        self.sqlite_errorcode = sqlite3.SQLITE_BUSY
        self.sqlite_errorname = "SQLITE_BUSY"


class LedgerWriteCorrupt(UserFacingError, sqlite3.DatabaseError):
    """已确认损坏的账本需要先从备份恢复。"""

    status_code = 503

    def __init__(self):
        super().__init__("errors.ledger.writeCorrupt")


def is_ledger_corruption(error: sqlite3.Error) -> bool:
    code = getattr(error, "sqlite_errorcode", 0) & 0xff
    return code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def in_background(target):
    """把线程入口包成后台写入者：它提交的写入只让页面缓存「过期」，读者可以先拿旧值（ADR-0146）。

    没包的线程照旧按前台算：测试、请求处理与显式失效写完就要读到新值。
    """
    def run(*args, **kwargs):
        _WRITER.background = True
        return target(*args, **kwargs)
    return run


def writing_in_background() -> bool:
    return getattr(_WRITER, "background", False)


class LedgerDatabase:
    """Shared SQLite connection and transaction boundary for one Peach app."""

    def __init__(self, db_path: Path, *, media_roots=()):
        self.db_path = Path(db_path)
        self.media_roots = tuple(media_roots)
        self._resolved_source = self.db_path
        self._resolved_path = str(self.db_path.resolve())
        self.write_lock = threading.Lock()
        self.corrupted = False
        self._integrity_lock = threading.Lock()
        self._restore_generation = 0
        self._wal_identity: tuple | None = None
        self._fts_defer_identity: tuple | None = None
        self._fts_defer_supported = False
        self._pool_lock = threading.Lock()
        self._idle_reads: list[tuple[tuple, sqlite3.Connection]] = []
        self._write_slot: list[tuple[tuple, sqlite3.Connection, int] | None] = [None]
        self._active_read = threading.local()
        self._finalizer = weakref.finalize(
            self, _close_pools, self._pool_lock, self._idle_reads, self._write_slot,
        )
        self._holder = ("", time.monotonic())
        self.after_commit = lambda: None
        self._sql_rules = (
            ('is_jav_code', 1, lru_cache(maxsize=131072)(is_jav_code)),
            ('normalise_code_key', 1, lru_cache(maxsize=131072)(normalise_code_key)),
            ('infer_region', 2, lru_cache(maxsize=131072)(infer_region)),
            ('peach_normalize', 1, lru_cache(maxsize=131072)(normalize_entity_name)),
        )

    def _resolved_str(self) -> str:
        if self.db_path != self._resolved_source:
            self._resolved_source = self.db_path
            self._resolved_path = str(self.db_path.resolve())
        return self._resolved_path

    def _file_identity(self) -> tuple:
        resolved = self._resolved_str()
        try:
            stat = os.stat(resolved)
            dev, ino = stat.st_dev, stat.st_ino
        except OSError:
            resolved = str(self.db_path.resolve())
            self._resolved_source = self.db_path
            self._resolved_path = resolved
            try:
                stat = os.stat(resolved)
                dev, ino = stat.st_dev, stat.st_ino
            except OSError:
                dev, ino = None, None
        return (resolved, dev, ino, self._restore_generation)

    def _connect_marker(self) -> tuple:
        connect = self.connect
        marker = getattr(connect, "__func__", connect)
        # 仅保留原始值标识，避免把捕获 `self` 的测试替身闭包存入池中形成引用环。
        return (id(marker), getattr(marker, "__qualname__", ""))

    def _read_pool_key(self) -> tuple:
        return (*self._file_identity(), *self._connect_marker())

    def _configure_connection(self, connection: sqlite3.Connection, *, write: bool) -> None:
        if write:
            identity = self._file_identity()
            if identity[1] is None or identity != self._wal_identity:
                try:
                    mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()
                except sqlite3.OperationalError as error:
                    if is_ledger_corruption(error):
                        raise
                    LOGGER.debug("Skipping WAL journal_mode on %s: %s", self.db_path, error)
                else:
                    if mode and str(mode[0]).lower() == "wal":
                        self._wal_identity = self._file_identity()
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.execute(f"PRAGMA cache_size={SQLITE_CACHE_SIZE}")
            connection.execute(f"PRAGMA mmap_size={SQLITE_MMAP_SIZE}")
            connection.execute(f"PRAGMA busy_timeout={SQLITE_DEFAULT_BUSY_TIMEOUT_MS}")
        else:
            connection.execute("PRAGMA query_only=ON")
            connection.execute(f"PRAGMA cache_size={SQLITE_CACHE_SIZE}")
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.execute(f"PRAGMA mmap_size={SQLITE_MMAP_SIZE}")

    def connect(self, *, write: bool = False, timeout: float = 30) -> sqlite3.Connection:
        if write and self.corrupted:
            raise LedgerWriteCorrupt()
        target = (
            self._resolved_str()
            if write
            else readonly_uri(Path(self._resolved_str()))
        )
        connection = sqlite3.connect(
            target,
            timeout=timeout,
            check_same_thread=False,
            uri=not write,
            factory=_PooledWriteConnection if write else sqlite3.Connection,
        )
        try:
            connection.row_factory = sqlite3.Row
            self._configure_connection(connection, write=write)
            roots = self.media_roots
            connection.create_function("peach_is_local_extra", 2,
                lambda name, path: sql_is_local_extra(name, path, roots), deterministic=True)
            # 产地推断要和 Python 侧同一份实现。SQL 里重写一遍前缀名单的话，账本筛出来的
            # 那批片和页面上标着的产地会从某一次改名单开始悄悄分家。
            # 标签归一化必须两边同一份。SQLite 自带的 lower() 只认 ASCII：西里尔、
            # 罗马数字 Ⅱ 这类字符它原样放过，而写入时用的是 Python 的 casefold，
            # 于是「隐藏这个标签」写进去的值和查询时算出的值对不上，隐藏静默失效。
            for name, arity, function in self._sql_rules:
                connection.create_function(name, arity, function, deterministic=True)
        except Exception:
            connection.close()
            raise
        return connection

    def close(self) -> None:
        """关闭连接池中的全部空闲只读连接与持久写连接，并使在途连接退出后不再回池。"""
        with self._integrity_lock:
            self._restore_generation += 1
            self._wal_identity = None
            self._fts_defer_identity = None
        _close_pools(self._pool_lock, self._idle_reads, self._write_slot)
        from . import query_index
        query_index.close_query_index_for(self)

    def record_restored(self) -> None:
        """经校验的恢复完成后重新允许写入，并清空旧库文件的连接池。"""
        with self._integrity_lock:
            self._restore_generation += 1
            self._wal_identity = None
            self._fts_defer_identity = None
            self.corrupted = False
            self._resolved_source = self.db_path
            self._resolved_path = str(self.db_path.resolve())
        _close_pools(self._pool_lock, self._idle_reads, self._write_slot)
        from . import query_index
        query_index.close_query_index_for(self)

    @contextmanager
    def _track_integrity(self):
        generation = self._restore_generation
        try:
            yield
        except sqlite3.DatabaseError as error:
            if is_ledger_corruption(error):
                with self._integrity_lock:
                    # 恢复前打开的读连接可能仍读到旧文件。
                    if generation == self._restore_generation:
                        self.corrupted = True
            raise

    def _acquire_read(self, key: tuple) -> sqlite3.Connection:
        stale: list[sqlite3.Connection] = []
        chosen: sqlite3.Connection | None = None
        with self._pool_lock:
            while self._idle_reads:
                entry_key, connection = self._idle_reads.pop()
                if entry_key == key:
                    chosen = connection
                    break
                stale.append(connection)
        for connection in stale:
            _close_connection(connection)
        if chosen is not None:
            return chosen
        return self.connect()

    def _release_read(self, key: tuple, connection: sqlite3.Connection, *, broken: bool) -> None:
        if broken:
            _close_connection(connection)
            return
        try:
            if connection.in_transaction:
                connection.rollback()
        except sqlite3.Error:
            _close_connection(connection)
            return
        # 归还时只核对代次与 connect 绑定，省去二次 stat() 系统调用；
        # 若文件被外部原子替换，下一次 acquire 的单次 os.stat 会立即检出 inode 变化并淘汰旧连接。
        if self._restore_generation != key[3] or self._connect_marker() != key[4:]:
            _close_connection(connection)
            return
        discard: sqlite3.Connection | None = None
        with self._pool_lock:
            if len(self._idle_reads) >= READ_POOL_MAX:
                discard = connection
            else:
                self._idle_reads.append((key, connection))
        _close_connection(discard)

    def _acquire_write(
        self, key: tuple, timeout: float | None,
    ) -> tuple[sqlite3.Connection, int]:
        sqlite_timeout = 30.0 if timeout is None else float(timeout)
        timeout_ms = max(0, int(sqlite_timeout * 1000))
        stale: sqlite3.Connection | None = None
        chosen: tuple[sqlite3.Connection, int] | None = None
        with self._pool_lock:
            entry = self._write_slot[0]
            if entry is not None:
                self._write_slot[0] = None
                if entry[0] == key:
                    chosen = (entry[1], entry[2])
                else:
                    stale = entry[1]
        _close_connection(stale)
        if chosen is not None:
            connection, current_ms = chosen
            if current_ms != timeout_ms:
                connection.execute(f"PRAGMA busy_timeout={timeout_ms}")
                current_ms = timeout_ms
            return connection, current_ms
        options = {} if timeout is None else {"timeout": timeout}
        connection = self.connect(write=True, **options)
        connection.isolation_level = None
        if timeout_ms != SQLITE_DEFAULT_BUSY_TIMEOUT_MS:
            connection.execute(f"PRAGMA busy_timeout={timeout_ms}")
        return connection, timeout_ms

    def _release_write(
        self, key: tuple, connection: sqlite3.Connection, timeout_ms: int, *, broken: bool,
    ) -> None:
        if broken or self.corrupted or self._restore_generation != key[3] or self._connect_marker() != key[4:]:
            _close_connection(connection)
            return
        if connection.in_transaction:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                _close_connection(connection)
                return
        discard: sqlite3.Connection | None = None
        with self._pool_lock:
            if self._write_slot[0] is not None:
                discard = self._write_slot[0][1]
            self._write_slot[0] = (key, connection, timeout_ms)
        _close_connection(discard)

    def _supports_fts_defer(self, connection: sqlite3.Connection, key: tuple) -> bool:
        if self._fts_defer_identity == key[:4]:
            return self._fts_defer_supported
        found = connection.execute(
            "SELECT count(*) FROM sqlite_schema WHERE type='table' "
            "AND name IN ('ledger_trigger_state', 'fts_dirty')"
        ).fetchone()[0] == 2
        self._fts_defer_supported = found
        self._fts_defer_identity = key[:4]
        return found

    @contextmanager
    def read_connection(self):
        with self._track_integrity():
            key = self._read_pool_key()
            active = getattr(self._active_read, "entry", None)
            if active is not None and active[0] == key:
                active[2] += 1
                try:
                    yield active[1]
                except Exception:
                    active[3] = True
                    raise
                finally:
                    active[2] -= 1
                return
            connection = self._acquire_read(key)
            entry = [key, connection, 1, False]
            previous = active
            self._active_read.entry = entry
            try:
                yield connection
            except Exception:
                entry[3] = True
                raise
            finally:
                self._active_read.entry = previous
                self._release_read(key, connection, broken=entry[3])

    @contextmanager
    def write_transaction(
        self, *, notify: bool = True, timeout: float | None = None, defer_fts: bool | None = None,
    ):
        """写事务。`notify=False` 的写入不触发 `after_commit`。

        `after_commit` 在服务里是清聚合缓存。任务中心的心跳与进度每两秒写一行
        `task_run`，它和馆藏数据没有任何关系；跟着清一次缓存，等于让首页、统计和
        复核页在每个长任务运行期间全程失去缓存。

        `timeout` 给可以放弃的写入用：进程内的写锁与 SQLite 的写锁各最多等这么久。
        不传则进程内最多排队 `WRITE_LOCK_SECONDS`、SQLite 等 30 秒。进程内等不到抛
        `LedgerWriteBusy`，它也是 `sqlite3.OperationalError`，与 SQLite 自己等超时按同一种
        暂时故障处理；超时发生在拿连接之前，这次写入一行都不会落。
        """
        from .task_control import operation
        use_defer_fts = True if defer_fts is None else defer_fts
        with operation() if notify else nullcontext():
            with self._write_transaction(
                notify=notify, timeout=timeout, defer_fts=use_defer_fts,
            ) as connection:
                yield connection

    @contextmanager
    def _write_transaction(self, *, notify: bool, timeout: float | None, defer_fts: bool):
        wait = WRITE_LOCK_SECONDS if timeout is None else timeout
        if not self.write_lock.acquire(timeout=wait):
            if timeout is None:
                # 自定期限的调用方（任务进度）自己决定记不记；默认期限等满说明持有者卡住了，记下是谁。
                holder, since = self._holder
                LOGGER.warning("Ledger write lock still held by thread %s after %.0f s (held for %.0f s); "
                               "this write was not applied", holder, wait, time.monotonic() - since)
            raise LedgerWriteBusy(wait)
        self._holder = (threading.current_thread().name, time.monotonic())
        try:
            with self._track_integrity():
                key = self._read_pool_key()
                connection, timeout_ms = self._acquire_write(key, timeout)
                broken = False
                fts_deferred = False
                try:
                    # 显式 BEGIN IMMEDIATE：避免 DEFERRED 在读升写时绕过 busy_timeout 直接报 SQLITE_BUSY。
                    connection.execute("BEGIN IMMEDIATE")
                    if defer_fts and self._supports_fts_defer(connection, key):
                        connection.execute("INSERT OR IGNORE INTO ledger_trigger_state(key) VALUES('defer_fts')")
                        fts_deferred = True
                    yield connection
                    if self.corrupted:
                        raise LedgerWriteCorrupt()
                    if fts_deferred:
                        flush_fts_dirty(connection)
                        connection.execute("DELETE FROM ledger_trigger_state WHERE key='defer_fts'")
                    if connection.in_transaction:
                        connection.execute("COMMIT")
                except BaseException:
                    broken = True
                    if connection.in_transaction:
                        try:
                            connection.execute("ROLLBACK")
                        except sqlite3.Error:
                            pass
                    raise
                finally:
                    self._release_write(key, connection, timeout_ms, broken=broken)
                if notify:
                    self.after_commit()
        finally:
            self.write_lock.release()


@dataclass(frozen=True)
class MediaAsset:
    id: int
    path: str | None
    snapshot_path: str | None
    location: str | None = None
    name: str | None = None
    duration: float | None = None
    size: int | None = None


class LedgerRepository:
    def __init__(self, database: Path | LedgerDatabase):
        self.database = (
            database if isinstance(database, LedgerDatabase) else LedgerDatabase(database)
        )
        self.db_path = self.database.db_path

    def media_asset(self, asset_id: int) -> MediaAsset | None:
        with self.database.read_connection() as connection:
            row = connection.execute(
                "SELECT id,path,snapshot_path,location,name,duration,size "
                "FROM asset WHERE id=?",
                (asset_id,),
            ).fetchone()
        if row is None:
            return None
        return MediaAsset(
            row["id"],
            row["path"],
            row["snapshot_path"],
            row["location"],
            row["name"],
            row["duration"],
            row["size"],
        )
