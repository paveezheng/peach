"""一个应用实例的库连接、聚合缓存与后台任务句柄。

`WebContract` 是 web 层唯一的可变状态载体，刻意不用模块级全局：测试和真实服务在
同一个解释器里各建自己的实例，任何一个全局都会让它们串到同一个库上。

它单独成一个模块，是为了把依赖方向钉死成一个走法——**它不认识任何域处理器**。
`web_catalog`、`web_entity`、`web_stats`、`web_batch` 全都 import 它，所以它一旦反
过来 import 其中任何一个，整层立刻循环。判据就是这个文件里不许出现 `from .web_`。

`CACHE_TTL` 与账本版本号归这里，因为它们决定本文件 `cached()`／`cached_lru()` 的寿命。内联 favicon 也放这里：它是
唯一一个没有磁盘文件的静态资源，而 `api` 一直从契约模块取它，这次只搬位置。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar

from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from .catalog_rules import normalise_code_key
from .config import (
    COVER_DIR,
    DATA_ROOT,
    GENERATED_DIR,
    MEDIA_ROOT_DECLARATIONS,
    SECRETS_DIR,
    SHARED_CREDENTIAL_ROOT,
    SOURCES_DIR,
    STATE_DIR,
    TOOLS_DIR,
)
from . import avatar_face
from . import brand_marks
from . import jav_poster_crop
from . import review_csv
from .jobs import BackgroundJob
from .media import normalized_path
from .platform import translate_ledger_path
# `previews` 是取图那一侧，不是 web 域处理器：依赖方向仍然只有一个走法。落盘名的
# 规则必须和 `/logo` 用的是同一个函数，否则可用性判定迟早和取图对不上。
from .previews import ENTITY_IMAGE_KINDS, LOGO_VARIANTS, entity_image_key, logo_key
from .repository import LedgerDatabase, writing_in_background
from .sse_events import EventBus
from .task_runs import TaskRunStore

LOGGER = logging.getLogger(__name__)

#: 当前读请求的账本版本快照，见 `WebContract.revision_snapshot`；不在请求里时为 None，每次现读。
_REVISION_SNAPSHOT: ContextVar[dict | None] = ContextVar("peach_revision_snapshot", default=None)
_FRESH_AGGREGATES: ContextVar[bool] = ContextVar('peach_fresh_aggregates', default=False)


@contextmanager
def revision_snapshot():
    """这一段里各表版本只读一次（一个读请求用一份）。

    一次页面请求要核对十几个聚合缓存，每个都单独开连接读一遍版本表；账本表多、触发器多，
    光是开连接、载入表结构就要十几毫秒一次。本进程有提交时（`cache_generation` 变了）
    快照作废重读：请求里自己写过的，后面的缓存照样认得出来。快照记着是哪个契约读的，
    换了契约也重读。
    """
    token = _REVISION_SNAPSHOT.set({})
    try:
        yield
    finally:
        _REVISION_SNAPSHOT.reset(token)


_EMPTY_STAMPS: Mapping[str, tuple[str, int, int, int]] = {}


class AvatarRootIndex(NamedTuple):
    """`avatar_root` 一次扫描的产物。两样东西同处一个目录，分开扫就是白扫两遍。

    `entity_images` 是已装实体图的 casefold 落盘名到它的版本（修改时间的十六进制纳秒），
    `generated` 是已经裁好的头像资产 id，`face_files` 是已存在 `.face.json` 边车的 casefold 主名，
    `face_stamps` / `provenance_stamps` 顺带记下单次 scandir 拿到的 `(path, mtime_ns, size, ino)`，
    避免 `avatar_focus` 与 `user_entity_image` 逐个实体再做 `stat()`。
    """

    entity_images: Mapping[str, str]
    generated: frozenset[int]
    face_files: frozenset[str] = frozenset()
    settling: bool = False
    face_stamps: Mapping[str, tuple[str, int, int, int]] = _EMPTY_STAMPS
    provenance_stamps: Mapping[str, tuple[str, int, int, int]] = _EMPTY_STAMPS


class _DirSnapshot(NamedTuple):
    root: Path
    mtime_ns: int | None
    settling: bool
    scanned_at: float
    checked_at: float
    ttl: float
    watch_gen: int
    value: object


class _SnapshotBucketEntry(NamedTuple):
    mtime_ns: int | None
    settling: bool
    scanned_at: float
    checked_at: float
    watch_gen: int
    files: Mapping[str, Path]


#: watchdog 启用时目录索引的安全复核间隔（秒），期间跳过 os.stat。
WATCH_RECHECK_SECONDS = 1.5
#: 嵌套快照桶缓存上限（支持 256×8 位置全常驻）。
SNAPSHOT_BUCKET_LIMIT = 2048


class _LocalDirWatcher:
    """基于 watchdog 监听本地数据目录变更，驱动无锁目录快照失效与 SSE 通知。"""

    def __init__(self, on_change) -> None:
        self._on_change = on_change
        self._observer = None
        self._lock = threading.Lock()
        self._watched: dict[str, bool] = {}  # abs_dir -> recursive
        self._generations: dict[str, int] = {}
        self._started = False

    def start(self, roots: list[tuple[Path, bool, str]]) -> None:
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except Exception:
            return

        watcher = self

        class _Handler(FileSystemEventHandler):
            def __init__(self, root_key: str, recursive: bool, topic: str) -> None:
                self._root_key = root_key
                self._recursive = recursive
                self._topic = topic

            def on_any_event(self, event) -> None:
                src = getattr(event, "src_path", None)
                dest = getattr(event, "dest_path", None)
                watcher._bump(self._root_key, src, dest, self._recursive, self._topic)

        observer = Observer()
        scheduled = 0
        for root, recursive, topic in roots:
            try:
                if not root.is_dir():
                    continue
                key = os.path.abspath(os.fspath(root))
                if key in self._watched:
                    continue
                observer.schedule(_Handler(key, recursive, topic), key, recursive=recursive)
                self._watched[key] = recursive
                self._generations.setdefault(key, 0)
                scheduled += 1
            except Exception:
                continue
        if scheduled == 0:
            return
        try:
            observer.daemon = True
            observer.start()
        except Exception:
            self._watched.clear()
            return
        self._observer = observer
        self._started = True

    def _bump(self, root_key: str, src: str | None, dest: str | None, recursive: bool, topic: str) -> None:
        with self._lock:
            self._generations[root_key] = self._generations.get(root_key, 0) + 1
            if recursive:
                for raw in (src, dest):
                    if raw:
                        parent = os.path.abspath(os.path.dirname(raw))
                        self._generations[parent] = self._generations.get(parent, 0) + 1
        try:
            self._on_change(root_key, topic)
        except Exception:
            LOGGER.debug("dir watcher callback failed", exc_info=True)

    def generation(self, path: Path) -> int:
        if not self._started:
            return -1
        key = os.path.abspath(os.fspath(path))
        if key in self._watched:
            return self._generations.get(key, 0)
        # 递归监听根目录下的嵌套子桶（例如 snapshot_root/<loc>/<h0h1>）。
        for root_key, recursive in self._watched.items():
            if recursive and (key == root_key or key.startswith(root_key + os.sep)):
                return self._generations.get(key, 0) + self._generations.get(root_key, 0)
        return -1

    def stop(self) -> None:
        observer = self._observer
        self._observer = None
        self._started = False
        if observer is not None:
            try:
                observer.stop()
                observer.join(timeout=2.0)
            except Exception:
                pass





FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#0B0B0D"/><defs><linearGradient id="pg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FF9A76"/><stop offset="1" stop-color="#F2557B"/></linearGradient></defs><path d="M16 28c-5.7 0-9.7-3.6-9.7-8.6 0-4.3 2.8-7.6 6.5-7.6 1.4 0 2.4.5 3.2 1.1.8-.6 1.8-1.1 3.2-1.1 3.7 0 6.5 3.3 6.5 7.6C25.7 24.4 21.7 28 16 28z" fill="url(#pg)"/><path d="M16 13.4V27" stroke="#0B0B0D" stroke-width="1.1" opacity=".3" stroke-linecap="round"/><path d="M17.1 11.7c.6-2.8 2.8-4.6 5.6-4.8-.2 2.8-2.2 4.7-5.6 4.8z" fill="#5FB95F"/><path d="M16 11.9c0-1.9.5-3.4 1.5-4.5" stroke="#8A5A3B" stroke-width="1.5" stroke-linecap="round" fill="none"/></svg>')

CACHE_TTL = 90

#: 目录时间距今不足这么久算「还在写」，那时扫出的目录索引只缓存 `SETTLE_TTL` 秒。
#: 见 `WebContract._directory_index`。
SETTLE_SECONDS = 2
SETTLE_TTL = 1.0

#: 封面目录里参与索引判定的边车后缀，和 `.jpg` 一起在一次 `os.scandir` 里收齐时间与大小。
_COVER_SIDECAR_SUFFIXES = (".face.json", jav_poster_crop.SIDECAR_SUFFIX, ".scraping.json")

#: `cached()` 的聚合缓存最多留这么多个键，最久没用的先淘汰。
CACHE_KEYS = 192


def path_version(path: Path) -> int | None:
    """文件或目录的修改时间，缓存键拿它认「变了没有」；不存在就是 None。

    目录的时间在里面新增、删除、换名文件时变，原地覆写已有文件时不变，所以会被这样
    读的边车一律先写临时文件再换名（`avatar_face.write_sidecar`）。
    """
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


class WebContract:
    """单个应用实例的数据库、写锁和聚合缓存；不共享模块级可变状态。"""

    def __init__(self, db_path: Path, snapshot_root: Path | None = None,
                 candidate_root: Path | None = None,
                 cover_root: Path | None = None,
                 avatar_root: Path | None = None,
                 logo_root: Path | None = None,
                 marks_root: Path | None = None,
                 poster_root: Path | None = None,
                 timeline_root: Path | None = None,
                 photo_root: Path | None = None,
                 transcode_root: Path | None = None,
                 stream_root: Path | None = None,
                 follow_sources_root: Path | None = None,
                 follow_secrets_root: Path | None = None,
                 follow_state_root: Path | None = None,
                 follow_shared_root: Path | None = None,
                 entry_links_root: Path | None = None,
                 tools_root: Path | None = None,
                 taste_history_root: Path | None = None,
                 taste_history_store: Path | None = None,
                 taste_history_import_root: Path | None = None,
                 taste_history_manifest: Path | None = None,
                 database: LedgerDatabase | None = None):
        # 候选 CSV 的目录做成实例属性而不是模块常量，复核层才能在临时目录里被测试。
        self.candidate_root = Path(candidate_root) if candidate_root is not None else GENERATED_DIR
        self.cover_root = Path(cover_root) if cover_root is not None else COVER_DIR
        self.avatar_root = Path(avatar_root) if avatar_root is not None else GENERATED_DIR / "avatars"
        # `/logo` 就是从这里读；批准候选等于把图装进这个目录。
        self.logo_root = Path(logo_root) if logo_root is not None else GENERATED_DIR / "logos"
        # 随仓库分发的标识（ADR-0026）。和上面同一个道理：读模块常量的话，用临时
        # `logo_root` 造「没装图」的测试会撞上仓库里那 198 个，判定于是说反话。
        self.marks_root = (Path(marks_root) if marks_root is not None
                           else brand_marks.STUDIOS_DIR)
        self.poster_root = Path(poster_root) if poster_root is not None else GENERATED_DIR / "posters"
        # 时间轴预览的接触印相。和上面几个不一样，它不是取不到就现做的缓存：一张图要抽
        # 一百帧，只能靠采集任务提前铺好，没铺到的片子悬停时退回九宫格。
        self.timeline_root = (Path(timeline_root) if timeline_root is not None
                              else GENERATED_DIR / "timeline")
        self.photo_root = Path(photo_root) if photo_root is not None else GENERATED_DIR / "photo-thumbs"
        self.transcode_root = (Path(transcode_root) if transcode_root is not None
                               else GENERATED_DIR / "transcodes")
        self.stream_root = Path(stream_root) if stream_root is not None else GENERATED_DIR / "stream-segments"
        # API construction passes every managed cache root. A bare WebContract is also used
        # by isolated unit tests; it must never wander into the machine's real generated tree.
        self.resource_cleanup_enabled = any(
            root is not None for root in (poster_root, photo_root, transcode_root, stream_root))
        # 追更的原始证据与本机凭据目录同样做成实例属性，测试才能落在临时目录里。
        self.follow_sources_root = (Path(follow_sources_root)
                                    if follow_sources_root is not None else SOURCES_DIR)
        self.follow_secrets_root = (Path(follow_secrets_root)
                                    if follow_secrets_root is not None else SECRETS_DIR)
        self.follow_state_root = (Path(follow_state_root)
                                  if follow_state_root is not None else STATE_DIR)
        # 人物页外部入口的开关与镜像域名。和上面几个同一个道理：走实例属性，测试才
        # 落得进临时目录，不会读到这台机器真实的偏好。
        self.entry_links_root = (Path(entry_links_root)
                                 if entry_links_root is not None else STATE_DIR)
        # 外部工具区（FFmpeg、amane 桥的 venv）。测试给临时目录，重建桥就不会碰真实工具区。
        self.tools_root = Path(tools_root) if tools_root is not None else TOOLS_DIR
        # 共享副本只承载**声明为可同步**的凭据字段，见 follow_secrets.SYNCABLE_FIELDS。
        # 复制关掉时 SHARED_CREDENTIAL_ROOT 是 None，凭据只留在本机。
        self.follow_shared_root = (Path(follow_shared_root)
                                   if follow_shared_root is not None
                                   else SHARED_CREDENTIAL_ROOT)
        # 浏览历史口味分析的产出目录，`scripts/taste_history.py --output` 的默认值。
        self.taste_history_root = (Path(taste_history_root)
                                   if taste_history_root is not None
                                   else DATA_ROOT / "review" / "taste-history")
        self.taste_history_store = (Path(taste_history_store)
                                    if taste_history_store is not None
                                    else SOURCES_DIR / "taste-history" / "history.sqlite")
        self.taste_history_import_root = (Path(taste_history_import_root)
                                          if taste_history_import_root is not None
                                          else SOURCES_DIR / "taste-history" / "imports")
        self.taste_history_manifest = (Path(taste_history_manifest)
                                       if taste_history_manifest is not None
                                       else STATE_DIR / "taste-history" / "manifest.json")
        self.database = database or LedgerDatabase(db_path, media_roots=MEDIA_ROOT_DECLARATIONS)
        self.db_path = self.database.db_path
        self.snapshot_root = Path(snapshot_root) if snapshot_root is not None else None
        #: 键 → (算出时刻, 输入版本, 结果)，见 `cached()`。
        self.cache: OrderedDict[str, tuple[float, object, object]] = OrderedDict()
        self.cache_lock = threading.Lock()
        #: 按资产取键的读缓存，LRU 限界。键空间不封闭的场景走这里，见 `cached_lru()`。
        self.keyed_cache: OrderedDict[str, tuple[float, object, object]] = OrderedDict()
        #: 封面索引的单档缓存：casefold(归一番号) → (文件时间与大小戳, 索引项或 None)。
        self._cover_entries: dict[str, tuple[tuple, dict | None]] = {}
        self._avatar_focus_lock = threading.Lock()
        self._avatar_focus_cache: OrderedDict[tuple[str, int, int, int], dict | None] = OrderedDict()
        self._provenance_cache: OrderedDict[tuple[str, int, int, int], bool] = OrderedDict()
        self._snapshot_parents: tuple[Path, ...] | None = None
        #: 无锁原子替换的目录快照指针，消除高频目录索引读取上的锁争用。
        self._dir_snapshots: dict[str, _DirSnapshot] = {}
        #: M5：嵌套快照桶（<location>/<h0h1>）按桶目录 mtime_ns 缓存，避免落入 media_io.bounded。
        self._snapshot_buckets: OrderedDict[str, _SnapshotBucketEntry] = OrderedDict()
        self._snapshot_buckets_lock = threading.Lock()
        self._dir_watcher: _LocalDirWatcher | None = None
        #: O(1) 缓存对象 id 引用计数，替代原先 O(N) 线性扫描。
        self._cached_object_ids: dict[int, int] = {}
        #: 每次 cache_bust 递增。在途计算据此判断自己出发后缓存是否失效过。
        self.cache_generation = 0
        self.revision_cache_keys: set[str] = set()
        self.aggregate_locks: dict[str, threading.RLock] = {}
        #: 每个缓存键那一份结果出发时的 `cache_generation`；判它有没有包含最近一次前台写入。
        self.cache_started: dict[str, int] = {}
        #: 最近一次前台提交（不是 `repository.in_background` 包过的线程）之后的 `cache_generation`。
        self.foreground_generation = 0
        #: 最近一次后台提交之后的 `cache_generation`。进程外的写不经提交通知，两个数都不动。
        self.background_generation = 0
        #: 后台重算写回新值的次数，按那份结果读到的表各记一次，随结果版本下发，页面据此再取一次
        #: （ADR-0146）。按表记而不是一个总数：写回一份封面统计不该让关注、发现几组页面也跟着重取。
        self.cache_landed: dict[str, int] = {}
        #: `/api/result-updates` 上一次下发的结果版本，按版本键分别记时刻与值，见 `web_tasks._throttled_versions`。
        self.published_versions: tuple[dict[str, tuple[float, str]], int] | None = None
        #: 配套本地海报（`LOCAL_POSTERS`）安装或清理的递增版本；按需裁帧（`/poster`）不推它。
        self.local_poster_version = 0
        #: 空闲批处理队列是否仍有待处理项；供 `/api/result-updates` 节流，不改变 API `busy` 语义。
        self.idle_batch_active = False
        self.idle_batch_until = 0.0
        #: 实体图与 `.face.json` 边车的稳定版本缓存：(目录路径, mtime_ns, 扫描时刻, 写入稳定中, 摘要, watch_gen, checked_at)。
        self._avatar_entity_sig: tuple[Path, int, float, bool, str, int, float] | None = None
        self.stale_refreshing: set[str] = set()
        self._stale_refresher = None
        self.follow_check_lock = threading.Lock()
        #: 进程内 SSE 事件总线，接收写入、任务、目录监视与迁移通知。
        self.events = EventBus(self.db_path)
        #: 任务中心。每个后台任务的开始、进度与结束都写这一张表，`/tasks` 只读它。
        #: 只读端由 `api` 关掉写入：那边的账本是复制来的，写一行就是一处合不回去的分叉。
        self.task_runs = TaskRunStore(self.database)
        self.task_runs.on_change = lambda: self.events.notify("tasks")
        #: 整理设置由组合根注入；垃圾检查由扫描和后处理共用领域规则。
        self.download_organize_templates = lambda: {}
        #: 后继调度（ADR-0040）。导入 `avatar_followup` 就是它的登记动作：调度器本身
        #: 不认识任何一种后继，登记表在 `followups.REGISTRY` 里。
        from . import avatar_followup  # noqa: F401  登记补头像后继
        from . import creator_identity_followup  # noqa: F401  登记创作者身份查找后继
        from . import download_postprocess  # noqa: F401  登记云下载后处理
        from . import feed_followup  # noqa: F401  登记新作资料采集后继
        from . import follow_creators  # noqa: F401  登记关注作者建档后继
        from . import performer_alias_followup  # noqa: F401  登记补女优别名后继
        from . import performer_profile_followup  # noqa: F401  登记补女优资料后继
        from . import sample_followup  # noqa: F401  登记番号样张采集后继
        from . import seed_followup  # noqa: F401  登记导入实体种子后继
        from . import studio_followup  # noqa: F401  登记厂牌官网与标识补全后继
        from .followups import FollowupRunner
        self.followups = FollowupRunner(self)
        self.follow_job = self._job("PeachFollowCheckJob", "follow-check")
        self.feed_job = self._job("PeachFeedCheckJob", "feed-check")
        self.want_job = self._job("PeachWantScrapeJob", "want-scrape")
        self.want_search_job = self._job("PeachWantSearchJob", "want-search")
        #: 想要定时查找因来源失败停下后，下一轮最早何时起（`time.monotonic()`）；None 是没在歇。
        self.want_search_resume_at = None
        self.follow_resolve_job = self._job("PeachFollowResolveJob", "follow-resolve")
        self.taste_refresh_job = self._job("PeachTasteRefreshJob", "taste-refresh")
        self.link_prune_job = self._job("PeachLinkPruneJob", "link-prune")
        self.scraping_cover_job = self._job("PeachScrapingCoverJob", "scraping-cover")
        self.amane_bridge_job = self._job("PeachAmaneBridgeJob", "amane-bridge")
        self.source_check_job = self._job("PeachSourceCheckJob", "source-check")
        self.face_models_job = self._job("PeachFaceModelsJob", "face-models")
        self.library_processing_job = self._job(
            "PeachLibraryProcessingJob", "library-processing")
        self.thumbnail_job = self._job(
            "PeachTimelineThumbnailJob", "timeline-thumbnails")
        self.resource_apply_job = self._job("PeachResourceApplyJob", "resource-apply")
        self.media_repair_job = self._job("PeachMediaRepairJob", "media-repair")
        # 整理（ADR-0039）：同一时间只跑一批，互斥由这个任务自己的键提供。
        self.organize_job = self._job("PeachOrganizeJob", "organize")
        self.follow_scheduler = None
        #: 关注卡缩略图的画面签名缓存（`follow_faces.FollowFaceIndex`），由 `api` 接上；
        #: 裸契约不联网，组里只按缩略图地址认同一张。
        self.follow_faces = None
        #: 订阅源的定时拉取（ADR-0042）。与追更共用 `follow_scheduler` 那一个实现，
        #: 只是各占一个 job id 与一份状态文件；由 `api` 在装配时接上。
        self.feed_scheduler = None
        #: 定时拉取上一次派存量后继的时刻（`time.monotonic()`）；None 是本进程还没派过
        #: （`web_feeds.STOCK_INTERVAL`）。
        self.feed_stock_planned_at = None
        #: 云下载（`downloads.DownloadService`），由 `api` 在装配时接上；没接上时
        #: `/api/downloads` 回「云下载没有启用」。
        self.downloads = None
        #: 批量修 MP4 头要的两件东西，由 `api` 在装配时接上：它们属于播放链路，
        #: 建在 app 那一侧，契约这边只留接口。没接上时修复端点会说清楚。
        self.header_repairs = None
        self.transcode_service = None
        # 两块后台任务的锁、状态和线程都归 BackgroundJob 管，契约上只留这两个字段。
        # 任务 id 的键名沿用各自原有的名字：它随公开投影下发，是前端契约。
        self.resource_scan = self._job(
            "PeachResourceScanJob", "resource-scan", id_key="scan_id")
        self.link_check = self._job("PeachLinkCheckJob", "link-check", id_key="check_id")
        self._fts_available: bool | None = None
        self.database.after_commit = self.cache_bust

    def _job(self, name: str, task_key: str, *, id_key: str = "job_id") -> BackgroundJob:
        """建一个后台任务并接进任务中心。task_key 就是它在活动页上的身份。"""
        return BackgroundJob(name, id_key=id_key, task_key=task_key,
                             runs=self.task_runs, followup_runner=self.followups)

    def _track_cached_add(self, value: object) -> None:
        obj_id = id(value)
        self._cached_object_ids[obj_id] = self._cached_object_ids.get(obj_id, 0) + 1

    def _track_cached_remove(self, value: object) -> None:
        obj_id = id(value)
        count = self._cached_object_ids.get(obj_id, 0)
        if count <= 1:
            self._cached_object_ids.pop(obj_id, None)
        else:
            self._cached_object_ids[obj_id] = count - 1

    def _rebuild_cached_object_ids(self) -> None:
        counts: dict[int, int] = {}
        for entry in self.cache.values():
            oid = id(entry[2])
            counts[oid] = counts.get(oid, 0) + 1
        for entry in self.keyed_cache.values():
            oid = id(entry[2])
            counts[oid] = counts.get(oid, 0) + 1
        self._cached_object_ids = counts

    def cached(self, key, fn, *, ttl: float = CACHE_TTL, version=None):
        """带 TTL 的读缓存。`fn` 刻意在锁外算——它会读 CSV、查库，拿着锁算会把
        并发请求全串起来。

        `version` 是这份结果依赖的输入的版本，与存下的不同就算没命中。一个键只存
        最新算的那一版：封面刮削期间目录版本一直在变，按版本另起键会把整目录索引
        一份份堆在内存里。

        代价是计算期间缓存可能被 `cache_bust()` 清掉，那份还没写回的值就是失效前的
        快照。复核页正是这个场景：`q_review` 在算，用户批准了一条候选，
        `w_review_decision` 调 `cache_bust`；旧实现照样把批准前的快照写回去，
        于是用户批准完刷新，看到的还是批准前的列表，而且持续整整一个 TTL。

        用代次挡住：写回前确认这期间没有失效过，否则丢弃这次结果。按版本核验的键
        （`revision_cache_keys`）不挡：版本在计算前读好，期间有写入，下一次读到新版本
        照样重算；挡掉它们只会让长任务频繁提交时上秒的计算永远存不进去，每个读者各算一遍。
        """
        now = time.monotonic()
        with self.cache_lock:
            hit = self.cache.get(key)
            if hit and hit[1] == version and now - hit[0] < ttl:
                self.cache.move_to_end(key)
                return hit[2]
            generation = self.cache_generation
        value = fn()
        with self.cache_lock:
            if generation == self.cache_generation or key in self.revision_cache_keys:
                # 时间戳沿用进入时的 now：算得比 TTL 还久的结果直接算过期，
                # 宁可下次重算，也不要把一份已经旧了的数据当新的用。
                previous = self.cache.get(key)
                if previous is not None:
                    self._track_cached_remove(previous[2])
                self.cache[key] = (now, version, value)
                self._track_cached_add(value)
                self.cache_started[key] = generation
                self.cache.move_to_end(key)
                while len(self.cache) > CACHE_KEYS:
                    evicted, evicted_entry = self.cache.popitem(last=False)
                    self._track_cached_remove(evicted_entry[2])
                    self.cache_started.pop(evicted, None)
                    # 键空间不封闭的聚合（按作者、按筛选口径）的锁和登记跟着结果一起走，
                    # 否则这两份只增不减。正被别的线程拿着的锁摘掉也无妨，持有者手里还有它；
                    # 同键再来时 `cached_until_changed` 会重新登记。
                    self.revision_cache_keys.discard(evicted)
                    self.aggregate_locks.pop(evicted, None)
        return value

    def cached_for(self, key, fn, *, ttl: float):
        """只按时间过期、不随提交通知清掉的缓存，给允许旧上几分钟的结果用（搜索推荐池）。

        `cached` 的键每次提交都被 `cache_bust` 清掉；后台任务每几秒提交一次时，这类结果等于没有缓存。
        """
        with self.cache_lock:
            self.revision_cache_keys.add(key)
        return self.cached(key, fn, ttl=ttl)

    def cached_lru(self, key, fn, *, maxsize: int = 192, ttl: float = CACHE_TTL, tables=None, inputs=()):
        """带 TTL 的 LRU 读缓存，给键空间不封闭的场景用（`/api/related` 按资产取键）。

        与聚合缓存分开计量，容量和 TTL 可由调用方指定。计算在锁外进行，
        计算期间发生提交或显式失效时，结果不进入缓存。

        给了 `tables`（结果读到的账本表）时改按这些表的版本与 `inputs` 核验：提交通知不清它，
        计算期间有提交也照样写回（版本在计算前读好，期间有写入，下一次读到新版本照样重算）。
        后台任务每几秒提交一次时，不按版本核验的结果几乎存不住，算得比提交间隔慢的永远写不进。
        """
        now = time.monotonic()
        version = None
        if tables is not None:
            revision = self.ledger_revision(tables)
            version = None if revision is None else (revision, *inputs)
        with self.cache_lock:
            hit = self.keyed_cache.get(key)
            if hit and now - hit[0] < ttl and hit[1] == version:
                self.keyed_cache.move_to_end(key)
                return hit[2]
            generation = self.cache_generation
        value = fn()
        with self.cache_lock:
            if generation == self.cache_generation or version is not None:
                previous = self.keyed_cache.get(key)
                if previous is not None:
                    self._track_cached_remove(previous[2])
                self.keyed_cache[key] = (now, version, value)
                self._track_cached_add(value)
                self.keyed_cache.move_to_end(key)
                while len(self.keyed_cache) > maxsize:
                    _, evicted_entry = self.keyed_cache.popitem(last=False)
                    self._track_cached_remove(evicted_entry[2])
        return value

    def ledger_revision(self, tables=()) -> int | None:
        """账本版本号：`ledger_revision` 各行之和（migration 0038）。

        每张账本表的增删改都由触发器给自己那一行加一，不论写的是服务、CLI 脚本还是
        账本同步，所以这个数变了就是账本变了。任务中心的心跳不挂触发器；播放心跳只改的
        观看进度列不推 asset 的版本（migration 0054）。库还没迁移到
        0038（或根本没有库）时返回 None。
        `tables` 非空时只累计这些表的版本。
        """
        revisions = self._table_revisions()
        if revisions is None:
            return None
        if not tables:
            return sum(revisions.values())
        return sum(revisions.get(table, revisions.get('asset', 0) if table == 'asset_catalog' else 0)
                   for table in set(tables))

    def ledger_tables_except(self, excluded) -> tuple[str, ...]:
        """登记了版本的账本表，去掉 `excluded`：聚合读的表太多、列不全时，按「除这几张以外」声明依赖。
        读不到版本表时为空，`cached_until_changed` 随之退回整本账本的版本。"""
        revisions = self._table_revisions()
        if revisions is None:
            return ()
        return tuple(table for table in sorted(revisions) if table not in excluded)

    def _table_revisions(self) -> dict[str, int] | None:
        snapshot = _REVISION_SNAPSHOT.get()
        if (snapshot is not None and snapshot.get("contract") is self
                and snapshot.get("generation") == self.cache_generation):
            return snapshot["revisions"]
        generation = self.cache_generation
        try:
            with self.read_connection() as connection:
                revisions = {str(table): int(count) for table, count in connection.execute(
                    "SELECT tbl, n FROM ledger_revision")}
        except sqlite3.Error:
            revisions = None
        if snapshot is not None:
            snapshot.update(contract=self, generation=generation, revisions=revisions)
        return revisions

    def cached_until_changed(self, key: str, fn, *inputs, tables=(), allow_stale=True):
        """只读账本聚合的缓存：账本版本号与 `inputs` 都没变就一直命中，不按时间过期。

        `inputs` 是聚合读到的账本之外的东西的版本（候选目录、头像目录、浏览历史库），
        由调用方给出：漏一样，那一样变了页面就一直是旧的。版本号在计算前读，计算期间
        有进程外的写，结果记在旧版本下，下一次请求读到新版本照样重算。库还没有版本号时
        退回 `CACHE_TTL`。
        `tables` 声明聚合依赖的表，留空时累计全库版本；缓存经过提交通知后仍按版本核验，
        同键的并发请求共用一次计算。

        带 `tables` 的键在版本变了、手上那份之后只有本进程的后台提交时，先回那一份，另起
        后台重算（ADR-0146）：后台任务写的东西晚几秒无妨；前台写入与进程外的写之后照旧
        当场重算。不带 `tables` 的键按全库版本同步核验，不返回过期结果。
        `allow_stale=False` 的馆藏统计与本次读取的列表配对，后台写入后也同步重算。
        """
        if not allow_stale:
            token = _FRESH_AGGREGATES.set(True)
            try:
                return self._cached_by_tables(key, fn, inputs, tables)
            finally:
                _FRESH_AGGREGATES.reset(token)
        if not tables or _FRESH_AGGREGATES.get():
            return self._cached_by_tables(key, fn, inputs, tables)
        revision = self.ledger_revision(tables)
        if revision is not None:
            version = (tuple(tables), revision, *inputs)
            schedule = False
            with self.cache_lock:
                hit = self.cache.get(key)
                started = self.cache_started.get(key, -1)
                # 手上那份之后只有后台提交：没有前台写入，也有一次本进程的后台提交说明版本为什么变了。
                # 进程外的写（命令行、账本同步）不经提交通知，照旧当场重算。
                stale = (hit is not None and hit[1] != version and started >= self.foreground_generation
                         and self.background_generation > started)
                if stale:
                    self.cache.move_to_end(key)
                    schedule = key not in self.stale_refreshing
                    self.stale_refreshing.add(key)
            if stale:
                if schedule:
                    self._refresh_later(key, fn, inputs, tables)
                return hit[2]
        return self._cached_by_tables(key, fn, inputs, tables)

    def _refresh_later(self, key, fn, inputs, tables) -> None:
        """两条后台线程并行重算过期的键，避免重聚合阻塞轻聚合；同一个键在途时不重复排。"""
        from concurrent.futures import ThreadPoolExecutor

        def work():
            try:
                self._cached_by_tables(key, fn, inputs, tables)
                with self.cache_lock:
                    for table in set(tables):
                        self.cache_landed[table] = self.cache_landed.get(table, 0) + 1
                self.events.notify("result")
            except Exception:  # noqa: BLE001 - 后台重算失败时下一次读照旧当场重算，原因记日志
                LOGGER.exception("Background cache recompute %s failed", key)
                with self.cache_lock:
                    removed = self.cache.pop(key, None)
                    if removed is not None:
                        self._track_cached_remove(removed[2])
            finally:
                with self.cache_lock:
                    self.stale_refreshing.discard(key)

        with self.cache_lock:
            if self._stale_refresher is None:
                self._stale_refresher = ThreadPoolExecutor(max_workers=2, thread_name_prefix="PeachCacheRefresh")
            refresher = self._stale_refresher
        refresher.submit(work)

    def _cached_by_tables(self, key: str, fn, inputs, tables):
        # 指定依赖表的聚合共用一次计算；提交后仍按这些表的代次核验。
        with self.cache_lock:
            lock = self.aggregate_locks.setdefault(key, threading.RLock())

        def compute():
            # 结果要记在刚读的新版本下：算的时候嵌套读到的缓存也当场核验、不回旧值，
            # 否则新版本号底下存的是一份旧结果，下一次后台写入之前一直命中。
            token = _FRESH_AGGREGATES.set(True)
            try:
                return fn()
            finally:
                _FRESH_AGGREGATES.reset(token)
        with lock:
            revision = self.ledger_revision(tables)
            with self.cache_lock:
                if revision is None:
                    self.revision_cache_keys.discard(key)
                else:
                    self.revision_cache_keys.add(key)
            version = (tuple(tables), revision, *inputs) if tables else (revision, *inputs)
            return self.cached(key, compute, ttl=CACHE_TTL if revision is None else math.inf, version=version)

    def start_dir_watcher(self) -> None:
        """启用 watchdog 监听本机数据根目录，为目录索引提供 0-stat 无锁快路径与即时 SSE 通知。"""
        if self._dir_watcher is not None:
            return
        candidate_key = os.path.abspath(os.fspath(self.candidate_root))

        def _on_dir_change(root_key: str, topic: str) -> None:
            if root_key == candidate_key:
                review_csv.invalidate_candidate_version_cache(self.candidate_root)
            self.events.notify(topic)

        watcher = _LocalDirWatcher(_on_dir_change)
        roots: list[tuple[Path, bool, str]] = [
            (self.cover_root, False, "result"),
            (self.avatar_root, False, "result"),
            (self.logo_root, False, "result"),
            (self.poster_root, False, "result"),
            (self.candidate_root, False, "result"),
            (self.db_path.parent, False, "all"),
        ]
        if self.snapshot_root is not None:
            roots.append((self.snapshot_root, True, "result"))
        watcher.start(roots)
        self._dir_watcher = watcher
        if watcher.generation(self.candidate_root) >= 0:
            review_csv.register_candidate_watcher(
                self.candidate_root, lambda: watcher.generation(self.candidate_root),
            )

    def stop_background_jobs(self) -> None:
        """服务关停时丢掉后台任务状态并等线程收工。

        谁在跑归契约自己知道，`api` 的 lifespan 不该再列一遍任务清单。
        """
        self.events.close()
        if self._dir_watcher is not None:
            review_csv.unregister_candidate_watcher(self.candidate_root)
            self._dir_watcher.stop()
            self._dir_watcher = None
        self.resource_scan.stop()
        self.follow_job.stop()
        self.scraping_cover_job.stop()
        self.library_processing_job.stop()
        self.thumbnail_job.stop()
        self.follow_resolve_job.stop()
        self.taste_refresh_job.stop()
        self.link_prune_job.stop()
        self.resource_apply_job.stop()
        self.link_check.stop()
        self.feed_job.stop()
        self.want_job.stop()
        self.want_search_job.stop()
        self.organize_job.stop()
        self.media_repair_job.stop()
        self.amane_bridge_job.stop()
        self.source_check_job.stop()
        if hasattr(self, "javdb_browser_login"):
            self.javdb_browser_login.close()
        for login in getattr(self, "source_browser_logins", {}).values():
            login.close()
        self.face_models_job.stop()
        if hasattr(self, 'task_resource_monitor'):
            self.task_resource_monitor.close()
        if hasattr(self, "jav_discovery_metadata"):
            self.jav_discovery_metadata.stop()
        self.followups.stop()
        if self._stale_refresher is not None:
            self._stale_refresher.shutdown(wait=False, cancel_futures=True)

    def cache_bust(self):
        with self.cache_lock:
            self.cache = OrderedDict((key, value) for key, value in self.cache.items()
                                     if key in self.revision_cache_keys)
            # 按版本核验的那几条留着：版本没变就还是对的，变了下一次读自然重算。
            self.keyed_cache = OrderedDict((key, value) for key, value in self.keyed_cache.items()
                                           if value[1] is not None)
            self._rebuild_cached_object_ids()
            # 在途计算靠这个数认出「我出发之后缓存失效过」，从而放弃写回。
            self.cache_generation += 1
            # 前台写入之后，出发更早的那份缓存不许再先回旧值：写的人要立刻看到自己写的。
            if writing_in_background():
                self.background_generation = self.cache_generation
            else:
                self.foreground_generation = self.cache_generation
        self.events.notify("result")

    def is_cached_object(self, value: object) -> bool:
        """O(1) 判定对象是否仍驻留在契约缓存中（不再线性扫描 384 条目）。"""
        with self.cache_lock:
            if not self.cache and not self.keyed_cache:
                return False
            return self._cached_object_ids.get(id(value), 0) > 0

    def read_connection(self):
        return self.database.read_connection()

    def write_transaction(self, *, notify: bool = True):
        """`notify=False` 的写入不清缓存，给只改观看进度的播放心跳用（`LedgerDatabase.write_transaction`）。"""
        return self.database.write_transaction(notify=notify)

    def _snapshot_root_parents(self) -> tuple[Path, ...]:
        if self._snapshot_parents is not None:
            return self._snapshot_parents
        if self.snapshot_root is None:
            return ()
        abs_root = Path(os.path.abspath(os.fspath(self.snapshot_root)))
        try:
            resolved = self.snapshot_root.resolve()
        except OSError:
            resolved = abs_root
        parents = (abs_root,) if resolved == abs_root else (abs_root, resolved)
        self._snapshot_parents = parents
        return parents

    def snapshot_index(self) -> Mapping[str, Path]:
        """本机 `snapshot_root` 目录索引：casefold 文件名 → 解析后的文件路径。"""
        if self.snapshot_root is None:
            return {}
        return self._directory_index("snapshot-index", self.snapshot_root, self._scan_snapshot_root,
                                     ttl=math.inf)

    def _scan_snapshot_root(self) -> Mapping[str, Path]:
        if self.snapshot_root is None:
            return {}
        try:
            base = self.snapshot_root.resolve() if os.name != "nt" else Path(os.path.abspath(os.fspath(self.snapshot_root)))
        except OSError:
            base = Path(os.path.abspath(os.fspath(self.snapshot_root)))
        found: dict[str, Path] = {}
        try:
            with os.scandir(base) as entries:
                for entry in entries:
                    if entry.is_file():
                        found[entry.name.casefold()] = base / entry.name
        except OSError:
            return {}
        return found

    def poster_index(self) -> frozenset[str]:
        """本机 `poster_root` 目录索引：已生成本地海报的 casefold 文件名集合。"""
        return self._directory_index("poster-index", self.poster_root, self._scan_poster_root,
                                     ttl=math.inf)

    def note_local_poster(self) -> None:
        """配套本地海报安装或清理后递增版本号，通知馆藏页按需重取。"""
        with self.cache_lock:
            self.local_poster_version += 1
        self.events.notify("result")

    def is_idle_batch_active(self, now: float | None = None) -> bool:
        """空闲批处理当前仍在执行，或处于连续两项之间的短暂衔接窗口内。"""
        if self.idle_batch_active:
            return True
        current = time.monotonic() if now is None else now
        return self.idle_batch_until > current

    def _scan_poster_root(self) -> frozenset[str]:
        found: set[str] = set()
        try:
            with os.scandir(self.poster_root) as entries:
                for entry in entries:
                    lower = entry.name.casefold()
                    if lower.endswith("_4.jpg") and entry.is_file():
                        found.add(lower)
        except OSError:
            return frozenset()
        return frozenset(found)

    def _dir_is_settling(self, key: str, root: Path) -> bool:
        snap = self._dir_snapshots.get(key)
        if snap is not None and snap.root == root:
            return snap.settling
        version = path_version(root)
        return version is not None and time.time_ns() - version < SETTLE_SECONDS * 1_000_000_000

    def has_local_poster(self, asset_id) -> bool:
        """是否存在本机生成的 `{asset_id}_4.jpg` 海报，优先走目录索引避免逐行 stat。"""
        name = f"{asset_id}_4.jpg"
        if name.casefold() in self.poster_index():
            return True
        if self._dir_is_settling("poster-index", self.poster_root):
            return (self.poster_root / name).is_file()
        return False

    def has_snapshot(self, raw_path: str | None) -> bool:
        return self.snapshot_file(raw_path) is not None

    def _snapshot_root_fast_prefixes(self) -> tuple[tuple[str, ...], frozenset[str]]:
        cached = getattr(self, "_snapshot_fast_prefixes", None)
        if cached is not None:
            return cached
        parents = self._snapshot_root_parents()
        roots = frozenset(os.fspath(root).rstrip(os.sep) for root in parents)
        prefixes = tuple(f"{r}{os.sep}" for r in roots)
        cached = (prefixes, roots)
        self._snapshot_fast_prefixes = cached
        return cached

    def _snapshot_bucket_index(self, bucket_dir: Path | str, *, is_abs_key: bool = False) -> _SnapshotBucketEntry:
        """M5：按 `<location>/<h0h1>` 嵌套桶目录 `mtime_ns` 缓存桶内文件，跳过 `media_io.bounded`。"""
        bucket_key = bucket_dir if (is_abs_key and isinstance(bucket_dir, str)) else os.path.abspath(os.fspath(bucket_dir))
        req_snap = _REVISION_SNAPSHOT.get()
        if req_snap is not None:
            buckets_req = req_snap.get("snapshot_buckets")
            if buckets_req is None:
                buckets_req = {}
                req_snap["snapshot_buckets"] = buckets_req
            req_key = (id(self), bucket_key, self.cache_generation)
            hit = buckets_req.get(req_key)
            if hit is not None:
                return hit

        bucket_path = Path(bucket_key) if isinstance(bucket_dir, str) else bucket_dir
        watcher = self._dir_watcher
        watch_gen = watcher.generation(bucket_path) if watcher is not None else -1
        now = time.monotonic()
        with self._snapshot_buckets_lock:
            cached = self._snapshot_buckets.get(bucket_key)
        if (
            cached is not None
            and not cached.settling
            and watch_gen >= 0
            and cached.watch_gen == watch_gen
            and now - cached.checked_at < WATCH_RECHECK_SECONDS
        ):
            if req_snap is not None:
                req_snap["snapshot_buckets"][(id(self), bucket_key, self.cache_generation)] = cached
            return cached

        version = path_version(bucket_path)
        settling = version is not None and time.time_ns() - version < SETTLE_SECONDS * 1_000_000_000
        if cached is not None and cached.mtime_ns == version:
            if version is None:
                if now - cached.scanned_at < SETTLE_TTL:
                    if req_snap is not None:
                        req_snap["snapshot_buckets"][(id(self), bucket_key, self.cache_generation)] = cached
                    return cached
            elif cached.settling == settling and (not settling or now - cached.scanned_at < SETTLE_TTL):
                entry = cached
                if watch_gen >= 0:
                    entry = cached._replace(watch_gen=watch_gen, checked_at=now)
                    with self._snapshot_buckets_lock:
                        self._snapshot_buckets[bucket_key] = entry
                        self._snapshot_buckets.move_to_end(bucket_key)
                if req_snap is not None:
                    req_snap["snapshot_buckets"][(id(self), bucket_key, self.cache_generation)] = entry
                return entry

        files: dict[str, Path] = {}
        if version is not None:
            try:
                base = bucket_path.resolve() if os.name != "nt" else Path(bucket_key)
            except OSError:
                base = Path(bucket_key)
            try:
                with os.scandir(base) as entries:
                    for item in entries:
                        if item.is_file():
                            files[item.name.casefold()] = base / item.name
            except OSError:
                files = {}
        entry = _SnapshotBucketEntry(version, settling, now, now, watch_gen, files)
        with self._snapshot_buckets_lock:
            self._snapshot_buckets[bucket_key] = entry
            self._snapshot_buckets.move_to_end(bucket_key)
            while len(self._snapshot_buckets) > SNAPSHOT_BUCKET_LIMIT:
                self._snapshot_buckets.popitem(last=False)
        if req_snap is not None:
            req_snap["snapshot_buckets"][(id(self), bucket_key, self.cache_generation)] = entry
        return entry

    def snapshot_file(self, raw_path: str | None) -> Path | None:
        """账本里那条接触印相路径在本机的文件；本机生成目录（含嵌套桶）走目录索引，外部路径走有界探测。"""
        if not raw_path:
            return None
        if self.snapshot_root is None:
            path = Path(raw_path)
            return path if path.is_file() else None
        # 快路径：本机原生路径直接前缀命中 snapshot_root 时跳过 translate_ledger_path 与 Path 构造。
        if isinstance(raw_path, str) and ".." not in raw_path and (not os.altsep or os.altsep not in raw_path):
            prefixes, roots = self._snapshot_root_fast_prefixes()
            if raw_path.startswith(prefixes):
                parent_str, _, fname = raw_path.rpartition(os.sep)
                if parent_str in roots:
                    hit = self.snapshot_index().get(fname.casefold())
                    if hit is not None:
                        return hit
                    if self._dir_is_settling("snapshot-index", self.snapshot_root):
                        direct = self.snapshot_root / fname
                        if direct.is_file():
                            try:
                                return direct.resolve() if os.name != "nt" else Path(os.path.abspath(os.fspath(direct)))
                            except OSError:
                                return direct
                    return None
                bucket = self._snapshot_bucket_index(parent_str, is_abs_key=True)
                hit = bucket.files.get(fname.casefold())
                if hit is not None:
                    return hit
                if bucket.settling:
                    abs_path = Path(raw_path)
                    if abs_path.is_file():
                        try:
                            return abs_path.resolve() if os.name != "nt" else abs_path
                        except OSError:
                            return abs_path
                return None
        translated = translate_ledger_path(raw_path)
        abs_path = Path(os.path.abspath(os.fspath(translated)))
        parents = self._snapshot_root_parents()
        if abs_path.parent in parents:
            hit = self.snapshot_index().get(abs_path.name.casefold())
            if hit is not None:
                return hit
            if self._dir_is_settling("snapshot-index", self.snapshot_root):
                direct = self.snapshot_root / abs_path.name
                if direct.is_file():
                    try:
                        return direct.resolve() if os.name != "nt" else Path(os.path.abspath(os.fspath(direct)))
                    except OSError:
                        return direct
            return None
        if any(abs_path.is_relative_to(root) for root in parents):
            bucket = self._snapshot_bucket_index(abs_path.parent)
            hit = bucket.files.get(abs_path.name.casefold())
            if hit is not None:
                return hit
            if bucket.settling and abs_path.is_file():
                try:
                    return abs_path.resolve() if os.name != "nt" else abs_path
                except OSError:
                    return abs_path
            return None
        try:
            from . import media_io
            key = media_io.mount_key(abs_path)
            path = media_io.bounded(key, normalized_path, raw_path)
            if isinstance(path, Path) and media_io.bounded(media_io.mount_key(path), path.is_file):
                return path
            return None
        except OSError:
            return None

    def cover_path(self, code: str | None) -> Path | None:
        """封面按归一番号存一份，多个文件共用同一张；没有就返回 None。"""
        key = normalise_code_key(code)
        if not key:
            return None
        path = self.cover_root / f"{key}.jpg"
        from .cover_artwork import has_javdb_source
        return path if path.is_file() and not has_javdb_source(path) else None

    def cover_index(self) -> dict[str, dict]:
        """封面目录扫一遍的索引：casefold(归一番号) → 两份取景提示加封面版本。

        值的形状是 `{"frame": 人脸中心或 None, "poster": 正封框或 None, "version": 修改时间}`。
        两份边车各描述一件事，一次目录扫描一起收齐：`.face.json` 说脸在哪，
        `.poster.json` 说正封那一块在哪。版本见 `cover_version`。

        卡片列表逐行问「有封面吗」「取景是多少」，一页 60 行就是 120+ 次 stat 加
        读文件；封面目录一次 scandir 就覆盖全部番号。`/cover` 端点仍走 `cover_path()`
        直读，取图不受索引影响。

        索引只认封面目录的修改时间，不随账本提交失效，也不按时间过期；单档缓存按封面与各
        边车的修改时间和大小复用未变条目，重扫只读变动的封面。封面与边车的写入方
        （`cover_artwork.install_cover`、`jav_poster_crop.write_sidecar`）都先写临时文件
        再换名，新增、替换、删除都会改目录时间。目录不存在时退回 `CACHE_TTL`。刚写过的目录
        见 `_directory_index`。
        """
        return self._directory_index("cover-index", self.cover_root, self._scan_cover_root,
                                     ttl=math.inf)

    def _directory_index(self, key: str, root: Path, scan, *, ttl: float):
        """按目录修改时间缓存的一次目录扫描；目录不存在时退回 `CACHE_TTL`。

        目录时间取自文件系统的时钟刻度（NTFS 约 15 ms），装图的一连串换名可能落在同一
        刻度里：读者在两次换名之间扫到的半成品，和换完之后的目录时间相同。所以照 Git 判
        「新近修改」的做法，目录时间距今不足 `SETTLE_SECONDS` 时扫出的结果只按
        `SETTLE_TTL` 缓存，版本里另记一档，目录静下来之后重扫一次才按 `ttl` 缓存。
        `ttl` 为无穷时这一份不随提交通知清掉。

        快路径分两级：
        1. 请求级 `ContextVar` 快照（`revision_snapshot()` 内）：同请求重复调用 0 次 stat、0 次加锁；
        2. 实例级无锁原子快照指针 + watchdog 监视：稳定目录在安全复核窗内 0 次 stat、0 次加锁，
           未启用监视器或复核到期时做 1 次 stat 校验后无锁返回。
        """
        req_snap = _REVISION_SNAPSHOT.get()
        req_key = (id(self), key, root, self.cache_generation)
        if req_snap is not None:
            dir_indexes = req_snap.get("dir_indexes")
            if dir_indexes is None:
                dir_indexes = {}
                req_snap["dir_indexes"] = dir_indexes
            elif req_key in dir_indexes:
                return dir_indexes[req_key]

        now = time.monotonic()
        snap = self._dir_snapshots.get(key)
        # 兼容测试直接清空 self.cache.clear()：若缓存槽已空则视快照失效。
        if snap is not None and self.cache.get(key) is None:
            snap = None
        watcher = self._dir_watcher
        watch_gen = watcher.generation(root) if watcher is not None else -1

        if (
            snap is not None
            and snap.root == root
            and not snap.settling
            and watch_gen >= 0
            and snap.watch_gen == watch_gen
            and now - snap.checked_at < WATCH_RECHECK_SECONDS
            and now - snap.scanned_at < snap.ttl
        ):
            if req_snap is not None:
                req_snap["dir_indexes"][req_key] = snap.value
            return snap.value

        version = path_version(root)
        settling = version is not None and time.time_ns() - version < SETTLE_SECONDS * 1_000_000_000
        effective_ttl = CACHE_TTL if version is None else (SETTLE_TTL if settling else ttl)
        if (
            snap is not None
            and snap.root == root
            and snap.mtime_ns == version
            and snap.settling == settling
            and now - snap.scanned_at < effective_ttl
        ):
            if watch_gen >= 0 and (snap.watch_gen != watch_gen or now - snap.checked_at >= WATCH_RECHECK_SECONDS):
                self._dir_snapshots[key] = snap._replace(watch_gen=watch_gen, checked_at=now)
            if req_snap is not None:
                req_snap["dir_indexes"][req_key] = snap.value
            return snap.value

        with self.cache_lock:
            lock = self.aggregate_locks.setdefault(key, threading.RLock())
            if version is not None:
                self.revision_cache_keys.add(key)
        with lock:
            if version is None:
                value = self.cached(key, scan, version=None)
            else:
                settling = time.time_ns() - version < SETTLE_SECONDS * 1_000_000_000
                effective_ttl = SETTLE_TTL if settling else ttl
                value = self.cached(key, scan, ttl=effective_ttl, version=(version, settling))
            # 沿用 cached 写入的扫描时刻，确保外部 mock time.monotonic 时 TTL 行为完全一致。
            cached_entry = self.cache.get(key)
            scanned_at = cached_entry[0] if cached_entry is not None else now
            self._dir_snapshots[key] = _DirSnapshot(
                root, version, settling, scanned_at, now, ttl if version is not None else CACHE_TTL, watch_gen, value,
            )
        if req_snap is not None:
            req_snap["dir_indexes"][req_key] = value
        return value

    def _cover_root_snapshot(self) -> tuple[list[tuple[str, str, tuple[int, int]]],
                                            dict[str, tuple[int, int]],
                                            dict[str, tuple[int, int]],
                                            dict[str, tuple[int, int]],
                                            dict[str, tuple[int, int]]]:
        """一次目录扫描收齐封面与边车的 `(mtime_ns, size)`，连同竖版正封子目录。

        边车与竖版正封同时保留精确实名与 casefold 映射：大小写敏感的文件系统优先命中精确
        名称，大小写不敏感的文件系统在名称大小写不同时仍能识别变动。
        """
        covers: list[tuple[str, str, tuple[int, int]]] = []
        sidecars_exact: dict[str, tuple[int, int]] = {}
        sidecars_folded: dict[str, tuple[int, int]] = {}
        with os.scandir(self.cover_root) as entries:
            for entry in entries:
                name = entry.name
                is_jpg = name.endswith(".jpg")
                lower = name.casefold()
                if not is_jpg and not lower.endswith(_COVER_SIDECAR_SUFFIXES):
                    continue
                try:
                    stat = entry.stat()
                except OSError:
                    continue
                stamp = (stat.st_mtime_ns, stat.st_size)
                if is_jpg:
                    covers.append((name, entry.path, stamp))
                else:
                    sidecars_exact[name] = stamp
                    sidecars_folded[lower] = stamp
        front_exact: dict[str, tuple[int, int]] = {}
        front_folded: dict[str, tuple[int, int]] = {}
        try:
            with os.scandir(self.cover_root / jav_poster_crop.FRONT_DIRECTORY) as entries:
                for entry in entries:
                    lower = entry.name.casefold()
                    if not lower.endswith(".jpg"):
                        continue
                    try:
                        if not entry.is_file():
                            continue
                        stat = entry.stat()
                    except OSError:
                        continue
                    stamp = (stat.st_mtime_ns, stat.st_size)
                    front_exact[entry.name] = stamp
                    front_folded[lower] = stamp
        except OSError:
            pass
        return covers, sidecars_exact, sidecars_folded, front_exact, front_folded

    def _read_cover_entry(self, cover: Path, stem: str, mtime_ns: int, *,
                          has_scraping: bool, has_poster: bool, has_face: bool,
                          has_front: bool | None) -> dict | None:
        """读取单张封面的来源判定、人脸取景与正封框；应跳过的 JavDB 印证图返回 None。"""
        if has_scraping:
            from .cover_artwork import has_javdb_source
            if has_javdb_source(cover):
                return None
        record = self._poster_record(stem + jav_poster_crop.SIDECAR_SUFFIX) if has_poster else None
        focus = self._cover_focus(stem + ".face.json") if has_face else None
        return {
            "frame": self._with_poster_layout(focus, record, cover, has_front=has_front),
            "poster": jav_poster_crop.projection(record),
            "version": f"{mtime_ns:x}",
        }

    def _scan_cover_root(self) -> dict[str, dict]:
        """按单档修改时间与大小增量扫描封面目录；目录不存在就是空索引。

        未变动且各关联文件的修改时间均已稳定超过 `SETTLE_SECONDS` 的封面直接复用单档缓存
        （含被 `has_javdb_source` 跳过的 `None`）。任一关联文件的修改时间落在 `SETTLE_SECONDS`
        窗口内时当场重读且不写入单档缓存，避免同一时钟刻度里的连续改写命中过期内容。
        """
        try:
            covers, sidecars_exact, sidecars_folded, front_exact, front_folded = self._cover_root_snapshot()
        except OSError:
            self._cover_entries = {}
            return {}
        now_ns = time.time_ns()
        settle_ns = SETTLE_SECONDS * 1_000_000_000
        previous = self._cover_entries
        next_entries: dict[str, tuple[tuple, dict | None]] = {}
        scanned: dict[str, dict] = {}
        algorithm = jav_poster_crop.ALGORITHM_VERSION
        for name, path, jpg_stamp in covers:
            base = name[:-len(".jpg")]
            key = base.casefold()
            scraping_stamp = (sidecars_exact.get(f"{base}.scraping.json")
                              or sidecars_folded.get(f"{key}.scraping.json"))
            poster_stamp = (sidecars_exact.get(f"{base}{jav_poster_crop.SIDECAR_SUFFIX}")
                            or sidecars_folded.get(f"{key}{jav_poster_crop.SIDECAR_SUFFIX}"))
            face_stamp = sidecars_exact.get(f"{base}.face.json") or sidecars_folded.get(f"{key}.face.json")
            exact_front = front_exact.get(name)
            if exact_front is not None:
                front_stamp, has_front = exact_front, True
            else:
                front_stamp = front_folded.get(name.casefold())
                has_front = None if front_stamp is not None else False
            file_stamps = (jpg_stamp, scraping_stamp, poster_stamp, face_stamp, front_stamp)
            stamp = (name, *file_stamps, algorithm)
            settling = any(file_stamp is not None and now_ns - file_stamp[0] < settle_ns
                           for file_stamp in file_stamps)
            cached = None if settling else previous.get(key)
            if cached is not None and cached[0] == stamp:
                value = cached[1]
            else:
                value = self._read_cover_entry(
                    Path(path), path[:-len(".jpg")], jpg_stamp[0],
                    has_scraping=scraping_stamp is not None,
                    has_poster=poster_stamp is not None,
                    has_face=face_stamp is not None,
                    has_front=has_front,
                )
            if settling:
                next_entries.pop(key, None)
            else:
                next_entries[key] = (stamp, value)
            if value is not None:
                scanned[key] = value
        self._cover_entries = next_entries
        return scanned

    @staticmethod
    def _cover_focus(sidecar: str) -> dict | None:
        """sidecar 里的人脸中心（整幅画面有更大的主体部位时用它）与整幅画面标记。缺少坐标时页面退回固定取景。

        两个轴都给出去：哪个轴生效由容器和图片的宽高比决定，不由这里判断。
        缺哪个键就不带哪个键，前端各自回落，不要拿另一个轴的值顶替。
        """
        try:
            with open(sidecar, encoding="utf-8") as handle:
                record = json.load(handle) or {}
                if not isinstance(record, dict):
                    return None
                face = record.get("face")
        except (OSError, ValueError):
            return None
        focus = {'layout': 'still'} if record.get('layout') == 'still' else {}
        # 整幅画面上比主脸还大的部位（`cover_artwork.face_record` 的 `subject`）：卡片按它取景。
        subject = record.get("subject")
        if focus and isinstance(subject, dict):
            face = subject
        if isinstance(face, dict):
            focus.update({axis: face[axis] for axis in ("cx", "cy") if axis in face})
        return focus or None

    @staticmethod
    def _poster_record(sidecar: str) -> dict | None:
        """正封边车原文；读不出是 None。框由 `jav_poster_crop.projection` 校验后才给页面：
        页面拿到的框必须和算它的那份代码是同一套判据。"""
        try:
            with open(sidecar, encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            return None
        return record if isinstance(record, dict) else None

    @staticmethod
    def _with_poster_layout(frame: dict | None, record: dict | None, cover: Path, *,
                            has_front: bool | None = None) -> dict | None:
        """正封边车判定的整幅画面与装好的竖版正封，并进卡片的取景提示。

        两样都是正封边车的结论：竖版图证明横图不是封套时，人脸边车不一定在（人脸模型可选），
        页面却必须知道这张不能按右缘切、大图位改用竖版正封。版本落后的边车不算数；竖版正封
        文件不在就不给，页面照旧用横图，不去取一张 404。只有记了竖版正封的才多 stat 一次。
        """
        if not isinstance(record, dict) or (
                not jav_poster_crop.is_manual(record) and record.get("version") != jav_poster_crop.ALGORITHM_VERSION):
            return frame
        extra = {}
        if record.get("layout") == "still":
            extra["layout"] = "still"
        front_present = jav_poster_crop.front_path(cover).is_file() if has_front is None else has_front
        if jav_poster_crop.front_size(record) and front_present:
            extra["front"] = True
        return {**(frame or {}), **extra} if extra else frame

    def has_cover(self, code: str | None) -> bool:
        key = normalise_code_key(code)
        # 索引的键是 casefold 过的：`is_file()` 在 Windows 与 macOS 的默认文件系统上
        # 大小写不敏感，改走索引不能顺手把这层容错丢了。
        return bool(key) and key.casefold() in self.cover_index()

    def cover_meta(self, code: str | None) -> dict | None:
        """单次查表返回封面完整元数据（`frame` / `poster` / `version`），避免逐字段多次查索引。"""
        return self._cover_entry(code)

    def cover_version(self, code: str | None) -> str:
        """这个番号封面的版本，页面拼进 `/cover` 的 `v=`；没有封面是空串。

        补高清、重探都把封面原地换成新图而地址不变，同一页里浏览器直接复用内存里那张
        旧图。判据与 `has_cover` 是同一份索引。
        """
        return (self._cover_entry(code) or {}).get("version", "")

    def logo_index(self) -> Mapping[str, str]:
        """厂牌标识目录扫一遍的索引：已装标识的 casefold(落盘名) → 版本。

        页面据此决定「输出 `<img>` 还是直接首字母垫底」。没有这份索引就只能每个厂牌
        都先发一次 `/logo`、靠 404 把图换掉：首页顶栏一次渲染 30 个厂牌里 21 个是
        404，而 404 那条响应不可缓存，每次重绘再打一遍。

        判据必须和 `PreviewService.logo` 逐字一致——同一个 `logo_key`、同样大小写不
        敏感、同样把 `.icon` / `.logo` 变体算作这个厂牌有图。松一格就是页面说有图却
        取回 404（碎图），紧一格就是明明装了却永远只显示首字母。

        键里和 `cover_index()` 一样带目录的修改时间，刚装上的标识立刻进索引；刚写过的
        目录见 `_directory_index`。
        """
        return self._directory_index("logo-index", self.logo_root, self._scan_logo_root,
                                     ttl=CACHE_TTL)

    def _scan_logo_root(self) -> Mapping[str, str]:
        """一次目录扫描收齐已装标识，并入随仓库分发的那批（ADR-0026）。

        内置那批不进这份索引的话，`/logo` 取得回图而页面判「没图」，厂牌位永远停在
        首字母——两边判据不一致的后果不是报错，是安静地少显示一批图。

        本机目录不存在时仍然保留内置那批：干净数据目录正是内置资源要顶上的场景。

        版本是这个厂牌几份变体里最新的修改时间：复核批准是原地替换，地址不带版本时同一页
        里看到的还是旧标识。内置那批随版本分发、不在本机替换，版本是空串。
        """
        keys: dict[str, str] = dict.fromkeys(
            brand_marks.installed_stems(LOGO_VARIANTS, self.marks_root), "")
        try:
            with os.scandir(self.logo_root) as entries:
                for entry in entries:
                    name = entry.name.casefold()
                    # `.ct` 边车和 SVG 原件不是 `/logo` 会取的文件，不算这个厂牌有图。
                    if not name.endswith(".img") or not entry.is_file():
                        continue
                    stem = name[:-len(".img")]
                    for variant in LOGO_VARIANTS:
                        if stem.endswith(f".{variant}"):
                            stem = stem[:-len(variant) - 1]
                            break
                    if stem:
                        mtime = entry.stat().st_mtime_ns
                        if mtime > int(keys.get(stem) or "0", 16):
                            keys[stem] = f"{mtime:x}"
        except OSError:
            return keys
        return keys

    def has_logo(self, studio: str | None) -> bool:
        """这个厂牌是否已装标识。空名字一律为假——`/logo` 也拒绝空 studio。"""
        key = logo_key(studio or "")
        return bool(key) and key.casefold() in self.logo_index()

    def logo_version(self, studio: str | None) -> str:
        """这个厂牌标识的版本，页面拼进 `/logo` 的 `v=`；没装或是内置的那批是空串。"""
        key = logo_key(studio or "")
        return self.logo_index().get(key.casefold(), "") if key else ""

    def avatar_root_index(self) -> AvatarRootIndex:
        """头像目录扫一遍的索引：已装的实体图，加已经裁好的头像。

        页面据此决定「输出 `<img>` 还是直接首字母垫底」。没有这份索引就只能无条件出图、
        靠 404 把图摘掉：一个作品详情页是 9 个这样的 404（1 个厂牌实体图、4 个人物
        实体图、4 个头像），而 `/entity-image` 和 `/avatar` 的 404 都不带缓存头，
        每次重绘再打一整轮。

        实体图和头像同处 `avatar_root`（`{kind}-{id}.img` 与 `{asset_id}.jpg`），
        所以一次 `os.scandir` 一起收；分成两个缓存键就是同一个目录连扫两遍。

        键里和 `cover_index()` 一样带目录的修改时间，刚装上的实体图立刻进索引，
        口味与复核按头像目录版本重算时拿到的也是这一份；刚写过的目录见 `_directory_index`。
        """
        return self._directory_index("avatar-root-index", self.avatar_root, self._scan_avatar_root,
                                     ttl=CACHE_TTL)

    def _scan_avatar_root(self) -> AvatarRootIndex:
        """一次目录扫描同时收齐实体图、已裁头像与 `.face.json`/`.img.provenance.json` 边车时间戳。

        实体图顺手记下修改时间：换头像是原地覆盖同一个文件，地址不带版本时，同一页里
        浏览器直接复用内存里那张旧图，不刷新就看不到新的。Windows 上 `entry.stat()`
        取自目录枚举本身，不多一次系统调用；顺带收齐 `.face.json` 与 `.img.provenance.json`
        的 `(path, mtime_ns, size, ino)`，使 `avatar_focus()` / `user_entity_image()` 在稳定
        目录上无需再逐实体做 `stat()`。
        """
        entity_images: dict[str, str] = {}
        generated: set[int] = set()
        face_files: set[str] = set()
        face_stamps: dict[str, tuple[str, int, int, int]] = {}
        provenance_stamps: dict[str, tuple[str, int, int, int]] = {}
        version = path_version(self.avatar_root)
        settling = version is None or (time.time_ns() - version < SETTLE_SECONDS * 1_000_000_000)
        try:
            with os.scandir(self.avatar_root) as entries:
                for entry in entries:
                    name = entry.name.casefold()
                    if name.endswith(".img"):
                        # `.ct`、`.provenance.json`、`.face.json` 都是边车，不是
                        # `/entity-image` 会取的文件，不算这个实体有图。
                        if entry.is_file():
                            entity_images[name[:-len(".img")]] = f"{entry.stat().st_mtime_ns:x}"
                    elif name.endswith(".face.json"):
                        if entry.is_file():
                            stem = name[:-len(".face.json")]
                            face_files.add(stem)
                            try:
                                st = entry.stat()
                                face_stamps[stem] = (entry.path, st.st_mtime_ns, st.st_size, st.st_ino)
                            except OSError:
                                pass
                    elif name.endswith(".img.provenance.json"):
                        if entry.is_file():
                            stem = name[:-len(".img.provenance.json")]
                            try:
                                st = entry.stat()
                                provenance_stamps[stem] = (entry.path, st.st_mtime_ns, st.st_size, st.st_ino)
                            except OSError:
                                pass
                    elif name.endswith(".jpg"):
                        # 头像按资产 id 落盘。生成中途的 `<id>.<格>.tmp.jpg` 不算数，
                        # 它随时会被删掉或改名。
                        stem = name[:-len(".jpg")]
                        if stem.isdigit() and entry.is_file():
                            generated.add(int(stem))
        except OSError:
            return AvatarRootIndex({}, frozenset(), frozenset(), True, _EMPTY_STAMPS, _EMPTY_STAMPS)
        return AvatarRootIndex(
            entity_images,
            frozenset(generated),
            frozenset(face_files),
            settling,
            face_stamps,
            provenance_stamps,
        )

    def avatar_entity_version(self) -> str:
        """实体图（`*.img`）与取景边车（`*.face.json`）的版本摘要。

        `avatar_root` 同时存放实体图与 `/avatar` 按需裁出的 `{asset_id}.jpg`；后者不改变
        实体图或 `has_avatar` 判定。目录未变时单次 `stat()`（或 watchdog 活跃时 0 次 stat）
        即命中缓存；目录变更后仅对 `*.img` 与 `*.face.json` 计算摘要，按需裁图不会推动结果版本。
        """
        root = self.avatar_root
        req_snap = _REVISION_SNAPSHOT.get()
        req_key = (id(self), "avatar-entity-ver", root, self.cache_generation)
        if req_snap is not None:
            dir_indexes = req_snap.get("dir_indexes")
            if dir_indexes is not None and req_key in dir_indexes:
                return dir_indexes[req_key]

        now = time.monotonic()
        cached = self._avatar_entity_sig
        watcher = self._dir_watcher
        watch_gen = watcher.generation(root) if watcher is not None else -1
        if (
            cached is not None
            and cached[0] == root
            and not cached[3]
            and watch_gen >= 0
            and cached[5] == watch_gen
            and now - cached[6] < WATCH_RECHECK_SECONDS
        ):
            if req_snap is not None:
                req_snap.setdefault("dir_indexes", {})[req_key] = cached[4]
            return cached[4]

        mtime = path_version(root)
        if mtime is None:
            return "0"
        if cached is not None and cached[0] == root and cached[1] == mtime:
            if not cached[3] or now - cached[2] < SETTLE_TTL:
                if watch_gen >= 0 and (cached[5] != watch_gen or now - cached[6] >= WATCH_RECHECK_SECONDS):
                    self._avatar_entity_sig = (root, mtime, cached[2], cached[3], cached[4], watch_gen, now)
                if req_snap is not None:
                    req_snap.setdefault("dir_indexes", {})[req_key] = cached[4]
                return cached[4]
        settling = time.time_ns() - mtime < SETTLE_SECONDS * 1_000_000_000
        entries: list[tuple[str, int, int]] = []
        try:
            with os.scandir(root) as listing:
                for entry in listing:
                    lower = entry.name.casefold()
                    if not (lower.endswith(".img") or lower.endswith(".face.json")):
                        continue
                    try:
                        if not entry.is_file():
                            continue
                        stat = entry.stat()
                    except OSError:
                        continue
                    entries.append((lower, stat.st_mtime_ns, stat.st_size))
        except OSError:
            return "0"
        if not entries:
            digest = "0"
        else:
            entries.sort()
            hasher = hashlib.blake2b(digest_size=8)
            for name, mtime_ns, size in entries:
                hasher.update(f"{name}\0{mtime_ns}\0{size}\n".encode("utf-8"))
            digest = hasher.hexdigest()
        self._avatar_entity_sig = (root, mtime, now, settling, digest, watch_gen, now)
        if req_snap is not None:
            req_snap.setdefault("dir_indexes", {})[req_key] = digest
        return digest

    def entity_image_version(self, kind: str, entity_id) -> str:
        """这个实体那张图的版本，页面拼进 `/entity-image` 的 `v=`；没有图是空串。

        单次查索引完成存在性判定与版本读取，消除原先 `has_entity_image` + `avatar_root_index` 两次查表。
        """
        if kind not in ENTITY_IMAGE_KINDS or entity_id is None:
            return ""
        try:
            key = entity_image_key(kind, entity_id)
        except (TypeError, ValueError):
            return ""
        return self.avatar_root_index().entity_images.get(key.casefold(), "")

    def has_entity_image(self, kind: str, entity_id) -> bool:
        """`/entity-image` 能不能取到这个实体的图。

        判据必须和 `PreviewService.entity_image` 逐字一致——同一份 kind 白名单、同一个
        `entity_image_key`。松一格就是页面说有图却取回 404（碎图），紧一格就是明明
        装了却永远只显示首字母。

        索引的键 casefold 过：`is_file()` 在 Windows 与 macOS 的默认文件系统上大小写
        不敏感，改走索引不能顺手把这层容错丢了。落盘名本来就全小写，这层只兜手工
        摆进去的文件。
        """
        if kind not in ENTITY_IMAGE_KINDS or entity_id is None:
            return False
        try:
            key = entity_image_key(kind, entity_id)
        except (TypeError, ValueError):
            return False
        return key.casefold() in self.avatar_root_index().entity_images

    def has_avatar(self, asset_id, snapshot_path: str | None) -> bool:
        """`/avatar` 能不能取到这个代表作的头像。

        和实体图不是一回事，判据也不能照抄：`/avatar` 是**按需生成**的，目录里没有
        那张 jpg 只说明还没人要过，不说明取不到。只要接触印相还在盘上，第一次请求
        就现裁一张出来。把「还没裁过」也判成没有，等于把点一下就有的头像永远关掉——
        真缺和没抓过是两回事。

        所以判据是「已经裁好了」或「印相还在，裁得出来」，和 `has_thumb` 同一个
        `has_snapshot`。剩下的 404 只有生成本身失败那一种（没有 ffmpeg、六格全黑），
        那要真去跑一遍 ffmpeg 才知道，预测不了；那条兜底链照旧留着兜。
        """
        try:
            key = int(asset_id)
        except (TypeError, ValueError):
            return False
        return key in self.avatar_root_index().generated or self.has_snapshot(snapshot_path)

    def cover_frame(self, code: str | None) -> dict | None:
        """封面的取景提示：人脸中心与整幅画面标记。未检出时不含人脸坐标。

        双页封套的横向锚点仍由版式决定（正封贴着右边缘，几何规则已经稳定），人脸
        锚点用于整幅画面被裁掉的那一轴，VR 与数字发行拼图携带 `layout=still` 标记。
        取不到人脸时前端退回固定取景，不影响显示。
        """
        return (self._cover_entry(code) or {}).get("frame")

    def poster_box(self, code: str | None) -> dict | None:
        """封面里正封那一块的取景框，源图像素坐标加源图尺寸。

        没算过、算法版本落后、或这个番号的封面本来就不该裁（`jav_poster_crop`
        的 `none` 一档）都返回 None，竖版位置退回整张封面。
        """
        return (self._cover_entry(code) or {}).get("poster")

    def _cover_entry(self, code: str | None) -> dict | None:
        key = normalise_code_key(code)
        return self.cover_index().get(key.casefold()) if key else None

    def avatar_focus(self, kind: str, entity_id) -> dict | None:
        """实体图的取景提示：人脸中心换算成的 object-position，加上脸框的像素尺寸。

        sidecar 由 `scripts/detect_avatar_faces.py` 离线写入，与封面取景同一
        约定；没算过、读不出或没检出都返回 None，页面维持几何居中。取值与校验在
        `avatar_face.focus_hint`，关注页的题材圆标读的是同一份判据。

        身份 id 和 `has_entity_image` 一样按不可信对待：复核队列和榜单里的行有的
        根本没有实体（扁平标签那一批，`entity_id` 是空串或 None），拿它去算落盘名
        会当场抛出来，整页跟着 500。没有身份就是没有取景。
        """
        if entity_id is None:
            return None
        try:
            key = entity_image_key(kind, entity_id)
        except (TypeError, ValueError):
            return None
        index = self.avatar_root_index()
        folded = key.casefold()
        if not index.settling:
            stamp = index.face_stamps.get(folded)
            if stamp is None:
                return None
            cache_key = stamp
            path = Path(stamp[0])
        else:
            path = self.avatar_root / f"{key}.face.json"
            try:
                st = path.stat()
            except OSError:
                return None
            cache_key = (str(path), st.st_mtime_ns, st.st_size, st.st_ino)
        with self._avatar_focus_lock:
            if cache_key in self._avatar_focus_cache:
                self._avatar_focus_cache.move_to_end(cache_key)
                cached = self._avatar_focus_cache[cache_key]
                return dict(cached) if cached is not None else None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        hint = avatar_face.focus_hint(data)
        with self._avatar_focus_lock:
            self._avatar_focus_cache[cache_key] = dict(hint) if hint is not None else None
            self._avatar_focus_cache.move_to_end(cache_key)
            while len(self._avatar_focus_cache) > 4096:
                self._avatar_focus_cache.popitem(last=False)
        return dict(hint) if hint is not None else None

    def has_fts(self) -> bool:
        if self._fts_available is None:
            with self.read_connection() as connection:
                self._fts_available = connection.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='asset_search'"
                ).fetchone() is not None
        return self._fts_available

    def user_entity_image(self, kind: str, entity_id: int) -> bool:
        key = entity_image_key(kind, entity_id)
        index = self.avatar_root_index()
        if not index.settling:
            stamp = index.provenance_stamps.get(key.casefold())
            if stamp is None:
                return False
            cache_key = stamp
            path = Path(stamp[0])
        else:
            path = self.avatar_root / f"{key}.img.provenance.json"
            try:
                st = path.stat()
            except OSError:
                return False
            cache_key = (str(path), st.st_mtime_ns, st.st_size, st.st_ino)
        with self._avatar_focus_lock:
            if cache_key in self._provenance_cache:
                self._provenance_cache.move_to_end(cache_key)
                return self._provenance_cache[cache_key]
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        selected = isinstance(record, dict) and record.get("user_selected") is True
        with self._avatar_focus_lock:
            self._provenance_cache[cache_key] = selected
            self._provenance_cache.move_to_end(cache_key)
            while len(self._provenance_cache) > 4096:
                self._provenance_cache.popitem(last=False)
        return selected
