"""本机文件身份缓存：改名或同卷移动后保留影片 ID，不按文件名与大小合并。

使用独立本地 WAL SQLite 表按脏行增量写入，彻底消除万级目录扫描时整份 JSON 反复读写产生的 O(D²) 写放大；
首次打开时自动兼容迁移旧版 `local-file-identities.json`。
"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .update_tasks import state_for
from .user_messages import UserValueError


def fingerprint(stat):
    if not getattr(stat, 'st_ino', 0):
        return None
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
            getattr(stat, 'st_birthtime_ns', 0)]


def missing(path):
    """只有盘上明确答「没有这个文件」才算没了；读不了、超时都按不确定，不接回。

    stat 交给可终止的读取子进程：扫描与推送发现的线程不能卡在挂死的挂载上。
    """
    from . import media_io
    try:
        media_io.file_stat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS file_identity ("
    "asset_id TEXT PRIMARY KEY, "
    "location TEXT NOT NULL, "
    "path TEXT NOT NULL, "
    "native TEXT NOT NULL, "
    "identity_json TEXT NOT NULL)"
)


class FileIdentityIndex:
    def __init__(self, db):
        state_dir = state_for(Path(db)).parent
        self.path = state_dir / 'local-file-identities.json'
        self.db_path = state_dir / 'local-file-identities.sqlite'
        self._needs_full_migration = False
        self.rows = self._read()
        self.dirty = {}
        self.identities = {}
        for key, row in self.rows.items():
            self.identities.setdefault(tuple(row['identity']), {})[key] = row

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(_SCHEMA)
        return conn

    def _read_legacy_json(self) -> dict:
        try:
            result = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
        if not isinstance(result, dict):
            raise UserValueError('errors.fileIdentity.invalidCache')
        return result

    def _read(self):
        rows: dict = {}
        if self.db_path.is_file():
            try:
                with closing(self._connect()) as conn:
                    for asset_id, location, path, native, identity_json in conn.execute(
                        "SELECT asset_id, location, path, native, identity_json FROM file_identity"
                    ):
                        identity = json.loads(identity_json)
                        rows[asset_id] = dict(
                            id=int(asset_id) if asset_id.isdigit() else asset_id,
                            location=location,
                            path=path,
                            native=native,
                            identity=identity,
                        )
                if rows:
                    return rows
            except (sqlite3.Error, ValueError):
                rows = {}
        legacy = self._read_legacy_json()
        if legacy:
            # 首次从旧版 JSON 迁入 SQLite：下次 save() 时整批落库，避免首条脏行创建 SQLite 后丢弃其余旧行。
            self._needs_full_migration = True
            return legacy
        return rows

    def relocate(self, connection, location, path, native, stat, *, previous=None, registered=None):
        """只接回唯一、旧路径已消失的系统文件身份或本机移动事件。"""
        if registered is not None:
            if path.casefold() in registered:
                return False
        elif connection.execute('SELECT 1 FROM asset WHERE location=? AND path=?', (location, path)).fetchone():
            return False
        identity = fingerprint(stat)
        matches = list(self.identities.get(tuple(identity), {}).values()) if identity is not None else []
        if previous:
            old_location, old_path, old_native = previous
            record = connection.execute('SELECT id FROM asset WHERE location=? AND path=?',
                                        (old_location, old_path)).fetchone()
            matches = [dict(id=record[0], location=old_location, path=old_path, native=str(old_native))] if record else []
        matches = [row for row in matches if missing(row['native'])]
        if len(matches) != 1:
            return False
        row = matches[0]
        changed = connection.execute(
            "UPDATE asset SET location=?,path=?,name=?,disposal=NULL WHERE id=? AND location=? AND path=? "
            "AND (disposal IS NULL OR disposal='vanished')",
            (location, path, Path(native).name, row['id'], row['location'], row['path'])).rowcount
        return bool(changed)

    def observe(self, connection, location, path, native, stat, *, asset_id=None):
        identity = fingerprint(stat)
        if identity is None:
            return
        if asset_id is None:
            row = connection.execute('SELECT id FROM asset WHERE location=? AND path=?', (location, path)).fetchone()
            asset_id = row[0] if row else None
        if asset_id is not None:
            value = dict(id=asset_id, location=location, path=path, native=str(native), identity=identity)
            key = str(asset_id)
            if value != self.rows.get(key):
                old = self.rows.get(key)
                if old:
                    self.identities[tuple(old['identity'])].pop(key, None)
                self.rows[key] = self.dirty[key] = value
                self.identities.setdefault(tuple(identity), {})[key] = value

    def save(self):
        if not self.dirty and not self._needs_full_migration:
            return
        to_write = self.rows if self._needs_full_migration else self.dirty
        payload = [
            (str(key), row['location'], row['path'], row['native'], json.dumps(row['identity']))
            for key, row in to_write.items()
        ]
        with closing(self._connect()) as conn, conn:
            conn.executemany(
                "INSERT OR REPLACE INTO file_identity(asset_id, location, path, native, identity_json) "
                "VALUES (?, ?, ?, ?, ?)",
                payload,
            )
        self.dirty.clear()
        self._needs_full_migration = False
