"""派生文件的规则与来源签名；原图、媒体和人工选择不参与清退。"""
from collections import OrderedDict
import json
import threading
from pathlib import Path

from .fsutil import atomic_write_text
from .upgrade_rules import PREVIEWS

_RULE_CACHE_LOCK = threading.Lock()
_RULE_CACHE: OrderedDict[tuple[str, int, int, int], tuple[str, dict | None]] = OrderedDict()
_RULE_CACHE_MAX = 4096


def read_rule(path: Path) -> tuple[str, dict | None]:
    """按 `(路径, mtime_ns, size, ino)` 缓存 `.rule` 文件读取与 JSON 解析。"""
    rule_path = Path(str(path) + '.rule')
    st = rule_path.stat()
    key = (str(rule_path), st.st_mtime_ns, st.st_size, st.st_ino)
    with _RULE_CACHE_LOCK:
        hit = _RULE_CACHE.get(key)
        if hit is not None:
            _RULE_CACHE.move_to_end(key)
            return hit
    saved = rule_path.read_text(encoding='utf-8')
    try:
        parsed = json.loads(saved)
    except ValueError:
        parsed = None
    record = parsed if isinstance(parsed, dict) else None
    entry = (saved, record)
    with _RULE_CACHE_LOCK:
        _RULE_CACHE[key] = entry
        _RULE_CACHE.move_to_end(key)
        while len(_RULE_CACHE) > _RULE_CACHE_MAX:
            _RULE_CACHE.popitem(last=False)
    return entry


def fingerprint(source) -> dict:
    """记录源身份和文件代际，不读取原图或媒体正文。"""
    info = source.stat()
    local = isinstance(source, Path)
    return {'kind': 'file' if local else 'resource',
            'path': str(source.absolute()) if local else str(source),
            'identity': '' if local else str(getattr(source, 'uri', source)),
            **{key: int(getattr(info, key, 0)) for key in
               ('st_size', 'st_mtime_ns', 'st_ctime_ns', 'st_ino', 'st_dev')}}


def current(path: Path, rule: str = PREVIEWS, *, source=None, source_required: bool = False,
            allow_unavailable_source: bool = False, check_source: bool = True) -> bool:
    try:
        if not path.is_file():
            return False
        saved, record = read_rule(path)
        if source is None and saved == rule:
            return not source_required
        if record is None or record.get('rule') != rule:
            return False
        expected = record.get('source')
        if not isinstance(expected, dict):
            return False
        if record.get('artifact') != fingerprint(path):
            return False
        if not check_source:
            return True
        if source is None:
            if expected.get('kind') != 'file' or not isinstance(expected.get('path'), str):
                return False
            source = Path(expected['path'])
        try:
            if allow_unavailable_source:
                # 允许来源不在的是请求路径（图片墙核对原图）：本机生成目录直接 stat，网盘按期限回退。
                from . import media_io
                if media_io.is_local_generated_path(source):
                    return expected == fingerprint(source)
                return expected == media_io.bounded(media_io.mount_key(source), fingerprint, source)
            return expected == fingerprint(source)
        except OSError:
            return allow_unavailable_source
    except (OSError, ValueError, TypeError):
        return False


def remember(path: Path, rule: str = PREVIEWS, *, source=None, source_fingerprint=None) -> bool:
    """来源代际仍匹配生成前的记录才登记，不将旧图认作新源产物。"""
    if source is None:
        atomic_write_text(Path(str(path) + '.rule'), rule)
        return True
    expected = source_fingerprint if source_fingerprint is not None else fingerprint(source)
    if expected != fingerprint(source):
        return False
    atomic_write_text(Path(str(path) + '.rule'), json.dumps(
        {'rule': rule, 'source': expected, 'artifact': fingerprint(path)}, ensure_ascii=False))
    return True
