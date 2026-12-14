"""本地一次性只读投影与二元组倒排索引（`state/query_index.sqlite`）。

所有数据均由 `ledger.db` 派生，严禁回写 `ledger.db`，兼容只读副本（`mode=ro`、`PRAGMA query_only=ON`，
ADR-0017 / ADR-0020）与派生规则不落真相列约束（ADR-0027）。任意账本替换、修订号变化、
媒体根变动或规则指纹变化都会自动同步或重建；目录不可写时无缝退回内存库。
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
import time
import weakref
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from weakref import WeakKeyDictionary

try:
    import apsw as _apsw
except ImportError:  # pragma: no cover - 退回标准库 sqlite3
    _apsw = None

from . import catalog_rules, media_libraries, regions, settings_file
from .catalog_vocabulary import PORTRAIT, current_length_band, current_orientation
from .regions import normalize_region
from .user_messages import UserValueError

DEFAULT_PROFILE_ID = "local-default"

_work_group_inputs_hook = None
_derive_work_group_ids_hook = None
_catalog_root_predicate_hook = None


def register_catalog_hooks(
    *,
    group_inputs,
    derive_work_group_ids,
    catalog_root_predicate,
) -> None:
    """由 `web_catalog` 在加载期注册目录分组与根谓词回调，保持领域层单向依赖。"""
    global _work_group_inputs_hook, _derive_work_group_ids_hook, _catalog_root_predicate_hook
    _work_group_inputs_hook = group_inputs
    _derive_work_group_ids_hook = derive_work_group_ids
    _catalog_root_predicate_hook = catalog_root_predicate

LOGGER = logging.getLogger(__name__)

SCHEMA_VERSION = "2026-12-14-v1"

#: 影响视频基础投影与实体归属的核心表（严禁包含 `download_task`/`entity_alias`，以遵守 DeclaredTables）。
CORE_TABLES = (
    "asset_catalog",
    "asset_entity",
    "entity",
)

#: 仅影响动态播放次数、最近播放、喜欢与稍后看状态的表（毫秒级增量同步，不重建核心索引）。
ACTIVITY_TABLES = ("asset", "asset_preference", "watch_queue")

#: 影响搜索实体别名/检索词/事务所倒排的表（仅搜索与补全惰性加载）。
SEARCH_ENTITY_TABLES = ("entity", "entity_alias", "entity_search_term", "entity_membership")

#: `catalog_rules._edition_evidence` 实际检查的全部 8 个版次标签（小写归一）。
EDITION_EVIDENCE_TAGS = (
    "ai去码",
    "无码破解",
    "无码流出",
    "无码",
    "中文字幕",
    "内嵌字幕",
    "外挂字幕",
    "中字",
)

_FIRST_SEEN_UTC_SQL = (
    "CASE WHEN a.first_seen GLOB '????-??-?? ??:??:??' "
    "THEN strftime('%Y-%m-%dT%H:%M:%SZ',a.first_seen,'utc') ELSE a.first_seen END"
)
_FIRST_SEEN_JD_SQL = f"julianday({_FIRST_SEEN_UTC_SQL})"
_RELEASE_YEAR_SQL = (
    "CASE WHEN substr(trim(a.release_date),1,4) GLOB '[0-9][0-9][0-9][0-9]' "
    "AND substr(trim(a.release_date),1,4) BETWEEN '1000' AND '9999' "
    "AND (length(trim(a.release_date))=4 OR substr(trim(a.release_date),5,1)='-') "
    "THEN substr(trim(a.release_date),1,4) ELSE '' END"
)

#: 投影表排序列映射（与 `web_catalog.SORT_COLUMNS` 逐项同序且保留 `NULLS LAST`）。
PROJ_SORT_COLUMNS = {
    "name": "name COLLATE NOCASE {d} NULLS LAST, id {d}",
    "new": "first_seen_jd {d} NULLS LAST, id {d}",
    "release": "release_date {d} NULLS LAST, first_seen_jd {d} NULLS LAST, id {d}",
    "size": "size {d} NULLS LAST, id {d}",
    "dur": "duration {d} NULLS LAST, id {d}",
    "played": "last_played {d} NULLS LAST, id {d}",
    "rating": "rating {d} NULLS LAST, o_count {d} NULLS LAST, id {d}",
    "plays": "play_count {d} NULLS LAST, last_played {d} NULLS LAST, id {d}",
    "o": "o_count {d} NULLS LAST, id {d}",
}

#: 可直接由 `asset_proj` 回答的筛选参数白名单（含无影响展示/分页参数）。
_SUPPORTED_CATALOG_ARGS = frozenset({
    "sort", "dir", "seed", "limit", "offset", "count", "summary_only",
    "state", "jav", "loc", "len", "dur_min", "dur_max", "orient",
    "exclude_vertical", "region", "year", "thumb", "library", "owner",
})

_REGISTRY_LOCK = threading.Lock()
_INDEXES: WeakKeyDictionary[object, CatalogQueryIndex] = WeakKeyDictionary()


def _rule_fingerprint(media_roots: tuple[str, ...]) -> str:
    """对派生产地、JAV 番号与附属媒体规则生成稳定指纹；规则代码变更时自动触发重建。"""
    digest = hashlib.blake2b(digest_size=12)
    digest.update(SCHEMA_VERSION.encode("utf-8"))
    for root in media_roots:
        digest.update(b"\0")
        digest.update(str(root).encode("utf-8"))
    for mapping in (
        getattr(regions, "PREFIX_REGIONS", {}),
        getattr(catalog_rules, "_EXTRA_SUFFIXES", {}),
        getattr(catalog_rules, "_EXTRA_DIRECTORIES", {}),
    ):
        for key in sorted(mapping):
            digest.update(f"|{key}={mapping[key]}".encode("utf-8"))
    return digest.hexdigest()


def _normalize_win_prefix(path: str) -> str:
    return str(PureWindowsPath(path)).rstrip("\\").casefold() + "\\"


def _normalize_win_path(path: str | None) -> str:
    if not path:
        return ""
    return path.replace("/", "\\").casefold()


def _roots_snapshot(contract) -> tuple[bool, tuple[tuple[str, str], ...], tuple[tuple[str, tuple[tuple[str, str], ...]], ...]]:
    """提取当前生效媒体根目录与媒体库映射，用于构造可比较签名与位掩码。"""
    config = settings_file.active()
    applies = (
        bool(config.present)
        and contract.db_path.absolute() == (config.directory("database") / "ledger.db").absolute()
    )
    if not applies:
        return False, (), ()
    catalog_roots = tuple(sorted(
        (str(location), _normalize_win_prefix(root))
        for location, paths in config.locations.items()
        for root in paths
    ))
    libs = []
    for lib in media_libraries.libraries(config):
        lib_roots = tuple(sorted(
            (str(item["location"]), _normalize_win_prefix(item["root"]))
            for item in lib.get("roots", ())
        ))
        libs.append((str(lib["id"]), lib_roots))
    libs.sort(key=lambda item: item[0])
    return True, catalog_roots, tuple(libs)


def _sidecar_path(db_path: Path) -> Path:
    resolved = db_path.resolve()
    if resolved.parent.name == "database":
        return resolved.parent.parent / "state" / "query_index.sqlite"
    return resolved.parent / f".{resolved.stem}.query_index.sqlite"


def _bigrams(text: str) -> set[str]:
    lowered = text.casefold()
    n = len(lowered)
    if n < 2:
        return set()
    return {lowered[i:i + 2] for i in range(n - 1)}


class _SidecarDB:
    """统一封装 `apsw.Connection`（优先，零包装 C 绑定与语句缓存）与 `sqlite3.Connection` 兜底。"""

    __slots__ = ("_conn", "backend")

    def __init__(self, target: str, *, readonly: bool = False):
        if _apsw is not None:
            flags = (
                _apsw.SQLITE_OPEN_READONLY
                if readonly
                else (_apsw.SQLITE_OPEN_READWRITE | _apsw.SQLITE_OPEN_CREATE)
            )
            self._conn = _apsw.Connection(target, flags=flags, statementcachesize=128)
            self.backend = "apsw"
        else:
            if readonly:
                from .migrations import readonly_uri
                self._conn = sqlite3.connect(readonly_uri(Path(target)), check_same_thread=False, uri=True)
            else:
                self._conn = sqlite3.connect(target, check_same_thread=False, isolation_level=None)
            self.backend = "sqlite3"

    @property
    def in_transaction(self) -> bool:
        return bool(self._conn.in_transaction)

    def execute(self, sql: str, params=()):
        if self.backend == "apsw":
            return self._conn.execute(sql, params) if params else self._conn.execute(sql)
        return self._conn.execute(sql, params)

    def fetchone(self, sql: str, params=()):
        cur = self.execute(sql, params)
        if self.backend == "apsw":
            return next(iter(cur), None)
        return cur.fetchone()

    def fetchall(self, sql: str, params=()) -> list:
        cur = self.execute(sql, params)
        if self.backend == "apsw":
            return list(cur)
        return cur.fetchall()

    def executemany(self, sql: str, rows) -> None:
        if self.backend == "apsw":
            self._conn.cursor().executemany(sql, rows)
        else:
            self._conn.executemany(sql, rows)

    def executescript(self, sql: str) -> None:
        if self.backend == "apsw":
            self._conn.execute(sql)
        else:
            # 标准库 sqlite3.executescript 会隐式 COMMIT 当前事务；逐句执行以保留外层 BEGIN IMMEDIATE 原子性。
            for stmt in sql.split(";"):
                cleaned = stmt.strip()
                if cleaned:
                    self._conn.execute(cleaned)

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


def _close_sqlite(conn: _SidecarDB | None) -> None:
    if conn is None:
        return
    conn.close()


class CatalogQueryIndex:
    """单个 `LedgerDatabase` 对应的本地只读投影库与内存倒排索引。"""

    def __init__(self, database):
        self._db_ref = weakref.ref(database)
        self._sidecar_file = _sidecar_path(database.db_path)
        self._lock = threading.RLock()
        self._conn_slot: list[_SidecarDB | None] = [None]
        self._ro_ledger_slot: list[tuple[tuple, _SidecarDB] | None] = [None]
        self._finalizer = weakref.finalize(
            database, self._finalize_slots, self._conn_slot, self._ro_ledger_slot,
        )
        self._file_id: tuple | None = None
        self._core_rev: int | None = None
        self._activity_rev: int | None = None
        self._roots_sig: tuple | None = None
        self._rule_fp: str | None = None
        self._daily_day: str = ""
        self._library_bits: dict[str, int] = {}
        self._work_group_map: dict[int, int] = {}
        self._work_group_key: tuple | None = None
        self._bigrams_ready: bool = False
        self._entity_search_rev: int | None = None
        self._entity_bigrams: dict[str, set[int]] = {}
        self._entity_unigrams: dict[str, set[int]] = {}
        self._entity_assets: dict[int, set[int]] = {}
        self._entity_work_counts: dict[int, int] = {}
        self._entity_work_counts_key: tuple | None = None
        self._present_entity_assets: dict[int, set[int]] = {}
        self._present_entity_work_counts: dict[int, int] = {}
        self._asset_entities_by_kind: dict[int, dict[str, set[int]]] = {}
        self._present_asset_entities_by_kind: dict[int, dict[str, set[int]]] = {}
        self._entity_postings_ready: bool = False
        self._entity_meta: dict[int, tuple[str, str, str]] = {}  # id -> (kind, canonical, normalized)
        self._performer_norm_names: set[str] = set()
        self._agency_members: dict[int, set[int]] = {}

    @staticmethod
    def _finalize_slots(
        sidecar_slot: list[_SidecarDB | None],
        ro_slot: list[tuple[tuple, _SidecarDB] | None],
    ) -> None:
        conn = sidecar_slot[0]
        sidecar_slot[0] = None
        _close_sqlite(conn)
        ro = ro_slot[0]
        ro_slot[0] = None
        if ro is not None:
            _close_sqlite(ro[1])

    @property
    def backend(self) -> str:
        conn = self._conn_slot[0]
        if conn is not None:
            return conn.backend
        return "apsw" if _apsw is not None else "sqlite3"

    def close(self) -> None:
        with self._lock:
            conn = self._conn_slot[0]
            self._conn_slot[0] = None
            _close_sqlite(conn)
            ro = self._ro_ledger_slot[0]
            self._ro_ledger_slot[0] = None
            if ro is not None:
                _close_sqlite(ro[1])
            self._core_rev = None
            self._activity_rev = None
            self._work_group_key = None
            self._entity_work_counts_key = None
            self._entity_search_rev = None
            self._bigrams_ready = False
            self._entity_postings_ready = False

    @contextmanager
    def _ledger_bulk_reader(self, contract):
        """大批量只读扫表优先走 `apsw` `SQLITE_OPEN_READONLY` 零包装游标，失败时退回 `read_connection()`。"""
        if _apsw is not None:
            file_id = contract.database._file_identity()
            entry = self._ro_ledger_slot[0]
            if entry is not None and entry[0] == file_id:
                yield entry[1]
                return
            if entry is not None:
                self._ro_ledger_slot[0] = None
                _close_sqlite(entry[1])
            try:
                ro = _SidecarDB(file_id[0], readonly=True)
                ro.execute("PRAGMA query_only=ON")
                ro.execute("PRAGMA cache_size=-32768")
                ro.execute("PRAGMA temp_store=MEMORY")
                ro.execute("PRAGMA mmap_size=268435456")
                self._ro_ledger_slot[0] = (file_id, ro)
                yield ro
                return
            except Exception:
                pass
        with contract.read_connection() as lc:
            yield lc

    def _open_sidecar(self) -> _SidecarDB:
        conn = self._conn_slot[0]
        if conn is not None:
            return conn
        try:
            self._sidecar_file.parent.mkdir(parents=True, exist_ok=True)
            conn = _SidecarDB(str(self._sidecar_file), readonly=False)
        except Exception:
            conn = _SidecarDB(":memory:", readonly=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA cache_size=-32768")
        self._init_schema(conn)
        self._conn_slot[0] = conn
        return conn

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta(
                k TEXT PRIMARY KEY,
                v TEXT NOT NULL
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS asset_proj(
                id INTEGER PRIMARY KEY,
                is_extra INTEGER NOT NULL,
                disposal TEXT NOT NULL,
                location TEXT NOT NULL,
                eff_region TEXT NOT NULL,
                is_jav INTEGER NOT NULL,
                code TEXT NOT NULL,
                code_key TEXT NOT NULL,
                work_group_id INTEGER NOT NULL,
                release_date TEXT,
                release_year TEXT NOT NULL,
                first_seen_jd REAL,
                duration REAL,
                size INTEGER,
                play_count INTEGER,
                last_played REAL,
                rating INTEGER,
                o_count INTEGER,
                feedback TEXT NOT NULL,
                ctx_orient TEXT,
                ctx_length TEXT,
                ctx_quality TEXT,
                has_thumb INTEGER NOT NULL,
                liked INTEGER NOT NULL,
                watch_later INTEGER NOT NULL,
                has_creator INTEGER NOT NULL,
                has_studio INTEGER NOT NULL,
                is_unowned INTEGER NOT NULL,
                in_catalog INTEGER NOT NULL,
                library_mask INTEGER NOT NULL,
                name TEXT NOT NULL,
                daily_key INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS asset_bigram(
                bg TEXT NOT NULL,
                asset_id INTEGER NOT NULL,
                PRIMARY KEY (bg, asset_id)
            ) WITHOUT ROWID;
            """
        )

    def _create_indexes(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_proj_daily
              ON asset_proj(disposal, is_extra, in_catalog, daily_key ASC, id ASC);
            CREATE INDEX IF NOT EXISTS idx_proj_jav_daily
              ON asset_proj(disposal, is_extra, in_catalog, is_jav, daily_key ASC, id ASC);
            CREATE INDEX IF NOT EXISTS idx_proj_reg_daily
              ON asset_proj(disposal, is_extra, in_catalog, eff_region, daily_key ASC, id ASC);
            CREATE INDEX IF NOT EXISTS idx_proj_release
              ON asset_proj(disposal, is_extra, in_catalog, release_date DESC, first_seen_jd DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_proj_new
              ON asset_proj(disposal, is_extra, in_catalog, first_seen_jd DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_proj_dur
              ON asset_proj(disposal, is_extra, in_catalog, duration DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_proj_size
              ON asset_proj(disposal, is_extra, in_catalog, size DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_proj_name
              ON asset_proj(disposal, is_extra, in_catalog, name COLLATE NOCASE ASC, id ASC);
            CREATE INDEX IF NOT EXISTS idx_proj_facets
              ON asset_proj(
                disposal, is_extra, in_catalog, is_jav, location, eff_region,
                release_year, ctx_orient, work_group_id, size, duration,
                play_count, o_count, liked, has_creator
              );
            """
        )

    def _drop_indexes(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            DROP INDEX IF EXISTS idx_proj_daily;
            DROP INDEX IF EXISTS idx_proj_jav_daily;
            DROP INDEX IF EXISTS idx_proj_reg_daily;
            DROP INDEX IF EXISTS idx_proj_release;
            DROP INDEX IF EXISTS idx_proj_new;
            DROP INDEX IF EXISTS idx_proj_dur;
            DROP INDEX IF EXISTS idx_proj_size;
            DROP INDEX IF EXISTS idx_proj_name;
            DROP INDEX IF EXISTS idx_proj_facets;
            """
        )

    def _read_revisions(self, contract) -> tuple[int | None, int | None]:
        core = contract.ledger_revision(CORE_TABLES)
        act = contract.ledger_revision(ACTIVITY_TABLES)
        return core, act

    def _read_meta(self, conn: sqlite3.Connection) -> dict[str, str]:
        return {row[0]: row[1] for row in conn.execute("SELECT k, v FROM meta")}

    def ensure_fresh(
        self,
        contract,
        *,
        need_activity: bool = False,
        need_bigrams: bool = False,
        need_entity_postings: bool = False,
        need_entity_search: bool = False,
        need_work_groups: bool = False,
    ) -> _SidecarDB | None:
        """确保投影库与当前账本修订号一致；账本未初始化 `ledger_revision` 时返回 None 退回原 SQL。"""
        core_rev, activity_rev = self._read_revisions(contract)
        if core_rev is None:
            return None
        file_id = contract.database._file_identity()
        roots_sig = _roots_snapshot(contract)
        rule_fp = _rule_fingerprint(contract.database.media_roots)
        today = time.strftime("%Y%m%d")

        with self._lock:
            conn = self._open_sidecar()
            # 1. 热路径：内存状态已对齐
            if (
                self._file_id == file_id
                and self._core_rev == core_rev
                and self._roots_sig == roots_sig
                and self._rule_fp == rule_fp
            ):
                self._sync_optional_views(
                    contract, conn, today=today, core_rev=core_rev, activity_rev=activity_rev,
                    need_activity=need_activity, need_work_groups=need_work_groups,
                    need_entity_postings=need_entity_postings, need_entity_search=need_entity_search,
                    need_bigrams=need_bigrams,
                )
                return conn

            # 2. 冷启动复用磁盘侧库：检查 meta 是否仍匹配当前账本文件与修订号
            meta = self._read_meta(conn)
            roots_hash = hashlib.blake2b(repr(roots_sig).encode("utf-8"), digest_size=12).hexdigest()
            expected_file = repr(file_id)
            if (
                meta.get("schema") == SCHEMA_VERSION
                and meta.get("file_id") == expected_file
                and meta.get("core_rev") == str(core_rev)
                and meta.get("roots_hash") == roots_hash
                and meta.get("rule_fp") == rule_fp
            ):
                self._restore_memory_from_meta(meta, file_id, core_rev, roots_sig, rule_fp)
                self._sync_optional_views(
                    contract, conn, today=today, core_rev=core_rev, activity_rev=activity_rev,
                    need_activity=need_activity, need_work_groups=need_work_groups,
                    need_entity_postings=need_entity_postings, need_entity_search=need_entity_search,
                    need_bigrams=need_bigrams,
                )
                return conn

            # 3. 完整重建侧库（单次只读扫描 ledger.db，零写入 ledger.db）
            self._rebuild_core(
                contract, conn,
                file_id=file_id,
                core_rev=core_rev,
                roots_sig=roots_sig,
                roots_hash=roots_hash,
                rule_fp=rule_fp,
                today=today,
            )
            self._sync_optional_views(
                contract, conn, today=today, core_rev=core_rev, activity_rev=activity_rev,
                need_activity=need_activity, need_work_groups=need_work_groups,
                need_entity_postings=need_entity_postings, need_entity_search=need_entity_search,
                need_bigrams=need_bigrams,
                force_activity=True,
            )
            return conn

    def _restore_memory_from_meta(
        self, meta: dict[str, str], file_id, core_rev: int, roots_sig: tuple, rule_fp: str,
    ) -> None:
        self._file_id = file_id
        self._core_rev = core_rev
        self._roots_sig = roots_sig
        self._rule_fp = rule_fp
        self._library_bits = {lib_id: idx for idx, (lib_id, _) in enumerate(roots_sig[2])}
        self._daily_day = meta.get("daily_day", "")
        self._activity_rev = int(meta["activity_rev"]) if meta.get("activity_rev", "").isdigit() else None
        self._bigrams_ready = meta.get("bigrams_ready") == "1"
        self._work_group_key = None
        self._entity_work_counts_key = None
        self._entity_search_rev = None
        self._entity_postings_ready = False

    def _sync_optional_views(
        self,
        contract,
        conn: _SidecarDB,
        *,
        today: str,
        core_rev: int,
        activity_rev: int | None,
        need_activity: bool,
        need_work_groups: bool,
        need_entity_postings: bool,
        need_entity_search: bool,
        need_bigrams: bool,
        force_activity: bool = False,
    ) -> None:
        if self._daily_day != today:
            self._update_daily_key(conn, today)
        if need_activity and (force_activity or self._activity_rev != activity_rev):
            self._sync_activity(contract, conn, activity_rev)
        if need_work_groups:
            self._sync_work_groups(contract, conn, core_rev)
        if need_entity_postings and not self._entity_postings_ready:
            self._load_entity_postings(contract)
        if need_entity_postings and need_work_groups:
            self._ensure_entity_work_counts()
        if need_entity_search:
            self._ensure_entity_search(contract)
        if need_bigrams and not self._bigrams_ready:
            self._ensure_bigrams(contract, conn)

    def _sync_work_groups(self, contract, conn: _SidecarDB, core_rev: int) -> None:
        """按需同步 `work_group_id`（严禁读旧缓存，且仅在查询作品计数时才访问 `download_task`）。"""
        if _work_group_inputs_hook is None or _derive_work_group_ids_hook is None:
            return
        group_in = _work_group_inputs_hook(contract)
        wg_key = (core_rev, group_in)
        if self._work_group_key == wg_key:
            return
        new_map = _derive_work_group_ids_hook(contract, allow_stale=False)
        old_map = self._work_group_map
        reset_ids = [aid for aid in old_map if aid not in new_map]
        changed = [(gid, aid) for aid, gid in new_map.items() if old_map.get(aid) != gid]
        if reset_ids or changed or self._work_group_key is None:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if self._work_group_key is None:
                    conn.execute("UPDATE asset_proj SET work_group_id = id WHERE work_group_id < 0")
                    if new_map:
                        conn.executemany(
                            "UPDATE asset_proj SET work_group_id=? WHERE id=?",
                            [(gid, aid) for aid, gid in new_map.items()],
                        )
                else:
                    if reset_ids:
                        conn.executemany(
                            "UPDATE asset_proj SET work_group_id=id WHERE id=?",
                            [(aid,) for aid in reset_ids],
                        )
                    if changed:
                        conn.executemany(
                            "UPDATE asset_proj SET work_group_id=? WHERE id=?",
                            changed,
                        )
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        self._work_group_map = dict(new_map)
        self._work_group_key = wg_key
        self._entity_work_counts_key = None

    def _update_daily_key(self, conn: sqlite3.Connection, today: str) -> None:
        seed = int(today) % 9973 or 7
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("UPDATE asset_proj SET daily_key = (id * ?) % 99991", (seed,))
            conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('daily_day', ?)", (today,))
            conn.execute("COMMIT")
            self._daily_day = today
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def _sync_activity(self, contract, conn: _SidecarDB, activity_rev: int | None) -> None:
        """毫秒级同步动态列（play_count / last_played / liked / watch_later），不重建核心索引。"""
        with self._ledger_bulk_reader(contract) as lc:
            liked_ids = {
                int(row[0])
                for row in lc.execute(
                    "SELECT asset_id FROM asset_preference WHERE profile_id=? AND liked=1",
                    (DEFAULT_PROFILE_ID,),
                )
            }
            later_ids = {
                int(row[0])
                for row in lc.execute(
                    "SELECT asset_id FROM watch_queue WHERE profile_id=?",
                    (DEFAULT_PROFILE_ID,),
                )
            }
            play_rows = [
                (
                    row[1],
                    row[2],
                    1 if int(row[0]) in liked_ids else 0,
                    1 if int(row[0]) in later_ids else 0,
                    int(row[0]),
                )
                for row in lc.execute(
                    "SELECT id, play_count, CAST(last_played AS REAL) FROM asset "
                    "WHERE medium='video' AND COALESCE(disposal,'')<>'vanished'"
                )
            ]
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.executemany(
                "UPDATE asset_proj SET play_count=?, last_played=?, liked=?, watch_later=? WHERE id=?",
                play_rows,
            )
            if activity_rev is not None:
                conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('activity_rev', ?)", (str(activity_rev),))
            conn.execute("COMMIT")
            self._activity_rev = activity_rev
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def _rebuild_core(
        self,
        contract,
        conn: _SidecarDB,
        *,
        file_id: tuple,
        core_rev: int,
        roots_sig: tuple,
        roots_hash: str,
        rule_fp: str,
        today: str,
    ) -> None:
        seed = int(today) % 9973 or 7
        media_roots = contract.database.media_roots
        applies_roots, catalog_roots, lib_defs = roots_sig
        lib_bits = {lib_id: idx for idx, (lib_id, _) in enumerate(lib_defs)}

        # work_group_id 在 `_sync_work_groups` 中按需更新，liked/watch_later 在 `_sync_activity`
        # 中按需更新，确保 `_rebuild_core` 仅读取 `asset` / `asset_entity` / `entity`。
        work_group_map: dict[int, int] = {}

        with self._ledger_bulk_reader(contract) as lc:
            studio_region, creator_region, has_creator, has_performer, has_studio, has_series = (
                self._load_core_entity_flags(lc)
            )
            asset_cursor = lc.execute(
                "SELECT a.id, a.name, a.path, a.disposal, a.location, a.region, a.code, "
                "a.release_date, " + _RELEASE_YEAR_SQL + ", " + _FIRST_SEEN_JD_SQL + ", "
                "a.duration, a.size, a.play_count, CAST(a.last_played AS REAL), "
                "a.rating, a.o_count, a.feedback, a.ctx_orient, a.ctx_length, a.ctx_quality, "
                "a.snapshot_path, a.creator, a.studio "
                "FROM asset a WHERE a.medium='video' AND COALESCE(a.disposal,'')<>'vanished'"
            )
            proj_rows = [
                self._build_proj_row(
                    row,
                    media_roots=media_roots,
                    seed=seed,
                    studio_region=studio_region,
                    creator_region=creator_region,
                    has_creator=has_creator,
                    has_performer=has_performer,
                    has_studio=has_studio,
                    has_series=has_series,
                    applies_roots=applies_roots,
                    catalog_roots=catalog_roots,
                    lib_defs=lib_defs,
                    lib_bits=lib_bits,
                    work_group_map=work_group_map,
                )
                for row in asset_cursor
            ]

        conn.execute("BEGIN IMMEDIATE")
        try:
            self._drop_indexes(conn)
            conn.execute("DELETE FROM asset_proj")
            conn.execute("DELETE FROM asset_bigram")
            conn.executemany(
                "INSERT INTO asset_proj VALUES(" + ",".join("?" * 32) + ")",
                proj_rows,
            )
            self._create_indexes(conn)
            conn.executemany(
                "INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)",
                [
                    ("schema", SCHEMA_VERSION),
                    ("file_id", repr(file_id)),
                    ("core_rev", str(core_rev)),
                    ("activity_rev", ""),
                    ("roots_hash", roots_hash),
                    ("rule_fp", rule_fp),
                    ("daily_day", today),
                    ("bigrams_ready", "0"),
                ],
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

        self._file_id = file_id
        self._core_rev = core_rev
        self._activity_rev = None
        self._roots_sig = roots_sig
        self._rule_fp = rule_fp
        self._daily_day = today
        self._library_bits = lib_bits
        self._work_group_map = {}
        self._work_group_key = None
        self._entity_work_counts_key = None
        self._entity_search_rev = None
        self._bigrams_ready = False
        self._entity_postings_ready = False

    def _load_entity_postings(self, contract) -> None:
        """构建紧凑内存倒排索引（仅读 `entity` 与 `asset_entity`，不读别名/事务所表）。"""
        conn = self._conn_slot[0]
        assert conn is not None
        visible_assets: set[int] = set()
        present_assets: set[int] = set()
        for aid, disp in conn.execute("SELECT id, disposal FROM asset_proj WHERE is_extra=0"):
            aid_int = int(aid)
            present_assets.add(aid_int)
            if disp == "":
                visible_assets.add(aid_int)

        entity_meta: dict[int, tuple[str, str, str]] = {}
        performer_norm_names: set[str] = set()
        entity_assets: dict[int, set[int]] = {}
        present_entity_assets: dict[int, set[int]] = {}
        asset_entities_by_kind: dict[int, dict[str, set[int]]] = {}
        present_asset_entities_by_kind: dict[int, dict[str, set[int]]] = {}

        with self._ledger_bulk_reader(contract) as lc:
            for eid, kind, cname, nname in lc.execute(
                "SELECT id, kind, canonical_name, normalized_name FROM entity"
            ):
                eid_int = int(eid)
                kind_s = str(kind)
                cname_s = str(cname or "")
                nname_s = str(nname or "")
                entity_meta[eid_int] = (kind_s, cname_s, nname_s)
                if kind_s == "performer" and nname_s:
                    performer_norm_names.add(nname_s)
            for aid, eid in lc.execute("SELECT asset_id, entity_id FROM asset_entity"):
                aid_int = int(aid)
                if aid_int not in present_assets:
                    continue
                eid_int = int(eid)
                present_entity_assets.setdefault(eid_int, set()).add(aid_int)
                meta = entity_meta.get(eid_int)
                kind_s = meta[0] if meta is not None else ""
                if kind_s in ("creator", "performer", "series", "studio", "tag"):
                    present_asset_entities_by_kind.setdefault(aid_int, {}).setdefault(kind_s, set()).add(eid_int)
                if aid_int in visible_assets:
                    entity_assets.setdefault(eid_int, set()).add(aid_int)
                    if kind_s in ("creator", "performer", "series", "studio", "tag"):
                        asset_entities_by_kind.setdefault(aid_int, {}).setdefault(kind_s, set()).add(eid_int)

        self._entity_meta = entity_meta
        self._performer_norm_names = performer_norm_names
        self._entity_assets = entity_assets
        self._present_entity_assets = present_entity_assets
        self._asset_entities_by_kind = asset_entities_by_kind
        self._present_asset_entities_by_kind = present_asset_entities_by_kind
        self._entity_work_counts_key = None
        self._entity_postings_ready = True

    def _ensure_entity_work_counts(self) -> None:
        if self._entity_work_counts_key == self._work_group_key:
            return
        wg = self._work_group_map
        self._entity_work_counts = {
            eid: len({wg.get(aid, aid) for aid in aids})
            for eid, aids in self._entity_assets.items()
        }
        self._present_entity_work_counts = {
            eid: len({wg.get(aid, aid) for aid in aids})
            for eid, aids in self._present_entity_assets.items()
        }
        self._entity_work_counts_key = self._work_group_key

    def _ensure_entity_search(self, contract) -> None:
        """按需构建实体规范名、别名、检索词与事务所成员的二元组倒排索引。"""
        rev = contract.ledger_revision(SEARCH_ENTITY_TABLES)
        if rev is not None and self._entity_search_rev == rev:
            return
        entity_bigrams: dict[str, set[int]] = {}
        entity_unigrams: dict[str, set[int]] = {}
        agency_members: dict[int, set[int]] = {}

        def _index_text(eid: int, text: str | None) -> None:
            if not text:
                return
            lowered = text.casefold()
            for ch in set(lowered):
                entity_unigrams.setdefault(ch, set()).add(eid)
            for bg in _bigrams(lowered):
                entity_bigrams.setdefault(bg, set()).add(eid)

        with self._ledger_bulk_reader(contract) as lc:
            for eid, cname in lc.execute("SELECT id, canonical_name FROM entity"):
                _index_text(int(eid), cname)
            for eid, alias in lc.execute("SELECT entity_id, alias FROM entity_alias"):
                _index_text(int(eid), alias)
            for eid, term in lc.execute("SELECT entity_id, term FROM entity_search_term"):
                _index_text(int(eid), term)
            for agency_id, member_id in lc.execute("SELECT agency_id, member_id FROM entity_membership"):
                agency_members.setdefault(int(agency_id), set()).add(int(member_id))

        self._entity_bigrams = entity_bigrams
        self._entity_unigrams = entity_unigrams
        self._agency_members = agency_members
        self._entity_search_rev = rev

    def _ensure_bigrams(self, contract, conn: sqlite3.Connection) -> None:
        """首次 2 字短查询时惰性构建视频标题/文件名/番号二元组表并持久化至侧库。"""
        if self._bigrams_ready:
            return
        with self._ledger_bulk_reader(contract) as lc:
            rows = lc.execute(
                "SELECT id, name, catalog_title, original_title, code FROM asset "
                "WHERE medium='video' AND disposal IS NULL"
            )
            pairs: list[tuple[str, int]] = []
            for aid, name, ctitle, otitle, code in rows:
                aid_int = int(aid)
                bgs: set[str] = set()
                for field in (name, ctitle, otitle, code):
                    if field:
                        bgs.update(_bigrams(str(field)))
                for bg in bgs:
                    pairs.append((bg, aid_int))
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM asset_bigram")
            conn.executemany("INSERT OR IGNORE INTO asset_bigram(bg, asset_id) VALUES(?, ?)", pairs)
            conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('bigrams_ready', '1')")
            conn.execute("COMMIT")
            self._bigrams_ready = True
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    # ────────────────────────── 目录分页、总数与分面 ──────────────────────────

    def can_serve_catalog(self, args: dict, contract=None) -> bool:
        """判断本次 `/api/items` 请求是否可由本地 `asset_proj` 直接索引回答。"""
        if args.get("state") == "trash":
            return False
        for key, value in args.items():
            if value and key not in _SUPPORTED_CATALOG_ARGS:
                return False
        if contract is not None and not args.get("library") and _catalog_root_predicate_hook is not None:
            roots_applies = _roots_snapshot(contract)[0]
            if not roots_applies and _catalog_root_predicate_hook(contract) != ("1", []):
                return False
        return True

    @staticmethod
    def _load_core_entity_flags(lc):
        """一次扫表读取实体产地与 creator/performer/studio/series 归属标志。"""
        studio_region: dict[int, str] = {}
        creator_region: dict[int, str] = {}
        for aid, kind, reg in lc.execute(
            "SELECT ae.asset_id, e.kind, NULLIF(trim(COALESCE(e.region,'')),'') "
            "FROM asset_entity ae JOIN entity e ON e.id=ae.entity_id "
            "WHERE e.kind IN ('studio','creator') "
            "AND NULLIF(trim(COALESCE(e.region,'')),'') IS NOT NULL"
        ):
            aid_int = int(aid)
            if kind == "studio":
                studio_region.setdefault(aid_int, str(reg))
            else:
                creator_region.setdefault(aid_int, str(reg))
        by_kind: dict[str, set[int]] = {
            "creator": set(), "performer": set(), "studio": set(), "series": set(),
        }
        for aid, kind in lc.execute(
            "SELECT ae.asset_id, e.kind FROM asset_entity ae "
            "JOIN entity e ON e.id=ae.entity_id "
            "WHERE e.kind IN ('creator','performer','studio','series')"
        ):
            by_kind[kind].add(int(aid))
        return (
            studio_region,
            creator_region,
            by_kind["creator"],
            by_kind["performer"],
            by_kind["studio"],
            by_kind["series"],
        )

    @staticmethod
    def _root_membership(
        location: str,
        path: str,
        applies_roots: bool,
        catalog_roots: tuple,
        lib_defs: tuple,
        lib_bits: dict[str, int],
    ) -> tuple[int, int]:
        if not applies_roots:
            return 1, 0
        norm_path = _normalize_win_path(path)
        in_catalog = 1 if location == "online" else int(any(
            loc == location and norm_path.startswith(prefix) for loc, prefix in catalog_roots
        ))
        mask = 0
        for lib_id, lib_roots in lib_defs:
            if any(loc == location and norm_path.startswith(prefix) for loc, prefix in lib_roots):
                mask |= (1 << lib_bits[lib_id])
        return in_catalog, mask

    @staticmethod
    def _is_jav_row(
        code: str,
        code_key: str,
        eff_region: str,
        raw_studio: str,
        release_date,
        has_p: bool,
        has_s: bool,
        has_ser: bool,
    ) -> int:
        if not code or eff_region not in ("", "jp") or not catalog_rules.is_jav_code(code_key):
            return 0
        return int(
            code.strip().upper().startswith("FC2")
            or bool(raw_studio)
            or bool((release_date or "").strip())
            or has_p or has_s or has_ser
        )

    @classmethod
    def _build_proj_row(
        cls,
        row,
        *,
        media_roots,
        seed: int,
        studio_region: dict[int, str],
        creator_region: dict[int, str],
        has_creator: set[int],
        has_performer: set[int],
        has_studio: set[int],
        has_series: set[int],
        applies_roots: bool,
        catalog_roots: tuple,
        lib_defs: tuple,
        lib_bits: dict[str, int],
        work_group_map: dict[int, int],
    ) -> tuple:
        aid = int(row[0])
        name = row[1] or ""
        path = row[2] or ""
        location = row[4] or ""
        code = row[6] or ""
        release_date = row[7]
        raw_creator = (row[21] or "").strip()
        raw_studio = (row[22] or "").strip()
        eff_region = (
            (row[5] or "").strip()
            or studio_region.get(aid)
            or creator_region.get(aid)
            or regions.infer_region(code, name)
            or ""
        )
        code_key = catalog_rules.normalise_code_key(code) if code else ""
        has_c = aid in has_creator
        has_p = aid in has_performer
        has_s = aid in has_studio
        is_jav = cls._is_jav_row(
            code, code_key, eff_region, raw_studio, release_date, has_p, has_s, aid in has_series,
        )
        in_catalog, library_mask = cls._root_membership(
            location, path, applies_roots, catalog_roots, lib_defs, lib_bits,
        )
        return (
            aid,
            1 if catalog_rules.sql_is_local_extra(name, path, media_roots) else 0,
            row[3] or "",
            location,
            eff_region,
            is_jav,
            code,
            code_key,
            work_group_map.get(aid, aid),
            release_date,
            row[8] or "",
            row[9],
            row[10],
            row[11],
            row[12],
            row[13],
            row[14],
            row[15],
            row[16] or "",
            row[17],
            row[18],
            row[19],
            1 if row[20] is not None else 0,
            0,
            0,
            1 if has_c else 0,
            1 if has_s else 0,
            1 if (not has_p and not has_c and not raw_creator) else 0,
            in_catalog,
            library_mask,
            name,
            (aid * seed) % 99991,
        )

    def _state_predicate_proj(self, state: str) -> str:
        if state == "fresh":
            return "((play_count IS NULL OR play_count=0) AND feedback='')"
        if state == "played":
            return "(play_count > 0)"
        if state == "liked":
            return "(liked=1)"
        if state in ("dislike", "seen"):
            return f"(feedback='{state}')"
        if state == "flagged":
            return "(COALESCE(o_count,0)>0 OR liked=1)"
        if state == "later":
            return "(watch_later=1)"
        return ""

    def _build_proj_where(
        self,
        args: dict,
        *,
        playback_queue: bool = False,
        assignment: bool = False,
        include_trash_present: bool = False,
    ) -> tuple[str, list, bool]:
        """构造与 `web_catalog.catalog_filter` 语义 100% 等价的 `asset_proj` WHERE 条件。"""
        clauses: list[str] = []
        params: list = []
        need_activity = False

        if include_trash_present:
            clauses.append("is_extra=0")
        else:
            clauses.append("disposal='' AND is_extra=0")

        if playback_queue or assignment:
            clauses.append("location<>'online'")

        if loc_raw := args.get("loc"):
            locs = [item for item in str(loc_raw).split(",") if item]
            if locs:
                clauses.append(f"location IN ({','.join('?' * len(locs))})")
                params.extend(locs)

        if library := args.get("library"):
            applies = bool(self._roots_sig and self._roots_sig[0])
            if not applies:
                # 与 media_libraries.predicate 对齐：未配置媒体库时查不到该 library id -> 0
                bit = self._library_bits.get(str(library))
            else:
                bit = self._library_bits.get(str(library))
            if bit is None:
                clauses.append("0")
            else:
                clauses.append("(library_mask & ?) != 0")
                params.append(1 << bit)
        elif args.get("state") != "trash":
            clauses.append("in_catalog=1")

        if args.get("owner") == "none":
            clauses.append("is_unowned=1")

        self._append_media_dim_filters(args, clauses, params)

        raw_states = []
        if raw_any := args.get("state_any"):
            raw_states = list(dict.fromkeys(p.strip() for p in re.split(r"[,，]", str(raw_any)) if p.strip()))
        elif args.get("state"):
            raw_states = [str(args["state"])]
        state_preds = [pred for val in raw_states if (pred := self._state_predicate_proj(val))]
        if state_preds:
            if any(v in {"fresh", "played", "liked", "flagged", "later"} for v in raw_states):
                need_activity = True
            clauses.append(state_preds[0] if len(state_preds) == 1 else "(" + " OR ".join(state_preds) + ")")

        if args.get("thumb") == "1":
            clauses.append("(has_thumb=1 OR location='online')")

        return " AND ".join(clauses), params, need_activity

    @staticmethod
    def _append_media_dim_filters(args: dict, clauses: list[str], params: list) -> None:
        if args.get("len"):
            clauses.append("ctx_length=?")
            params.append(current_length_band(args["len"]))
        if args.get("dur_min"):
            clauses.append("duration >= ?")
            params.append(max(0.0, float(args["dur_min"])))
        if args.get("dur_max"):
            clauses.append("duration <= ?")
            params.append(max(0.0, float(args["dur_max"])))
        if args.get("orient"):
            clauses.append("ctx_orient=?")
            params.append(current_orientation(args["orient"]))
        elif args.get("exclude_vertical") == "1":
            clauses.append("(ctx_orient IS NULL OR ctx_orient <> ?)")
            params.append(PORTRAIT)
        if region_val := args.get("region"):
            picked = sorted({
                "" if item.strip().lower() == "none" else normalize_region(item)
                for item in str(region_val).split(",") if item.strip()
            })
            if picked:
                clauses.append(f"eff_region IN ({','.join('?' * len(picked))})")
                params.extend(picked)
        if year_val := args.get("year"):
            years = sorted(set(str(year_val).split(",")))
            if any(y != "none" and not re.fullmatch(r"[1-9][0-9]{3}", y) for y in years):
                raise UserValueError("api.catalog.invalidReleaseYear")
            clauses.append(f"release_year IN ({','.join('?' * len(years))})")
            params.extend("" if y == "none" else y for y in years)
        if args.get("jav") == "1":
            clauses.append("is_jav=1")

    def _order_sql(self, args: dict) -> tuple[str, bool]:
        sort_key = str(args.get("sort") or "")
        direction = "ASC" if str(args.get("dir") or "").lower() == "asc" else "DESC"
        need_activity = sort_key in {"played", "plays"}
        col = PROJ_SORT_COLUMNS.get(sort_key)
        if col:
            return col.format(d=direction), need_activity
        if sort_key == "rand":
            return "RANDOM()", False
        if sort_key == "seed":
            sd = int(args.get("seed") or 1) % 99991 or 7
            return f"((id * {sd}) % 99991), id", False
        if sort_key == "daily" or not sort_key:
            return "daily_key ASC, id ASC", False
        return "id DESC", False

    def query_catalog_page(
        self,
        contract,
        args: dict,
        *,
        lim: int,
        off: int,
        include_total: bool,
        playback_queue: bool = False,
        assignment: bool = False,
    ) -> tuple[list[int], bool | None, tuple[int, int, int] | None] | None:
        """从侧库投影单步取出分页 id（与可选精确总数/字节/作品数），完全规避全表扫描与 Python UDF。"""
        if not self.can_serve_catalog(args, contract):
            return None
        order_sql, order_needs_act = self._order_sql(args)
        # 先确保投影初始化以便读取 _library_bits
        conn = self.ensure_fresh(
            contract, need_activity=order_needs_act, need_work_groups=include_total,
        )
        if conn is None:
            return None
        where_sql, params, where_needs_act = self._build_proj_where(
            args, playback_queue=playback_queue, assignment=assignment,
        )
        if where_needs_act and not order_needs_act:
            conn = self.ensure_fresh(
                contract, need_activity=True, need_work_groups=include_total,
            )
            if conn is None:
                return None

        fetch_limit = lim if include_total else lim + 1
        with self._lock:
            id_rows = conn.fetchall(
                f"SELECT id FROM asset_proj WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                [*params, fetch_limit, off],
            )
            totals = None
            if include_total:
                row = conn.fetchone(
                    f"SELECT COUNT(*), COALESCE(SUM(size),0), COUNT(DISTINCT work_group_id) "
                    f"FROM asset_proj WHERE {where_sql}",
                    params,
                )
                totals = (int(row[0]), int(row[1]), int(row[2]))
        has_more = len(id_rows) > lim if not include_total else None
        page_ids = [int(r[0]) for r in id_rows[:lim]]
        return page_ids, has_more, totals

    def query_catalog_totals(
        self,
        contract,
        args: dict,
        *,
        playback_queue: bool = False,
        assignment: bool = False,
    ) -> tuple[int, int, int] | None:
        if not self.can_serve_catalog(args, contract):
            return None
        conn = self.ensure_fresh(contract, need_activity=False, need_work_groups=True)
        if conn is None:
            return None
        where_sql, params, where_needs_act = self._build_proj_where(
            args, playback_queue=playback_queue, assignment=assignment,
        )
        if where_needs_act:
            conn = self.ensure_fresh(contract, need_activity=True, need_work_groups=True)
            if conn is None:
                return None
        with self._lock:
            row = conn.fetchone(
                f"SELECT COUNT(*), COALESCE(SUM(size),0), COUNT(DISTINCT work_group_id) "
                f"FROM asset_proj WHERE {where_sql}",
                params,
            )
        return (int(row[0]), int(row[1]), int(row[2]))

    def query_facets_fast(
        self,
        contract,
        *,
        jav: bool,
        state: str,
        filters: dict | None,
    ) -> dict | None:
        """在侧库上将 `q_facets` 的 6 次 `asset` 全表扫描合并为 1–2 次覆盖索引聚合。

        严格遵循 `web_catalog.q_facets` 边界：
        - `locations` 遵循根范围（含回收站当 `filters is None`）；
        - `years` 遵循除 `year` 以外的 `filters`；
        - `orientations`/`regions`/`matched_ids`/`stats` 遵循完整 `filters`（其中 `stats` 强制 `disposal=''`）。
        """
        if state == "trash":
            return None
        if not self.can_serve_catalog(filters or {}, contract):
            return None
        conn = self.ensure_fresh(contract, need_activity=True)
        if conn is None:
            return None

        root_args: dict = {}
        if jav:
            root_args["jav"] = "1"
        if state:
            root_args["state"] = state
        if filters and filters.get("library"):
            root_args["library"] = filters["library"]

        root_where, root_params, _ = self._build_proj_where(root_args, include_trash_present=True)

        if filters is not None:
            full_args = {**filters, "state": state}
            if jav:
                full_args["jav"] = "1"
            full_where, full_params, _ = self._build_proj_where(full_args, include_trash_present=False)
            year_args = {**full_args, "year": ""}
            year_where, year_params, _ = self._build_proj_where(year_args, include_trash_present=False)
            same_as_root = False
        else:
            full_where, full_params = root_where, root_params
            year_where, year_params = root_where, root_params
            same_as_root = True

        all_present = (
            same_as_root and not state and not jav
            and not (filters and filters.get("library"))
            and not (self._roots_sig and self._roots_sig[0])
        )
        with self._lock:
            if same_as_root:
                loc_counts, year_counts, orient_counts, region_counts, stats = (
                    self._aggregate_facets_single_pass(conn, root_where, root_params)
                )
            else:
                loc_counts, year_counts, orient_counts, region_counts, stats = (
                    self._aggregate_facets_filtered(
                        conn, root_where, root_params, year_where, year_params, full_where, full_params,
                    )
                )
            matched_ids = (
                None if all_present else {
                    int(row[0])
                    for row in conn.execute(f"SELECT id FROM asset_proj WHERE {full_where}", full_params)
                }
            )
            online_ids = [
                int(row[0])
                for row in conn.execute(
                    f"SELECT id FROM asset_proj WHERE location='online' AND ({full_where})",
                    full_params,
                )
            ]

        return {
            "locations": [
                {"k": k, "n": v[0], "played": v[1]}
                for k, v in sorted(loc_counts.items(), key=lambda item: (-item[1][0], item[0]))
            ],
            "years_raw": sorted(year_counts.items(), key=lambda item: item[0], reverse=True),
            "orientations": [
                {"k": k, "n": v}
                for k, v in sorted(orient_counts.items(), key=lambda item: (-item[1], item[0]))
            ],
            "regions_raw": [
                {"k": k, "n": v}
                for k, v in sorted(region_counts.items(), key=lambda item: (-item[1], item[0]))
            ],
            "stats": stats,
            "matched_ids": matched_ids,
            "online_ids": online_ids,
        }

    @staticmethod
    def _aggregate_facets_single_pass(conn: _SidecarDB, root_where: str, root_params: list):
        """单次覆盖索引扫描同时聚合全部 5 组默认标量分面与活跃视频统计。"""
        loc_counts: dict[str, list[int]] = {}
        year_counts: dict[str, int] = {}
        orient_counts: dict[str, int] = {}
        region_counts: dict[str, int] = {}
        st_total = st_bytes = st_dur = st_played = st_flagged = st_attr = 0
        for (
            loc, reg, yr, ori, disp, cnt, bsum, dcnt, pcnt, fcnt, acnt,
        ) in conn.execute(
            "SELECT location, eff_region, release_year, COALESCE(ctx_orient,''), disposal, "
            "COUNT(*), COALESCE(SUM(size),0), "
            "SUM(CASE WHEN duration IS NOT NULL THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN play_count > 0 THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN COALESCE(o_count,0)>0 OR liked=1 THEN 1 ELSE 0 END), "
            "SUM(has_creator) "
            f"FROM asset_proj WHERE {root_where} "
            "GROUP BY location, eff_region, release_year, COALESCE(ctx_orient,''), disposal",
            root_params,
        ):
            c_int = int(cnt)
            p_int = int(pcnt or 0)
            lc = loc_counts.get(loc)
            if lc is None:
                loc_counts[loc] = [c_int, p_int]
            else:
                lc[0] += c_int
                lc[1] += p_int
            year_counts[yr] = year_counts.get(yr, 0) + c_int
            if ori:
                orient_counts[ori] = orient_counts.get(ori, 0) + c_int
            region_counts[reg] = region_counts.get(reg, 0) + c_int
            if disp == "":
                st_total += c_int
                st_bytes += int(bsum or 0)
                st_dur += int(dcnt or 0)
                st_played += p_int
                st_flagged += int(fcnt or 0)
                st_attr += int(acnt or 0)
        stats = (
            {"total": 0, "bytes": 0, "duration": None, "played": None, "flagged": None, "attributed": None}
            if st_total == 0 else
            {"total": st_total, "bytes": st_bytes, "duration": st_dur,
             "played": st_played, "flagged": st_flagged, "attributed": st_attr}
        )
        return loc_counts, year_counts, orient_counts, region_counts, stats

    @staticmethod
    def _aggregate_facets_filtered(
        conn: _SidecarDB,
        root_where: str,
        root_params: list,
        year_where: str,
        year_params: list,
        full_where: str,
        full_params: list,
    ):
        loc_counts = {
            row[0]: [int(row[1]), int(row[2] or 0)]
            for row in conn.execute(
                "SELECT location, COUNT(*), SUM(CASE WHEN play_count > 0 THEN 1 ELSE 0 END) "
                f"FROM asset_proj WHERE {root_where} GROUP BY location",
                root_params,
            )
        }
        year_counts = {
            row[0]: int(row[1])
            for row in conn.execute(
                f"SELECT release_year, COUNT(*) FROM asset_proj WHERE {year_where} GROUP BY release_year",
                year_params,
            )
        }
        orient_counts: dict[str, int] = {}
        region_counts: dict[str, int] = {}
        st_total = st_bytes = st_dur = st_played = st_flagged = st_attr = 0
        for reg, ori, cnt, bsum, dcnt, pcnt, fcnt, acnt in conn.execute(
            "SELECT eff_region, COALESCE(ctx_orient,''), COUNT(*), COALESCE(SUM(size),0), "
            "SUM(CASE WHEN duration IS NOT NULL THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN play_count > 0 THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN COALESCE(o_count,0)>0 OR liked=1 THEN 1 ELSE 0 END), "
            "SUM(has_creator) "
            f"FROM asset_proj WHERE {full_where} "
            "GROUP BY eff_region, COALESCE(ctx_orient,'')",
            full_params,
        ):
            c_int = int(cnt)
            if ori:
                orient_counts[ori] = orient_counts.get(ori, 0) + c_int
            region_counts[reg] = region_counts.get(reg, 0) + c_int
            st_total += c_int
            st_bytes += int(bsum or 0)
            st_dur += int(dcnt or 0)
            st_played += int(pcnt or 0)
            st_flagged += int(fcnt or 0)
            st_attr += int(acnt or 0)
        stats = (
            {"total": 0, "bytes": 0, "duration": None, "played": None, "flagged": None, "attributed": None}
            if st_total == 0 else
            {"total": st_total, "bytes": st_bytes, "duration": st_dur,
             "played": st_played, "flagged": st_flagged, "attributed": st_attr}
        )
        return loc_counts, year_counts, orient_counts, region_counts, stats

    # ────────────────────────── 搜索二元组、实体倒排与统计 ──────────────────────────

    def work_group_ids(self, contract) -> dict[int, int] | None:
        conn = self.ensure_fresh(contract, need_work_groups=True)
        if conn is None:
            return None
        return self._work_group_map

    def search_short_candidates(self, contract, query: str) -> tuple[set[int], set[int]] | None:
        """为 2 字短查询（含 2 字 CJK）返回精确超集候选 `(asset_ids, entity_ids)`。"""
        q = (query or "").strip().casefold()
        if len(q) < 2:
            return None
        conn = self.ensure_fresh(
            contract, need_bigrams=True, need_entity_postings=True, need_entity_search=True,
        )
        if conn is None:
            return None
        bgs = list(_bigrams(q))
        if not bgs:
            return None
        with self._lock:
            # 1. 实体候选：所有二元组交集
            ent_sets = [self._entity_bigrams.get(bg, set()) for bg in bgs]
            ent_cand = set.intersection(*ent_sets) if ent_sets else set()
            # 2. 资产直匹配候选：查询 asset_bigram 倒排交集
            asset_cand: set[int] | None = None
            for bg in bgs:
                hits = {int(r[0]) for r in conn.execute("SELECT asset_id FROM asset_bigram WHERE bg=?", (bg,))}
                asset_cand = hits if asset_cand is None else (asset_cand & hits)
                if not asset_cand:
                    break
            matched_assets = set(asset_cand or ())
            # 3. 扩展匹配到的实体及事务所成员关联的可见视频 id
            for eid in ent_cand:
                if aids := self._entity_assets.get(eid):
                    matched_assets.update(aids)
                if members := self._agency_members.get(eid):
                    for mid in members:
                        if maids := self._entity_assets.get(mid):
                            matched_assets.update(maids)
        return matched_assets, ent_cand

    def suggest_entity_candidates(self, contract, query: str) -> set[int] | None:
        """为搜索补全（任意长度）用内存二元组/单字倒排快速收窄候选实体 id 集。"""
        q = (query or "").strip().casefold()
        if not q:
            return set()
        conn = self.ensure_fresh(contract, need_entity_search=True)
        if conn is None:
            return None
        with self._lock:
            if len(q) >= 2:
                bgs = list(_bigrams(q))
                sets = [self._entity_bigrams.get(bg, set()) for bg in bgs]
                return set.intersection(*sets) if sets else set()
            return set(self._entity_unigrams.get(q, set()))

    def entity_work_counts(self, contract) -> dict[int, int] | None:
        conn = self.ensure_fresh(contract, need_entity_postings=True, need_work_groups=True)
        if conn is None:
            return None
        return self._entity_work_counts

    def present_entity_work_counts(self, contract) -> dict[int, int] | None:
        conn = self.ensure_fresh(contract, need_entity_postings=True, need_work_groups=True)
        if conn is None:
            return None
        return self._present_entity_work_counts

    def entity_postings(self, contract) -> tuple[dict[int, set[int]], dict[int, dict[str, set[int]]]] | None:
        conn = self.ensure_fresh(contract, need_entity_postings=True)
        if conn is None:
            return None
        return self._entity_assets, self._asset_entities_by_kind

    def entity_facets_from_matched(
        self,
        contract,
        matched_ids: set[int] | None,
        *,
        hidden_names: frozenset[str] = frozenset(),
        hidden_asset_tags: set[tuple[int, str]] | None = None,
    ) -> dict[str, list[dict]] | None:
        """利用内存实体倒排集合毫秒级计算 `creators`/`tags`/`performers` 分面计数。

        当 `matched_ids is None` 时表示匹配全部在架视频（含回收站），直接 O(E) 读取倒排长度，
        无需遍历数十万条资产-实体边做集合求交。
        """
        conn = self.ensure_fresh(contract, need_entity_postings=True)
        if conn is None:
            return None
        by_kind: dict[str, list[dict]] = {"creator": [], "tag": [], "performer": []}
        if matched_ids is not None and not matched_ids:
            return by_kind
        with self._lock:
            perf_names = self._performer_norm_names
            for eid, aids in self._present_entity_assets.items():
                meta = self._entity_meta.get(eid)
                if meta is None:
                    continue
                kind, cname, nname = meta
                if kind not in by_kind:
                    continue
                if kind == "tag" and (nname in perf_names or nname in hidden_names):
                    continue
                if matched_ids is None:
                    common = aids
                else:
                    common = aids & matched_ids if len(aids) <= len(matched_ids) else matched_ids & aids
                if not common:
                    continue
                if kind == "tag" and hidden_asset_tags:
                    cnt = sum(1 for aid in common if (aid, nname) not in hidden_asset_tags)
                    if cnt <= 0:
                        continue
                else:
                    cnt = len(common)
                by_kind[kind].append({"k": cname, "n": cnt})
        for bucket in by_kind.values():
            bucket.sort(key=lambda item: (-item["n"], item["k"]))
        return by_kind

    def shape_parts_fast(self, contract) -> tuple[set[int], set[int]] | None:
        """单遍扫描计算全库实体 `costars` 与 `jav` 形状集合（严格对齐 `COUNTED_VIDEO`，含回收站）。"""
        conn = self.ensure_fresh(contract, need_entity_postings=True)
        if conn is None:
            return None
        with self._lock:
            jav_assets = {
                int(r[0])
                for r in conn.execute("SELECT id FROM asset_proj WHERE is_extra=0 AND is_jav=1")
            }
            costars_eids: set[int] = set()
            jav_eids: set[int] = set()
            for aid, kinds in self._present_asset_entities_by_kind.items():
                performers = kinds.get("performer")
                if performers:
                    # 任一非 agency 实体只要与某个不同于自己的 performer 同片，即拥有 costars
                    n_perf = len(performers)
                    only_perf = next(iter(performers)) if n_perf == 1 else None
                    for kind, eids in kinds.items():
                        if kind == "agency":
                            continue
                        if n_perf >= 2:
                            costars_eids.update(eids)
                        else:
                            for eid in eids:
                                if eid != only_perf:
                                    costars_eids.add(eid)
                if aid in jav_assets:
                    if performers:
                        jav_eids.update(performers)
                    if studios := kinds.get("studio"):
                        jav_eids.update(studios)
        return costars_eids, jav_eids

    def jav_asset_ids(self, contract) -> set[int] | None:
        conn = self.ensure_fresh(contract)
        if conn is None:
            return None
        with self._lock:
            return {
                int(r[0])
                for r in conn.execute("SELECT id FROM asset_proj WHERE disposal='' AND is_extra=0 AND is_jav=1")
            }

    def tops_counts_fast(
        self, contract, *, kind: str, jav: bool, state: str,
    ) -> list[tuple[int, str, int]] | None:
        """利用投影索引直接聚合 `q_tops` 的实体作品计数（无需全扫 `asset` 评估 JAV_ASSET_PREDICATE）。"""
        matched = self.tops_matched_ids(contract, jav=jav, state=state)
        if matched is None:
            return None
        conn = self.ensure_fresh(contract, need_entity_postings=True)
        if conn is None:
            return None
        rows: list[tuple[int, str, int]] = []
        with self._lock:
            for eid, aids in self._present_entity_assets.items():
                meta = self._entity_meta.get(eid)
                if meta is None or meta[0] != kind:
                    continue
                common = len(aids & matched) if len(aids) <= len(matched) else len(matched & aids)
                if common > 0:
                    rows.append((eid, meta[1], common))
        rows.sort(key=lambda item: (-item[2], item[0]))
        return rows

    def tops_matched_ids(self, contract, *, jav: bool, state: str) -> set[int] | None:
        if state == "trash":
            return None
        need_act = state in {"fresh", "played", "liked", "flagged", "later"}
        conn = self.ensure_fresh(contract, need_activity=need_act)
        if conn is None:
            return None
        # 注意 q_tops 使用 PRESENT_ASSET_CLAUSE 且不带 catalog_root_predicate！
        clauses = ["is_extra=0"]
        if jav:
            clauses.append("is_jav=1")
        if pred := self._state_predicate_proj(state):
            clauses.append(pred)
        where_sql = " AND ".join(clauses)
        with self._lock:
            return {int(r[0]) for r in conn.execute(f"SELECT id FROM asset_proj WHERE {where_sql}")}


def query_index_for(contract) -> CatalogQueryIndex:
    """获取绑定在 `contract.database` 上的本地投影索引（不修改 `WebContract` 结构）。"""
    database = contract.database
    with _REGISTRY_LOCK:
        index = _INDEXES.get(database)
        if index is None:
            index = CatalogQueryIndex(database)
            _INDEXES[database] = index
        return index


def close_query_index_for(database) -> None:
    """关闭并解绑指定 `LedgerDatabase` 对应的本地侧库句柄（用于关闭/恢复前释放文件锁）。"""
    with _REGISTRY_LOCK:
        index = _INDEXES.pop(database, None)
    if index is not None:
        index.close()
