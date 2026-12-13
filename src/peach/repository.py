from __future__ import annotations

import logging
import sqlite3
import threading
import time
import weakref
from contextlib import closing, contextmanager, nullcontext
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

#: 空闲只读连接池上限。每个长连接保留已解析的 schema、UDF 与 16 MiB 页缓存，
#: 避免每次只读查询反复 `sqlite3.connect` 重解析 170+ 触发器与 100+ 索引。
READ_POOL_MAX = 16

#: 在网络共享或 FUSE 挂载上跳过 `PRAGMA mmap_size`：远端文件系统在短断或截断时
#: 容易对内存映射读触发 `SIGBUS` 或陈旧页缓存。
_NETWORK_FSTYPES = frozenset({
    "cifs", "smb", "smb3", "smbfs", "nfs", "nfs4",
    "davfs", "9p", "glusterfs", "ceph", "afpfs", "sshfs",
})

#: 当前线程是不是后台写入者，见 `in_background`。
_WRITER = threading.local()


def _linux_mount_fstype(target: str, mounts_path: Path = Path("/proc/mounts")) -> str:
    if not mounts_path.is_file():
        return ""
    try:
        lines = mounts_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    best_len = -1
    best_fstype = ""
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        mountpoint = (
            parts[1]
            .replace("\\040", " ")
            .replace("\\011", "\t")
            .replace("\\012", "\n")
            .replace("\\134", "\\")
        )
        matched = target.startswith("/") if mountpoint == "/" else (
            target == mountpoint or target.startswith(mountpoint + "/")
        )
        if matched and len(mountpoint) > best_len:
            best_len = len(mountpoint)
            best_fstype = parts[2].lower()
    return best_fstype


def _is_network_path(path: Path) -> bool:
    """判断数据库路径是否位于 UNC 共享或网络/FUSE 文件系统上。"""
    raw = str(path)
    if raw.startswith(("\\\\", "//")):
        return True
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path.absolute()
    resolved_text = str(resolved)
    if resolved_text.startswith(("\\\\", "//")):
        return True
    fstype = _linux_mount_fstype(resolved_text)
    return bool(fstype) and (fstype in _NETWORK_FSTYPES or fstype.startswith("fuse"))


def _close_idle_pool(lock: threading.Lock, idle: list[tuple[tuple, sqlite3.Connection]]) -> None:
    with lock:
        connections = [connection for _, connection in idle]
        idle.clear()
    for connection in connections:
        try:
            connection.close()
        except sqlite3.Error:
            pass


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
        self.write_lock = threading.Lock()
        self.corrupted = False
        self._integrity_lock = threading.Lock()
        self._restore_generation = 0
        self._wal_identity: tuple | None = None
        self._pool_lock = threading.Lock()
        self._idle_reads: list[tuple[tuple, sqlite3.Connection]] = []
        self._pool_suspended = 0
        self._active_read = threading.local()
        self._finalizer = weakref.finalize(
            self, _close_idle_pool, self._pool_lock, self._idle_reads,
        )
        self._holder = ("", time.monotonic())
        self.after_commit = lambda: None
        self._sql_rules = (
            ('is_jav_code', 1, lru_cache(maxsize=32768)(is_jav_code)),
            ('normalise_code_key', 1, lru_cache(maxsize=32768)(normalise_code_key)),
            ('infer_region', 2, lru_cache(maxsize=32768)(infer_region)),
            ('peach_normalize', 1, lru_cache(maxsize=32768)(normalize_entity_name)),
        )

    def _file_identity(self) -> tuple:
        resolved = self.db_path.resolve()
        try:
            stat = resolved.stat()
            dev, ino = stat.st_dev, stat.st_ino
        except OSError:
            dev, ino = None, None
        return (str(resolved), dev, ino, self._restore_generation)

    def _read_pool_key(self) -> tuple:
        connect = self.connect
        marker = getattr(connect, "__func__", connect)
        # 仅保留原始值标识，避免把捕获 `self` 的测试替身闭包存入 `_idle_reads` 形成引用环。
        return (*self._file_identity(), id(marker), getattr(marker, "__qualname__", ""))

    def _configure_connection(self, connection: sqlite3.Connection, *, write: bool) -> None:
        if write:
            identity = self._file_identity()
            wal_active = identity[1] is not None and identity == self._wal_identity
            if not wal_active:
                try:
                    mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()
                except sqlite3.OperationalError as error:
                    if is_ledger_corruption(error):
                        raise
                    LOGGER.debug("Skipping WAL journal_mode on %s: %s", self.db_path, error)
                else:
                    if mode and str(mode[0]).lower() == "wal":
                        self._wal_identity = self._file_identity()
                        wal_active = True
            # 仅在确认启用 WAL 时调至 NORMAL；回滚日志模式下保持 SQLite 默认 FULL 以防断电损坏。
            if wal_active:
                connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.execute("PRAGMA cache_size=-16384")
        else:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA cache_size=-16384")
            connection.execute("PRAGMA temp_store=MEMORY")
            if not _is_network_path(self.db_path):
                connection.execute("PRAGMA mmap_size=67108864")

    def connect(self, *, write: bool = False, timeout: float = 30) -> sqlite3.Connection:
        if write and self.corrupted:
            raise LedgerWriteCorrupt()
        target = (
            str(self.db_path)
            if write
            else readonly_uri(self.db_path.resolve())
        )
        connection = sqlite3.connect(
            target, timeout=timeout, check_same_thread=False, uri=not write,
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
        """关闭连接池中的全部空闲只读连接，并使在途只读连接退出后不再回池。"""
        with self._integrity_lock:
            self._restore_generation += 1
            self._wal_identity = None
        _close_idle_pool(self._pool_lock, self._idle_reads)

    @contextmanager
    def suspend_read_pool(self):
        """暂停只读连接入池并立即关闭空闲句柄，供恢复替换等需要释放文件句柄的操作使用。"""
        with self._pool_lock:
            self._pool_suspended += 1
        self.close()
        try:
            yield
        finally:
            with self._pool_lock:
                self._pool_suspended = max(0, self._pool_suspended - 1)

    def record_restored(self) -> None:
        """经校验的恢复完成后重新允许写入，并清空旧库文件的只读连接池。"""
        with self._integrity_lock:
            self._restore_generation += 1
            self._wal_identity = None
            self.corrupted = False
        _close_idle_pool(self._pool_lock, self._idle_reads)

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
            try:
                connection.close()
            except sqlite3.Error:
                pass
        if chosen is not None:
            return chosen
        return self.connect()

    def _release_read(self, key: tuple, connection: sqlite3.Connection, *, broken: bool) -> None:
        if broken:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            return
        try:
            if connection.in_transaction:
                connection.rollback()
        except sqlite3.Error:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            return
        if self._read_pool_key() != key:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            return
        discard: sqlite3.Connection | None = None
        with self._pool_lock:
            if self._pool_suspended > 0 or len(self._idle_reads) >= READ_POOL_MAX:
                discard = connection
            else:
                self._idle_reads.append((key, connection))
        if discard is not None:
            try:
                discard.close()
            except sqlite3.Error:
                pass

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
    def write_transaction(self, *, notify: bool = True, timeout: float | None = None):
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
        with operation() if notify else nullcontext():
            with self._write_transaction(notify=notify, timeout=timeout) as connection:
                yield connection

    @contextmanager
    def _write_transaction(self, *, notify: bool, timeout: float | None):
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
            options = {} if timeout is None else {"timeout": timeout}
            with self._track_integrity(), closing(self.connect(write=True, **options)) as connection:
                with connection:
                    yield connection
                    if self.corrupted:
                        raise LedgerWriteCorrupt()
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
