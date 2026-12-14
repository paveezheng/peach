from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path
from .smb_media import SmbResource
from contextlib import nullcontext

from PIL import Image, ImageOps, ImageStat

try:
    import pyvips as _pyvips

    # 禁用 libvips 按路径字符串缓存解码结果，防止同名文件原地替换（换封面/换头像/重抽印相）时读到旧图；
    # Peach 已有按 `(path, mtime_ns, size, ino)` 校验的磁盘与热字节缓存。
    _pyvips.cache_set_max(0)
    # 媒体缩图已在 `MEDIA_CPU_POOL`（4-8 线程）并发执行，限制单图内部线程为 1 以避免线程超额订阅与 RSS 膨胀。
    _pyvips.concurrency_set(1)
except Exception:  # noqa: BLE001 - 未安装 libvips 或平台不兼容时自动回退 Pillow
    _pyvips = None

_PIL_IMAGE_SAVE = Image.Image.save


def _is_svg_file(source: Path) -> bool:
    """快速识别矢量 SVG：SVG 必须保持原样不光栅化，直接回退原件。"""
    try:
        with source.open("rb") as handle:
            head = handle.read(512).lstrip()
    except OSError:
        return False
    return head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head)


def _vips_save_thumbnail(
    source: Path,
    temporary: Path,
    *,
    width: int,
    height: int,
    webp: bool,
    quality: int,
) -> bool:
    """使用 libvips streaming shrink-on-load（GIL-free C/SIMD，原生 EXIF 旋转，只缩不放）生成缩略图。"""
    if _pyvips is None or isinstance(source, SmbResource) or Image.Image.save is not _PIL_IMAGE_SAVE:
        return False
    if _is_svg_file(source):
        raise ValueError("vector image not rasterized")
    try:
        thumb = _pyvips.Image.thumbnail(
            os.fspath(source),
            int(width),
            height=int(height),
            size=_pyvips.Size.DOWN,
        )
        if webp:
            if thumb.bands == 2 or thumb.bands > 4:
                thumb = thumb.colourspace("srgb")
            thumb.webpsave(os.fspath(temporary), Q=int(quality), effort=2)
        else:
            if thumb.hasalpha():
                thumb = thumb.flatten(background=[255, 255, 255])
            if thumb.bands not in (1, 3):
                thumb = thumb.colourspace("srgb")
            thumb.jpegsave(os.fspath(temporary), Q=int(quality), optimize_coding=True)
        return True
    except Exception:  # noqa: BLE001 - 不支持的编码或坏文件交由 Pillow 兜底与报错
        return False

from . import brand_marks, artifact_rules, upgrade_rules
from .ffmpeg import FFmpegResolver
from .fsutil import atomic_path
from .media import normalized_path
from .media_executors import HOT_MEDIA_CACHE, media_cpu_pool, stat_token
from .metadata import RelayableError
from .repository import LedgerRepository

#: 本模块抛出的原因：名字 → `/api/poster` 的 `reason` 协议值。前端 `artwork-gap.tsx` 按 code
#: （`reason_code`）认；协议值留给还按原值认的旧页面。文字在 `server.json` 的 `errors.previews.<名字>`。
REASONS = {
    "snapshotUnavailable": "snapshot unavailable",
    "snapshotChanged": "snapshot changed during preview generation",
    "avatarFailed": "avatar generation failed",
    "snapshotTooDark": "snapshot is too dark",
    "avatarSnapshotChanged": "snapshot changed during avatar generation",
    "emptyStudio": "empty studio",
    "logoUnavailable": "logo unavailable",
    "invalidEntityKind": "invalid entity kind",
    "entityImageUnavailable": "entity image unavailable",
    "ffmpegUnavailable": "ffmpeg unavailable",
    "ffmpegFailed": "ffmpeg generation failed",
    "photoChanged": "photo changed during thumbnail generation",
    "photoThumbnailFailed": "photo thumbnail failed",
}
_PREFIX = "errors.previews."


class PreviewUnavailable(RelayableError, RuntimeError):
    """预览图、头像或厂牌图生成不了；给人看的那句是 `errors.previews.*`（别处抛的另有 code）。"""

    @property
    def reason(self) -> str:
        """`/api/poster` 回给页面的原因协议值；不是本模块那几种原因时是空串。"""
        return REASONS.get(self.code.removeprefix(_PREFIX), "") if self.code.startswith(_PREFIX) else ""


def _unavailable(name: str) -> PreviewUnavailable:
    return PreviewUnavailable(_PREFIX + name)


#: 厂牌标识的变体后缀。取图、可用性判定、落盘三处必须认同一套后缀，否则会出现
#: 「只装了 `<key>.icon.img` 却被判成没有图」这种两边打架的结果。
LOGO_VARIANTS = ("icon", "logo")

#: 大位要的不是某个后缀，而是「这个厂牌手上最清晰的那份」，所以 `large` 是语义变体，
#: 不落盘。本库实测：`icon` 与 `logo` 只差分辨率不差形状（宽高相等，唯一的横向字标是
#: 几张 SVG），而 Prestige 的 `icon` 只有 42 px、MOODYZ 与 Wanz Factory 的只有 64 px，
#: 摆进 180 px 的索引大格就是一团糊；同时它们的裸文件分别有 632 / 403 / 238 px。
#: 按后缀选等于按名字猜清晰度，所以这里按文件本身的像素量选。
LOGO_LARGEST = "large"

#: 索引页的圆框要的是方标，可方标太小时圆里只剩一枚邮票：Prestige 的 `icon` 42 px，
#: 按原尺寸摆在 140 px 的圆里，四周全是空的。`ring` 也是语义变体：方标短边够
#: `RING_MIN_EDGE` 就用它，不够就退到 `large`。门槛取 128：圆框在 1x 屏上约 140 px，
#: 128 以上按原尺寸摆也填得满大半个圆，再小就是那枚邮票。
LOGO_RING = "ring"
RING_MIN_EDGE = 128


def logo_key(studio: str) -> str:
    r"""厂牌标识的落盘名。

    `/logo` 取图、复核批准落地（`web_review._install_studio_logo`）和「这个厂牌有没
    有图」的可用性判定都按这个名字找文件，所以规则只能有一份。各写一遍正则的代价是
    任何一处收窄字符集或改长度上限，都会变成「装上了却取不到」或「说有图但回 404」。

    假名和汉字原样留在名字里。只留 ASCII 的话，非 ASCII 的每个字符都换成一个下划线，
    落盘名就只剩「几个字」这一个信息：129 个厂牌里 `プレステージ` 和 `ムーディーズ`
    都是 `______`，`シロウトTV` 和 `ラグジュTV` 都是 `____TV`，一共 12 组撞在一起。
    撞了不报错，后装的那张直接盖掉先装的，页面上就是 PRESTIGE 的位置挂着 MOODYZ 的牌子。
    `\w` 之外的标点仍然归一成下划线，长度上限不变。
    """
    return re.sub(r"[^\w-]", "_", studio, flags=re.UNICODE)[:60]


def relink_logo_files(old_name: str, new_name: str, logo_root: Path
                      ) -> tuple[list[str], list[str]]:
    """厂牌规范名换了之后，把旧名下的标识文件挪到新名下，返回（挪了的, 留在原地的）。

    标识按 `logo_key(canonical_name)` 落盘，账本里名字一换，旧文件就没人认领了。
    只补新名下缺的变体，已有的一个字节都不动；挪不动的留在原地并列出来：孤儿文件
    不会被读到，删它需要单独的授权。`.ct`、`.provenance.json` 这些边车跟着图走：
    丢了 `.ct`，`/logo` 只能按 ico 回 Content-Type。
    """
    old, new = logo_key(old_name), logo_key(new_name)
    moved: list[str] = []
    left: list[str] = []
    if old == new:
        return moved, left
    for suffix in (*(f".{variant}.img" for variant in LOGO_VARIANTS), ".img"):
        source, target = logo_root / f"{old}{suffix}", logo_root / f"{new}{suffix}"
        if not source.is_file():
            continue
        if target.exists():
            left.append(source.name)
            continue
        source.replace(target)
        moved.append(f"{source.name} -> {target.name}")
        for sidecar in logo_root.glob(f"{old}{suffix}.*"):
            companion = logo_root / f"{new}{suffix}{sidecar.name[len(source.name):]}"
            if not companion.exists():
                sidecar.replace(companion)
    return moved, left


#: `/entity-image` 认得的实体种类。取图和可用性判定必须认同一份清单：这边多认一种，
#: 页面就会为一个必然 404 的地址出 `<img>`；少认一种，装好的图从此不显示。
ENTITY_IMAGE_KINDS = ("performer", "studio", "creator", "series", "agency")


def entity_image_key(kind: str, entity_id: int) -> str:
    """实体图的落盘名。

    和 `logo_key` 同一个道理：`/entity-image` 取图、复核批准落地
    （`web_review._install_performer_avatar`）和「这个实体有没有图」的可用性判定
    都按这个名字找文件，规则只能有一份。kind 也是名字的一部分——creator 实体写成
    `performer-<id>.img` 是永远读不到的。
    """
    return f"{kind}-{int(entity_id)}"


#: 预览生成的分片锁。一把模块级全局锁会让任何一个资产生成海报时，其他资产的
#: 头像和海报全得排队，而 `avatar()` 持锁要连跑 6 次 ffmpeg（每次 20 秒上限），
#: 最坏能把所有预览堵上两分钟。
#:
#: 分片而不是 per-asset 字典：字典要么只增不减（8 万个资产各留一把锁，永远不回收），
#: 要么就得处理「删锁时还有人在等」的竞态。分片是固定内存、零清理，代价只是偶尔
#: 两个不相干的目标撞进同一把锁——那只是少一次并行，不影响正确性。
_LOCK_STRIPES = 16
_GENERATE_LOCKS = tuple(threading.Lock() for _ in range(_LOCK_STRIPES))


def _generate_lock(destination: Path) -> threading.Lock:
    """按目标文件取锁：同一个目标一定拿同一把，不同目标大概率并行。

    同一目标同一把锁，锁内再判一次文件是否已存在：两个线程同时请求同一张图时，
    第二个直接返回第一个的结果，而不是再跑一遍 FFmpeg。落盘本身的安全由
    `fsutil.atomic_path` 负责，这把锁省的是重复的转码开销。
    """
    return _GENERATE_LOCKS[hash(str(destination)) % _LOCK_STRIPES]


class PreviewService:
    def __init__(self, repository: LedgerRepository, resolver: FFmpegResolver,
                 snapshot_root: Path, poster_root: Path, avatar_root: Path, logo_root: Path,
                 marks_root: Path | None = None):
        self.repository = repository
        self.resolver = resolver
        self.snapshot_root = snapshot_root.resolve()
        self.poster_root = poster_root.resolve()
        self.avatar_root = avatar_root.resolve()
        self.logo_root = logo_root.resolve()
        #: 随仓库分发的标识目录（ADR-0026）。按实例配置而不是读模块常量：常量会让
        #: 每个用临时 `logo_root` 造「这个厂牌没有图」的测试都撞上真实仓库里那 198 个，
        #: 而失败形态是「明明没装却说有」——测不出的那天就是它在生产上说反话的那天。
        self.marks_root = (brand_marks.STUDIOS_DIR if marks_root is None
                           else marks_root.resolve())
        #: 标识清晰度按 (路径, mtime, 字节数) 记住，换了文件自然算新键。大位每格一次
        #: 请求，不缓存就是一屏一百多次开图读头。
        self._logo_sharpness: dict[tuple[str, int, int], tuple[int, int]] = {}
        self._logo_dir_lock = threading.Lock()
        self._logo_dir_cache: tuple[int, dict[str, Path]] | None = None
        self._logo_ct_cache: dict[tuple[str, int, int, int], str] = {}

    @staticmethod
    def _crop_poster_pillow(source: Path, col: int, row: int, temporary: Path) -> None:
        """进程内裁切九宫格单格（优先 libvips streaming，回退 Pillow）：精确对齐 FFmpeg 裁切与缩放。"""
        if _pyvips is not None and not isinstance(source, SmbResource) and Image.Image.save is _PIL_IMAGE_SAVE:
            try:
                image = _pyvips.Image.new_from_file(os.fspath(source), access="sequential")
                cw, ch = image.width // 3, image.height // 3
                if cw <= 0 or ch <= 0:
                    raise _unavailable("ffmpegFailed")
                cell_img = image.crop(cw * col, ch * row, cw, ch)
                if cw > 640:
                    target_h = max(2, int(round(ch * 640 / cw)) & ~1)
                    cell_img = cell_img.thumbnail_image(640, height=target_h, size=_pyvips.Size.FORCE)
                if cell_img.hasalpha():
                    cell_img = cell_img.flatten(background=[255, 255, 255])
                cell_img.jpegsave(os.fspath(temporary), Q=88, optimize_coding=True)
                return
            except PreviewUnavailable:
                raise
            except Exception:  # noqa: BLE001 - 自动回退 Pillow
                pass
        try:
            with (source.open() if isinstance(source, SmbResource) else nullcontext(source)) as readable, Image.open(readable) as opened:
                iw, ih = opened.size
                cw, ch = iw // 3, ih // 3
                if cw <= 0 or ch <= 0:
                    raise _unavailable("ffmpegFailed")
                x0, y0 = cw * col, ch * row
                cell_img = opened.crop((x0, y0, x0 + cw, y0 + ch))
                if cell_img.mode not in {"RGB", "L"}:
                    cell_img = cell_img.convert("RGB")
                if cw > 640:
                    target_h = max(2, int(round(ch * 640 / cw)) & ~1)
                    cell_img = cell_img.resize((640, target_h), Image.Resampling.LANCZOS)
                cell_img.save(temporary, "JPEG", quality=88, optimize=True)
        except PreviewUnavailable:
            raise
        except (OSError, ValueError, Image.DecompressionBombError, Image.UnidentifiedImageError) as exc:
            raise _unavailable("ffmpegFailed") from exc

    @staticmethod
    def _crop_avatar_pillow(source: Path, temporary: Path) -> None:
        """进程内单次解码选亮格并裁 160×160（优先 libvips `colourspace('b-w').avg()`，回退 Pillow）。"""
        if _pyvips is not None and not isinstance(source, SmbResource) and Image.Image.save is _PIL_IMAGE_SAVE:
            try:
                opened = _pyvips.Image.new_from_file(os.fspath(source))
                cw, ch = opened.width // 3, opened.height // 3
                if cw <= 0 or ch <= 0:
                    raise _unavailable("avatarFailed")
                best_img = None
                best_brightness = -1.0
                for col, row in ((1, 1), (0, 0), (1, 2), (2, 0), (0, 2), (2, 2)):
                    cropped = opened.crop(cw * col, ch * row, cw, ch)
                    fitted = cropped.thumbnail_image(160, height=160, crop=_pyvips.Interesting.CENTRE)
                    brightness = float(fitted.colourspace("b-w").avg())
                    if brightness > best_brightness:
                        best_img = fitted
                        best_brightness = brightness
                    if brightness >= 60:
                        break
                if best_img is None:
                    raise _unavailable("avatarFailed")
                if best_brightness < 12:
                    raise _unavailable("snapshotTooDark")
                if best_img.hasalpha():
                    best_img = best_img.flatten(background=[255, 255, 255])
                best_img.jpegsave(os.fspath(temporary), Q=88, optimize_coding=True)
                return
            except PreviewUnavailable:
                raise
            except Exception:  # noqa: BLE001 - 自动回退 Pillow
                pass
        try:
            with (source.open() if isinstance(source, SmbResource) else nullcontext(source)) as readable, Image.open(readable) as opened:
                opened.load()
                iw, ih = opened.size
                cw, ch = iw // 3, ih // 3
                if cw <= 0 or ch <= 0:
                    raise _unavailable("avatarFailed")
                best_img: Image.Image | None = None
                best_brightness = -1.0
                for col, row in ((1, 1), (0, 0), (1, 2), (2, 0), (0, 2), (2, 2)):
                    x0, y0 = cw * col, ch * row
                    cropped = opened.crop((x0, y0, x0 + cw, y0 + ch))
                    if cropped.mode != "RGB":
                        cropped = cropped.convert("RGB")
                    fitted = ImageOps.fit(cropped, (160, 160), method=Image.Resampling.LANCZOS)
                    brightness = float(ImageStat.Stat(fitted.convert("L")).mean[0])
                    if brightness > best_brightness:
                        best_img = fitted
                        best_brightness = brightness
                    if brightness >= 60:
                        break
                if best_img is None:
                    raise _unavailable("avatarFailed")
                if best_brightness < 12:
                    raise _unavailable("snapshotTooDark")
                best_img.save(temporary, "JPEG", quality=88, optimize=True)
        except PreviewUnavailable:
            raise
        except (OSError, ValueError, Image.DecompressionBombError, Image.UnidentifiedImageError) as exc:
            raise _unavailable("avatarFailed") from exc

    def poster(self, asset_id: int, cell: int = 4) -> Path:
        cell = max(0, min(8, cell))
        destination = self.poster_root / f"{asset_id}_{cell}.jpg"
        if (artifact_rules.current(destination, upgrade_rules.LOCAL_POSTERS, source_required=True)
                and self.repository.media_asset(asset_id) is not None):
            return destination
        source = self._snapshot(asset_id)
        if artifact_rules.current(destination, source=source):
            return destination
        col, row = cell % 3, cell // 3
        self.poster_root.mkdir(parents=True, exist_ok=True)
        with _generate_lock(destination):
            source = self._snapshot(asset_id)
            if artifact_rules.current(destination, source=source):
                return destination
            stamp = artifact_rules.fingerprint(source)
            with atomic_path(destination) as temporary:
                self._crop_poster_pillow(source, col, row, temporary)
                if stamp != artifact_rules.fingerprint(source):
                    raise _unavailable('snapshotChanged')
            if not artifact_rules.remember(destination, source=source, source_fingerprint=stamp):
                raise _unavailable('snapshotChanged')
            HOT_MEDIA_CACHE.invalidate_path(destination)
        return destination

    def avatar(self, asset_id: int) -> Path:
        destination = self.avatar_root / f"{asset_id}.jpg"
        try:
            source = self._snapshot(asset_id)
        except PreviewUnavailable:
            # 独立保留且没有生成签名的头像不依赖九宫格。
            if destination.is_file() and not Path(str(destination) + '.rule').exists():
                return destination
            raise
        if artifact_rules.current(destination, source=source):
            return destination
        self.avatar_root.mkdir(parents=True, exist_ok=True)
        with _generate_lock(destination):
            source = self._snapshot(asset_id)
            if artifact_rules.current(destination, source=source):
                return destination
            stamp = artifact_rules.fingerprint(source)
            with atomic_path(destination) as temporary:
                self._crop_avatar_pillow(source, temporary)
                if stamp != artifact_rules.fingerprint(source):
                    raise _unavailable('avatarSnapshotChanged')
            if not artifact_rules.remember(destination, source=source, source_fingerprint=stamp):
                raise _unavailable('avatarSnapshotChanged')
            HOT_MEDIA_CACHE.invalidate_path(destination)
        return destination

    def _logo_listing(self) -> dict[str, Path]:
        """按 `logo_root` 目录 `mtime_ns` 缓存文件名映射，避免每次 `/logo` 重扫目录。"""
        try:
            mtime_ns = self.logo_root.stat().st_mtime_ns
        except OSError:
            return {}
        with self._logo_dir_lock:
            cached = self._logo_dir_cache
            if cached is not None and cached[0] == mtime_ns:
                return cached[1]
        found: dict[str, Path] = {}
        try:
            with os.scandir(self.logo_root) as entries:
                for entry in entries:
                    if entry.is_file():
                        found.setdefault(entry.name.lower(), Path(entry.path))
        except OSError:
            return {}
        with self._logo_dir_lock:
            self._logo_dir_cache = (mtime_ns, found)
        return found

    def logo(self, studio: str, variant: str = "") -> tuple[Path, str]:
        """厂牌标识；`variant` 只在这个厂牌真的存了两份时才分岔。

        小地方（筛选片、卡片、来源角标）要的是方形小标 `icon`。大位（索引页的厂牌大格、
        厂牌资料页那个 160px 的位置）要 `large`：按文件的像素量在这个厂牌的所有份里挑
        最清晰的一张，见 `LOGO_LARGEST`。索引页的圆框要 `ring`，见 `LOGO_RING`。但绝大多数
        厂牌只有一份图：任何变体都回落到 `<safe>.img`，任何位置都照旧显示它。变体文件是
        `<safe>.icon.img` / `<safe>.logo.img`，没有它们时行为和加这个参数之前一模一样。
        """
        safe = logo_key(studio)
        if not safe:
            raise _unavailable("emptyStudio")
        listing = self._logo_listing()
        if variant == LOGO_RING:
            variant = self._ring_variant(listing, safe)
        if variant == LOGO_LARGEST:
            best = self._largest_logo(listing, safe)
            return best, self._logo_content_type(best)
        names = [f"{safe}.img"]
        if variant in LOGO_VARIANTS:
            # 认不出的 variant 不报错，按没传处理：页面可能是缓存下来的旧版本，
            # 为一个拼错的参数把图变成 404 只会让厂牌页平白缺图。
            names.insert(0, f"{safe}.{variant}.img")
        for name in names:
            path = self._logo_file(listing, name)
            if path is not None:
                return path, self._logo_content_type(path)
        raise _unavailable("logoUnavailable")

    def _largest_logo(self, listing: dict[str, Path], safe: str) -> Path:
        """这个厂牌手上最清晰的那份（`LOGO_LARGEST`）。

        顺序即同分时的偏好：字标、方标、裸文件。`max` 取第一个最大值，所以三份一样
        清晰时拿到的仍是最贴合大位的那份。
        """
        names = (f"{safe}.logo.img", f"{safe}.icon.img", f"{safe}.img")
        found = [path for path in (self._logo_file(listing, name) for name in names) if path]
        if not found:
            raise _unavailable("logoUnavailable")
        return max(found, key=self._logo_clarity)

    def _ring_variant(self, listing: dict[str, Path], safe: str) -> str:
        """圆框该取哪一份：方标够大取方标，不够或没有方标就取最清晰的那份。

        装进来的方标都烤成了方图（`images.bake_square`），面积开方就是边长。
        """
        icon = self._logo_file(listing, f"{safe}.icon.img")
        vector, area = self._logo_clarity(icon) if icon else (0, 0)
        return "icon" if vector or area >= RING_MIN_EDGE ** 2 else LOGO_LARGEST

    def _logo_file(self, listing: dict[str, Path] | list[Path], name: str) -> Path | None:
        """叫这个名字的标识；本机缓存找不到才回落到随仓库分发的那份（ADR-0026）。

        顺序不能颠倒：本机这份是用户自己重探或复核批准装下的，比发行版里的新。内置
        优先的话，每次发版都会把用户的批准结果盖回去。

        大小写不敏感，取不到返回 None。
        """
        direct = self.logo_root / name
        if direct.is_file():
            return direct
        lower = name.lower()
        if isinstance(listing, dict):
            candidate = listing.get(lower)
            if candidate is not None and candidate.is_file():
                return candidate
        else:
            for path in listing:
                if path.name.lower() == lower and path.is_file():
                    return path
        # 内置资源带真实扩展名（`Attackers.png`），缓存名是 `Attackers.img`，所以按主名找。
        stem = name[:-len(".img")] if name.endswith(".img") else name
        return brand_marks.find(stem, self.marks_root)

    def _logo_content_type(self, path: Path) -> str:
        """落盘时记在 `.ct` 边车里的类型；没有边车按 ico 处理，和加边车之前一致。"""
        sidecar = Path(str(path) + ".ct")
        try:
            st = sidecar.stat()
        except OSError:
            st = None
        if st is not None:
            key = (str(sidecar), st.st_mtime_ns, st.st_size, st.st_ino)
            detected = self._logo_ct_cache.get(key)
            if detected is None:
                try:
                    detected = sidecar.read_text(encoding="utf-8").strip().split(";")[0]
                except OSError:
                    detected = ""
                if len(self._logo_ct_cache) >= 512:
                    self._logo_ct_cache.clear()
                self._logo_ct_cache[key] = detected
            if detected:
                return detected
        # 内置资源不带 `.ct`：扩展名是落盘时按字节嗅探定的，反查得到的类型和字节一致。
        if path.suffix.lower() in brand_marks.CONTENT_TYPES:
            return brand_marks.content_type(path)
        return "image/x-icon"

    def _logo_clarity(self, path: Path) -> tuple[int, int]:
        """(是否矢量, 像素量)。矢量放多大都清晰，排在所有位图前面。

        读不出尺寸的位图记 0：那是 Pillow 不认的格式或坏文件，不能因为「面积未知」
        就把它排到真能量出 600 px 的那张前面。全都读不出时仍会出图——浏览器认得的
        格式比 Pillow 多，这一步只排序，不做可用性判定。
        """
        try:
            stat = path.stat()
        except OSError:
            return (0, 0)
        key = (str(path).casefold(), stat.st_mtime_ns, stat.st_size)
        measured = self._logo_sharpness.get(key)
        if measured is None:
            measured = self._measure_logo(path)
            self._logo_sharpness[key] = measured
        return measured

    def _measure_logo(self, path: Path) -> tuple[int, int]:
        if self._logo_content_type(path).startswith("image/svg"):
            return (1, 0)
        try:
            with Image.open(path) as image:
                width, height = image.size
        except Exception:
            return (0, 0)
        return (0, width * height)

    def entity_image(self, kind: str, entity_id: int) -> tuple[Path, str]:
        """返回已缓存的高清实体图；抓取与版权溯源由离线导入任务负责。"""
        if kind not in ENTITY_IMAGE_KINDS:
            raise _unavailable("invalidEntityKind")
        path = self.avatar_root / f"{entity_image_key(kind, entity_id)}.img"
        if not path.is_file():
            raise _unavailable("entityImageUnavailable")
        content_type = "image/jpeg"
        sidecar = Path(str(path) + ".ct")
        try:
            st = sidecar.stat()
        except OSError:
            st = None
        if st is not None:
            key = (str(sidecar), st.st_mtime_ns, st.st_size, st.st_ino)
            detected = self._logo_ct_cache.get(key)
            if detected is None:
                try:
                    detected = sidecar.read_text(encoding="utf-8").strip().split(";")[0]
                except OSError:
                    detected = ""
                if len(self._logo_ct_cache) >= 512:
                    self._logo_ct_cache.clear()
                self._logo_ct_cache[key] = detected
            content_type = detected or content_type
        return path, content_type

    def _snapshot(self, asset_id: int) -> Path:
        asset = self.repository.media_asset(asset_id)
        if asset is None or not asset.snapshot_path:
            raise _unavailable("snapshotUnavailable")
        path = normalized_path(asset.snapshot_path)
        if not (path == self.snapshot_root or self.snapshot_root in path.parents) or not path.is_file():
            raise _unavailable("snapshotUnavailable")
        return path

    def _ffmpeg(self) -> Path:
        choice = self.resolver.ffmpeg()
        if choice is None:
            raise _unavailable("ffmpegUnavailable")
        return choice.path

    @staticmethod
    def _run(command: list[str]) -> None:
        try:
            result = subprocess.run(command, capture_output=True, timeout=30, check=False,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except (OSError, subprocess.TimeoutExpired) as exc:
            from .error_reporting import subprocess_failure
            subprocess_failure('preview', tool=command[0], error=exc, timeout_seconds=30)
            Path(command[-1]).unlink(missing_ok=True)
            raise _unavailable("ffmpegFailed") from exc
        if result.returncode != 0 or not Path(command[-1]).is_file():
            from .error_reporting import subprocess_failure
            subprocess_failure('preview', tool=command[0], returncode=result.returncode,
                               stderr=result.stderr, reason='generation_failed')
            Path(command[-1]).unlink(missing_ok=True)
            raise _unavailable("ffmpegFailed")


#: 图片墙一列大约 300 CSS px，二倍屏取 640 够用；再大只是白付云盘流量。
PHOTO_THUMB_WIDTH = 640
#: 图片墙缩略图核对过源文件之后，这么久之内命中不再回源（`PhotoThumbnailService.cached`）。
#: 原图在网盘上原地被替换时，缩略图最多晚这么久跟上。
PHOTO_SOURCE_RECHECK = 600.0
#: 记住「已核对」的资产条数上限。
PHOTO_VERIFIED_LIMIT = 4096
#: 当场缩一张图最多等这么久：要从网盘读整张原图，比单次 stat 的期限宽。
PHOTO_THUMBNAIL_TIMEOUT = 30.0


class PhotoThumbnailService:
    """图片资产的缓存缩略图。

    图片和视频不一样：视频有接触印相可裁，图片只能读原图。云盘一张原图动辄几 MB，
    图片墙一屏就是几十张，所以每张只回源一次、缩好存下来，之后都读本地缓存。
    授权由调用方的 MediaEngine 负责，这里只认已解析好的源文件路径。
    """

    def __init__(self, root: Path, width: int = PHOTO_THUMB_WIDTH, *, clock=time.monotonic):
        self.root = root.resolve()
        self.width = width
        self.clock = clock
        #: 资产 → (核对过源文件的时刻, 缩略图与签名两份文件的本地代际)，见 `cached`。
        self._verified: OrderedDict[int, tuple[float, tuple]] = OrderedDict()
        self._verified_lock = threading.Lock()

    def _local_state(self, destination: Path) -> tuple | None:
        try:
            return (artifact_rules.fingerprint(destination),
                    artifact_rules.fingerprint(Path(str(destination) + '.rule')))
        except OSError:
            return None

    def _target(self, asset_id: int, *, webp: bool = False) -> Path:
        return self.root / f"{asset_id}.{'webp' if webp else 'jpg'}"

    def _remember_verified(self, asset_id: int, destination: Path, *, webp: bool = False) -> None:
        state = self._local_state(destination)
        if state is None:
            return
        cache_key = (asset_id, webp) if webp else asset_id
        with self._verified_lock:
            self._verified[cache_key] = (self.clock(), state)
            self._verified.move_to_end(cache_key)
            while len(self._verified) > PHOTO_VERIFIED_LIMIT:
                self._verified.popitem(last=False)

    def cached(self, asset_id: int, *, offline: bool = False, webp: bool = False) -> Path | None:
        """已经缩好的那一份，没有就是 None。

        以签名记录的本地源路径复验文件代际，不读取图像正文。
        SMB 源需要调用方解析资源后，再由 `thumbnail` 核对来源。

        核对过源文件之后 `PHOTO_SOURCE_RECHECK` 秒内，缩略图与签名两份本地文件没变就直接命中，
        不再回源：图片墙一屏几十张，每张都 stat 一次网盘原图就是几十趟网络往返。
        """
        destination = self._target(asset_id, webp=webp)
        cache_key = (asset_id, webp) if webp else asset_id
        with self._verified_lock:
            seen = self._verified.get(cache_key)
        if (seen is not None and self.clock() - seen[0] < PHOTO_SOURCE_RECHECK
                and self._local_state(destination) == seen[1]):
            return destination
        if not artifact_rules.current(destination, source_required=True,
                                      allow_unavailable_source=True, check_source=not offline):
            return None
        if not offline:
            self._remember_verified(asset_id, destination, webp=webp)
        return destination

    def thumbnail(self, asset_id: int, source: Path, *, webp: bool = False) -> Path:
        """缩好的那一份，没有就当场缩。读原图带期限：网盘答不上时报取不到，不挂住图片墙的请求。

        期限按「生成缩略图」单独分组，一张大图读得慢只拖住同一挂载上的其它缩图，不连带播放。
        """
        from . import media_io
        try:
            destination = media_io.bounded(("photo-thumbnail", media_io.mount_key(source)),
                                           self._thumbnail, asset_id, source, webp,
                                           timeout=PHOTO_THUMBNAIL_TIMEOUT)
        except TimeoutError as exc:
            raise _unavailable("photoThumbnailFailed") from exc
        self._remember_verified(asset_id, destination, webp=webp)
        return destination

    def _thumbnail(self, asset_id: int, source: Path, webp: bool = False) -> Path:
        destination = self._target(asset_id, webp=webp)
        if artifact_rules.current(destination, source=source):
            return destination
        self.root.mkdir(parents=True, exist_ok=True)
        with _generate_lock(destination):
            if artifact_rules.current(destination, source=source):
                return destination
            try:
                stamp = artifact_rules.fingerprint(source)
                with atomic_path(destination) as temporary:
                    if not _vips_save_thumbnail(
                        source, temporary, width=self.width, height=self.width * 8, webp=webp, quality=82,
                    ):
                        with (source.open() if isinstance(source, SmbResource) else nullcontext(source)) as readable, Image.open(readable) as opened:
                            _draft_jpeg(opened, self.width)
                            image = ImageOps.exif_transpose(opened)
                            if image.mode not in {"RGB", "L"}:
                                image = image.convert("RGB")
                            image.thumbnail((self.width, self.width * 8), Image.LANCZOS)
                            if webp:
                                image.save(temporary, "WEBP", quality=82, method=2)
                            else:
                                image.save(temporary, "JPEG", quality=82, optimize=True)
                    if stamp != artifact_rules.fingerprint(source):
                        raise _unavailable('photoChanged')
                if not artifact_rules.remember(destination, source=source, source_fingerprint=stamp):
                    raise _unavailable('photoChanged')
                HOT_MEDIA_CACHE.invalidate_path(destination)
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise _unavailable("photoThumbnailFailed") from exc
        return destination


#: 索引页那一格的长边上限。大图版式一列 150–250 CSS px、竖幅 3:4，二倍屏最多要
#: 500×666 设备像素，640 盖得住；实体图本身中位 600×783，这一档对多数图只是重编码。
#: 只留一档：换版式不重拼列表，两档会让圆框和竖幅各取一张，同一个人下载两次。
ENTITY_THUMB_EDGE = 640

#: 派生图的格式与画质。索引页一屏 120 格，实测 182 张抽样：原件均 159 KB，
#: 这一档均 26.7 KB，一屏从 18.7 MB 降到 3.1 MB。
ENTITY_THUMB_FORMAT = "WEBP"
ENTITY_THUMB_TYPE = "image/webp"
ENTITY_THUMB_QUALITY = 80


def entity_thumb_root(avatar_root: Path) -> Path:
    """实体图派生件的目录：实体图旁边那一个。

    跟着 `avatar_root` 走而不是各自读配置常量，是为了让「换了实体图目录」这一个动作
    把派生件一起带走。临时目录里的测试和演示 Peach 数据目录都靠这一条：接线时各写各的默认值，
    有一处忘了改就会把派生件写进本机真实的 generated 树。
    """
    return avatar_root.parent / "avatar-thumbs"


#: 卡片网格那一档封面的长边上限。封面按正封取景，图宽约是卡宽的两倍：桌面一列
#: 200–250 CSS px，二倍屏要 800–1000 设备像素，1600 盖得住，也仍比馆里普通封面的
#: 1024 宽。高清封面原件 3762×2535、单张 8–10 MB，解码一张就是 38 MB：一页几十张
#: 挤爆解码缓存，来回滚动时滚走的被清掉、滚回来现解，那一段就是空白。这一档实测
#: 一张 429 KB、解码约 7 MB，首次现缩约 0.35 秒。这一档只在它的像素铺满屏幕还有富余时
#: 才被留用（页面按实际显示尺寸决定要不要换回原件），画质取 90 而不是实体图的 80。
#: 原件不另转 WebP：原尺寸那一份能小到六分之一，解码却慢 2.5 倍，滚回来等的正是解码。
COVER_THUMB_EDGE = 1600
COVER_THUMB_QUALITY = 90

#: 卡片网格的起始档（`/cover?thumb=2`）。首页、资料页与 JAV 页的卡片实测在 1440 宽桌面上
#: 铺开 168–360 CSS px（大图版式的整张封套按两倍卡宽摆，正封那半露在卡里），一倍屏要不到
#: 400 设备像素，800 盖得住。这一档实测均 100 KB、上一档均 319 KB（同一组 24 张抽样）。
#: 页面量过显示尺寸不够清楚就往上换：这一档 → 1600 那一档 → 原件（`framing.ts` 的
#: `upgradeCover`），所以这里只管常见的小格，不为大位留余量。和上一档同一个目录、
#: 按长边分文件名（`DerivedImageService.path_for`），按需生成，不批量预生成。
COVER_SMALL_THUMB_EDGE = 800
COVER_SMALL_THUMB_QUALITY = 85


def cover_thumb_root(cover_root: Path) -> Path:
    """封面派生件的目录：封面目录旁边那一个，理由同 `entity_thumb_root`。

    不放进封面目录本身：`web_state.cover_index` 逐次扫它来判「这个番号有没有封面」。
    """
    return cover_root.parent / "cover-thumbs"


def _draft_jpeg(opened: Image.Image, target_edge: int) -> None:
    """EXIF 安全的 libjpeg IDCT 预缩解码：按长边保留至少 1.15x 过采样后再交给 Lanczos。"""
    if opened.format != "JPEG":
        return
    iw, ih = opened.size
    longest = max(iw, ih)
    if longest <= target_edge * 2:
        return
    scale = (target_edge * 1.15) / longest
    try:
        opened.draft("RGB", (max(1, int(iw * scale)), max(1, int(ih * scale))))
    except (OSError, ValueError):
        pass


def prewarm_cover_thumb(cover_root: Path, key: str, source: Path, *, async_pool: bool = False) -> None:
    """封面落盘后预热 800px 卡片起始档（thumb=2），请求到达前即已落盘。

    默认在 pyvips 8 ms 内同步落盘，避免与临时目录清理竞态；`async_pool=True` 时可投递到媒体 CPU 池。
    """
    def _warm():
        if not source.is_file():
            return
        service = DerivedImageService(
            cover_thumb_root(cover_root),
            edge=COVER_SMALL_THUMB_EDGE,
            quality=COVER_SMALL_THUMB_QUALITY,
        )
        service.thumbnail(key, source)
    if not async_pool:
        _warm()
        return
    try:
        media_cpu_pool().submit(_warm)
    except RuntimeError:
        pass


class DerivedImageService:
    """原件的缩小派生件：实体图给索引页，封面给卡片网格。
    所以索引页取的是这里缩好的一份，资料页照旧取原件。封面同理，详情与裁切取原件。

    落在自己的目录而不是原件目录：`web_state._scan_avatar_root` 与 `cover_index` 逐次
    扫描原件目录来判「有没有图」，往里塞一倍数量的派生件等于给每次扫描加一倍成本。
    目录由 `entity_thumb_root` 与 `cover_thumb_root` 从原件目录推出来，接线处不各写
    一份默认值。

    签名记录规则、源路径及文件代际；换头像、换封面后按需生成。
    """

    def __init__(self, root: Path, edge: int = ENTITY_THUMB_EDGE,
                 quality: int = ENTITY_THUMB_QUALITY):
        self.root = root.resolve()
        self.edge = edge
        self.quality = quality
        self.capacity_guard = None
        #: `(destination_str) -> (dest_stat_token, source_stat_token)`，避免热路径反复解析 `.rule`。
        self._verified: OrderedDict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = OrderedDict()
        self._verified_lock = threading.Lock()

    def path_for(self, key: str) -> Path:
        from .upgrade_rules import PREVIEWS
        return self.root / f"{key}.{self.edge}.{self.quality}.{PREVIEWS}.webp"

    def _remember_fast(self, destination: Path, source: Path) -> None:
        if isinstance(source, SmbResource):
            return
        try:
            d_tok = stat_token(destination.stat())
            s_tok = stat_token(source.stat())
        except OSError:
            return
        key = os.fspath(destination)
        with self._verified_lock:
            self._verified[key] = (d_tok, s_tok)
            self._verified.move_to_end(key)
            while len(self._verified) > PHOTO_VERIFIED_LIMIT:
                self._verified.popitem(last=False)

    def fast_cached(
        self,
        key: str,
        source: Path,
        *,
        source_stat: os.stat_result | None = None,
    ) -> tuple[Path, os.stat_result, tuple[int, int, int]] | None:
        """热路径快速校验：仅凭目标与源文件的 `(mtime_ns, size, ino)` 命中，省去 `.rule` 读取与 JSON 解析。"""
        if isinstance(source, SmbResource):
            return None
        destination = self.path_for(key)
        try:
            st_dest = destination.stat()
            st_src = source_stat if source_stat is not None else source.stat()
        except OSError:
            return None
        d_tok = stat_token(st_dest)
        s_tok = stat_token(st_src)
        dest_key = os.fspath(destination)
        with self._verified_lock:
            seen = self._verified.get(dest_key)
            if seen == (d_tok, s_tok):
                self._verified.move_to_end(dest_key)
                return destination, st_dest, s_tok
        if artifact_rules.current(destination, source=source):
            with self._verified_lock:
                self._verified[dest_key] = (d_tok, s_tok)
                self._verified.move_to_end(dest_key)
                while len(self._verified) > PHOTO_VERIFIED_LIMIT:
                    self._verified.popitem(last=False)
            return destination, st_dest, s_tok
        return None

    def thumbnail(self, key: str, source: Path) -> Path | None:
        """这个实体图的索引页派生件；缩不出来就是 None。

        None 而不是抛出：派生只是省流量，缺了它页面照样能显示，调用方退回原件即可。
        矢量实体图走的就是这条路——PIL 打不开 SVG，而它本来也不需要缩。
        """
        fast = self.fast_cached(key, source)
        if fast is not None:
            return fast[0]
        destination = self.path_for(key)
        if artifact_rules.current(destination, source=source):
            self._remember_fast(destination, source)
            return destination
        if self.capacity_guard is not None:
            from .jobs import DiskSpaceDenied
            try:
                self.capacity_guard.check()
            except DiskSpaceDenied:
                return None
        try:
            with _generate_lock(destination):
                if artifact_rules.current(destination, source=source):
                    self._remember_fast(destination, source)
                    return destination
                stamp = artifact_rules.fingerprint(source)
                self.root.mkdir(parents=True, exist_ok=True)
                with atomic_path(destination) as temporary:
                    if not _vips_save_thumbnail(
                        source, temporary, width=self.edge, height=self.edge, webp=True, quality=self.quality,
                    ):
                        with (source.open() if isinstance(source, SmbResource) else nullcontext(source)) as readable, Image.open(readable) as opened:
                            _draft_jpeg(opened, self.edge)
                            image = ImageOps.exif_transpose(opened)
                            if image.mode not in {"RGB", "L"}:
                                image = image.convert("RGB")
                            # `thumbnail` 只缩不放：本来就比这一档小的图原样重编码，不上采样。
                            image.thumbnail((self.edge, self.edge), Image.LANCZOS)
                            image.save(temporary, ENTITY_THUMB_FORMAT,
                                       quality=self.quality, method=2)
                    if stamp != artifact_rules.fingerprint(source):
                        raise ValueError('image changed during thumbnail generation')
                if not artifact_rules.remember(destination, source=source, source_fingerprint=stamp):
                    return None
                HOT_MEDIA_CACHE.invalidate_path(destination)
                self._remember_fast(destination, source)
        except (OSError, ValueError, Image.DecompressionBombError,
                Image.UnidentifiedImageError):
            return None
        return destination
