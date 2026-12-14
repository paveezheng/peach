from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePath, PureWindowsPath
from urllib.parse import quote, urlencode

from .user_messages import UserRuntimeError

MIGRATION_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS schema_migration(
  version TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  checksum TEXT NOT NULL,
  applied_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    path: Path
    sql: str
    checksum: str


_DISCOVER_LOCK = threading.Lock()
_DIR_FILES_CACHE: dict[str, tuple[tuple[int, int], tuple[Path, ...]]] = {}
_FILE_MIGRATION_CACHE: dict[tuple[str, int, int, int], Migration] = {}
#: 只读随包迁移目录的整批缓存：目录 `(mtime_ns, ino)` 不变时跳过全部 62 个 `.sql` 的逐文件 stat。
_PACKAGED_MIGRATIONS_CACHE: dict[str, tuple[tuple[int, int], tuple[Migration, ...]]] = {}
_DEFAULT_MIGRATIONS_ABS: str | None = None


def _default_migrations_abs() -> str:
    global _DEFAULT_MIGRATIONS_ABS
    if _DEFAULT_MIGRATIONS_ABS is None:
        from .config import MIGRATIONS_DIR
        _DEFAULT_MIGRATIONS_ABS = os.path.abspath(os.fspath(MIGRATIONS_DIR))
    return _DEFAULT_MIGRATIONS_ABS


def _migration_paths(directory: Path) -> tuple[tuple[int, int], tuple[Path, ...]]:
    """按目录 `(mtime_ns, ino)` 缓存排序后的迁移脚本列表，目录结构不变时免 glob。"""
    try:
        st = directory.stat()
    except OSError as exc:
        raise FileNotFoundError(f"migration directory does not exist: {directory}") from exc
    if not os.path.isdir(directory):
        raise FileNotFoundError(f"migration directory does not exist: {directory}")
    dir_key = str(directory)
    dir_sig = (st.st_mtime_ns, st.st_ino)
    with _DISCOVER_LOCK:
        cached = _DIR_FILES_CACHE.get(dir_key)
        if cached is not None and cached[0] == dir_sig:
            return dir_sig, cached[1]
    paths = tuple(sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql")))
    with _DISCOVER_LOCK:
        if len(_DIR_FILES_CACHE) >= 32:
            _DIR_FILES_CACHE.clear()
        _DIR_FILES_CACHE[dir_key] = (dir_sig, paths)
    return dir_sig, paths


def discover(directory: Path) -> list[Migration]:
    # `Path.glob` 对不存在的目录返回空序列，于是「一个 migration 都没有」和「根本没找到
    # migration 目录」会长得一模一样：`upgrade` 报 0 个迁移、`status` 报 0 pending，
    # 而账本是个 0 字节的空文件。空账本被当成迁移到位的账本是数据完整性问题，所以这里
    # 直接拒绝。目录缺失的真实原因通常是 `pip install .`（非 editable）——wheel 只装
    # `src/` 下的包，仓库根的 `migrations/` 不在里面。
    dir_sig, paths = _migration_paths(directory)
    dir_abs = os.path.abspath(os.fspath(directory))
    is_packaged = dir_abs == _default_migrations_abs()
    if is_packaged:
        with _DISCOVER_LOCK:
            packaged = _PACKAGED_MIGRATIONS_CACHE.get(dir_abs)
            if packaged is not None and packaged[0] == dir_sig:
                return list(packaged[1])

    migrations: list[Migration] = []
    for path in paths:
        st = path.stat()
        file_key = (str(path), st.st_mtime_ns, st.st_size, st.st_ino)
        with _DISCOVER_LOCK:
            cached = _FILE_MIGRATION_CACHE.get(file_key)
        if cached is None:
            version, name = path.stem.split("_", 1)
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
            cached = Migration(version, name, path, sql, checksum)
            with _DISCOVER_LOCK:
                if len(_FILE_MIGRATION_CACHE) >= 512:
                    _FILE_MIGRATION_CACHE.clear()
                _FILE_MIGRATION_CACHE[file_key] = cached
        migrations.append(cached)
    versions = [m.version for m in migrations]
    if len(versions) != len(set(versions)):
        raise ValueError("duplicate migration versions")
    if is_packaged:
        with _DISCOVER_LOCK:
            _PACKAGED_MIGRATIONS_CACHE[dir_abs] = (dir_sig, tuple(migrations))
    return migrations


def applied(connection: sqlite3.Connection) -> dict[str, str]:
    exists = connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='schema_migration'"
    ).fetchone()
    if not exists:
        return {}
    return {row[0]: row[1] for row in connection.execute(
        "SELECT version,checksum FROM schema_migration ORDER BY version"
    )}


def sqlite_uri(db_path: str | os.PathLike[str], **query: str) -> str:
    r"""SQLite 文件 URI，`query` 是 `mode=ro` 这类 URI 参数；路径里的 `%`、`#`、`?`、空格按文件名编码。

    Windows 网络共享 `\\server\share\...`（含 `\\?\UNC\` 形式）写成 authority 为空的
    `file:////server/share/...`：`as_uri()` 给出的 `file://server/...` 会被 SQLite 以
    「invalid uri authority」拒绝。映射盘符经 `Path.resolve()` 也会变成这种路径。
    `\\?\C:\...` 去掉长路径前缀，按普通盘符处理。
    """
    path = db_path if isinstance(db_path, PurePath) else Path(db_path)
    if isinstance(path, Path):
        path = path.absolute()
    if isinstance(path, PureWindowsPath):
        text = str(path)
        if text.startswith("\\\\?\\UNC\\"):
            text = "\\\\" + text.removeprefix("\\\\?\\UNC\\")
        else:
            text = text.removeprefix("\\\\?\\")
        text = text.replace("\\", "/")
        # 盘符 `C:` 的冒号保持原样，与 `as_uri()` 一致；SQLite 去掉 `/C:` 前的斜杠后交给 Win32。
        uri = ("file://" if text.startswith("//") else "file:///") + quote(text, safe="/:")
    else:
        uri = Path(path).absolute().as_uri()
    return f"{uri}?{urlencode(query, quote_via=quote)}" if query else uri


def readonly_uri(db_path: str | os.PathLike[str], *, immutable: bool = False) -> str:
    """SQLite 只读 URI，路径规则见 `sqlite_uri`。"""
    return sqlite_uri(db_path, mode="ro", **({"immutable": "1"} if immutable else {}))


def plan(db_path: Path, directory: Path) -> tuple[list[Migration], list[Migration]]:
    all_migrations = discover(directory)
    # status 对既有数据库使用 SQLite 只读 URI，保证不会创建 journal/WAL 或触发隐式写入。
    connection = (sqlite3.connect(readonly_uri(db_path), uri=True)
                  if db_path.exists() else sqlite3.connect(':memory:'))
    try:
        done = applied(connection)
    finally:
        connection.close()
    unknown = set(done) - {migration.version for migration in all_migrations}
    if unknown:
        raise UserRuntimeError('errors.migrations.unsupportedMigrations')
    for migration in all_migrations:
        if migration.version in done and done[migration.version] != migration.checksum:
            raise UserRuntimeError("errors.migrations.checksumChanged", {"version": migration.version})
    return all_migrations, [m for m in all_migrations if m.version not in done]


def sqlite_backup(source: Path, destination: Path, *, pages: int = -1, progress=None) -> None:
    """`pages` 与 `progress` 原样交给 `Connection.backup`：分页复制时每页之间放开源库的读锁，并报进度。"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    src = sqlite3.connect(source)
    dst = sqlite3.connect(destination)
    try:
        src.backup(dst, pages=pages, progress=progress)
    finally:
        dst.close()
        src.close()


#: 迁移文件用这一行申明「我要重建一张被别的表引用的父表」。
#:
#: `PRAGMA foreign_keys` 在事务里是空操作，而 `upgrade` 把每个迁移都包进
#: `BEGIN IMMEDIATE`，所以迁移文件自己关不掉外键。这不是形式问题：外键开着时
#: `DROP TABLE <父表>` 会先做一次隐式 `DELETE FROM`，子表的 CASCADE 真的会执行。
#: SQLite 官方的改表十二步因此第一步就是关外键——`entity` 的 `kind` CHECK 要加一种
#: 实体，除了重建没有别的写法，而重建会连 `entity_alias`、`entity_link`、
#: `asset_entity` 一起删空。0024 把这件事记下来并推迟到「另一次改动」，就是这里。
#:
#: 关外键只对申明了的那个迁移生效，退出时必检 `PRAGMA foreign_key_check`：
#: 关掉的是执行期的强制，不是这次改动的正确性要求。
FOREIGN_KEYS_OFF_MARKER = "-- peach:foreign_keys=off"


def needs_foreign_keys_off(sql: str) -> bool:
    """这个迁移申明了要在外键关闭下运行吗。

    只认整行，且必须出现在文件开头的注释块里：写在中间等于没写，因为 pragma 要在
    整个文件开跑之前就决定，而它在事务里改不动。
    """
    for line in sql.splitlines():
        stripped = line.strip()
        if stripped == FOREIGN_KEYS_OFF_MARKER:
            return True
        if stripped and not stripped.startswith("--"):
            return False
    return False


#: 带进度的迁移前备份每步复制的页数：4 KiB 一页时每步 4 MiB。300 MB 的库在本机 SSD 上分步与整份一次复制
#: 同样一秒多，每秒回调几十次；慢到 50 MB/s 的盘每秒仍有十来次，页面每 2 秒取一次进度总能看到在走。
BACKUP_PAGES = 1024


def upgrade(db_path: Path, directory: Path, backup_path: Path | None = None, *, progress=None) -> list[Migration]:
    """执行待做的迁移；给了 `backup_path` 就先整份备份。

    `progress(stage, percent)`：备份时按页报 `("backup", 0–100)`，开始执行迁移脚本时报一次 `("apply", None)`。"""
    _, pending = plan(db_path, directory)
    if not pending:
        return []
    if backup_path is not None:
        if progress is None:
            sqlite_backup(db_path, backup_path)
        else:
            progress("backup", 0)
            sqlite_backup(db_path, backup_path, pages=BACKUP_PAGES, progress=lambda _status, remaining, total: progress(
                "backup", (total - remaining) * 100 // total if total else 100))
    if progress is not None:
        progress("apply", None)

    connection = sqlite3.connect(db_path)
    try:
        for migration in pending:
            stamp = datetime.now(timezone.utc).isoformat()
            reconcile = _legacy_reconcile_sql(connection) if migration.version == "0000" else ""
            keys_off = needs_foreign_keys_off(migration.sql)
            # pragma 只能在事务外改，所以逐个迁移前设一次，而不是循环外设一次。
            connection.execute("PRAGMA foreign_keys=" + ("OFF" if keys_off else "ON"))
            script = (
                "BEGIN IMMEDIATE;\n"
                + MIGRATION_TABLE_SQL
                + migration.sql
                + reconcile
                + "\nINSERT INTO schema_migration(version,name,checksum,applied_at) VALUES("
                + ",".join(_quote(x) for x in (migration.version, migration.name, migration.checksum, stamp))
                + ");\n"
            )
            try:
                connection.executescript(script)
                if keys_off:
                    broken = connection.execute("PRAGMA foreign_key_check").fetchall()
                    if broken:
                        raise RuntimeError(
                            f"migration {migration.version} left {len(broken)} foreign key"
                            f" violations with foreign keys off: {broken[:5]}")
                connection.commit()
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise
            finally:
                connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA optimize")
    finally:
        connection.close()
    return pending


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _legacy_reconcile_sql(connection: sqlite3.Connection) -> str:
    """把 Claude 阶段即席列纳入 0000 正式迁移；新库由 0000 SQL 一次创建。"""
    exists = connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='asset'"
    ).fetchone()
    if not exists:
        return ""
    have = {row[1] for row in connection.execute("PRAGMA table_info(asset)")}
    expected = {
        "studio": "TEXT",
        "feedback": "TEXT",
        "disposal": "TEXT",
        "leave_ratio": "REAL",
        "play_seconds": "REAL",
        "feedback_at": "REAL",
        "seek_count": "INTEGER",
        "max_reached": "REAL",
    }
    return "".join(
        f"\nALTER TABLE asset ADD COLUMN {name} {declaration};"
        for name, declaration in expected.items() if name not in have
    )
