from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BinaryChoice:
    path: Path
    source: str


def bundled_tools_root() -> Path:
    executable = Path(sys.executable).resolve()
    if sys.platform == "darwin" and executable.parent.name == "MacOS":
        return executable.parent.parent / "Resources/tools"
    return executable.parent / "tools"


#: 探测成功的结果按可执行文件的路径、修改时间与字节数记住。系统诊断页每开一次要起三个
#: 子进程，合计三四百毫秒，而同一个文件的版本与解码器不会变；换了文件这三样至少变一样。
_PROBED: dict[tuple, dict] = {}


def binary_diagnostics(choice: BinaryChoice | None, *, decoders=False) -> dict:
    """检查实际工具版本与 AV1 软件解码器；路径存在和可执行分别报告。

    失败不记：超时、拒绝执行这类可能是一时的，下一次照样重探。"""
    facts = {'available': choice is not None, 'source': choice.source if choice else None,
             'path': str(choice.path) if choice else None, 'usable': False}
    if choice is None:
        return facts
    try:
        stat = choice.path.stat()
        key = (str(choice.path), choice.source, stat.st_mtime_ns, stat.st_size, decoders)
    except OSError:
        key = None
    if key in _PROBED:
        return dict(_PROBED[key])
    facts = _probe(choice, facts, decoders)
    if key is not None and facts['usable']:
        _PROBED[key] = dict(facts)
    return facts


def _probe(choice: BinaryChoice, facts: dict, decoders: bool) -> dict:
    try:
        for option in ('-version', '-decoders') if decoders else ('-version',):
            result = subprocess.run([str(choice.path), '-hide_banner', option], capture_output=True,
                                    timeout=5, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            if result.returncode:
                facts.update(returncode=result.returncode, error=(result.stderr or b'').decode('utf-8', 'replace')[-2000:])
                return facts
            output = result.stdout.decode('utf-8', 'replace')
            if option == '-version':
                facts['version'] = output.splitlines()[0][:300] if output.splitlines() else ''
            else:
                names = {parts[1] for line in output.splitlines()
                         if len(parts := line.split()) >= 2 and parts[0].startswith('V')}
                facts['av1_software'] = bool(names & {'libdav1d', 'libaom-av1'})
        facts['usable'] = bool(facts.get('version'))
    except (OSError, subprocess.TimeoutExpired) as error:
        facts.update(error=type(error).__name__, errno=getattr(error, 'errno', None),
                     winerror=getattr(error, 'winerror', None), timeout_seconds=5)
    return facts


_ORIG_WHICH = shutil.which
_RESOLVE_TTL = 30.0
_RESOLVE_LOCK = threading.Lock()
_RESOLVE_CACHE: dict[tuple[str, str, str, str, bool, int | None], tuple[float, BinaryChoice | None]] = {}


def _dir_mtime_ns(path: Path) -> int | None:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


class FFmpegResolver:
    """按显式配置、随包工具、数据目录与 PATH 查找媒体工具（30 秒 TTL 缓存减少 PATH 扫描）。"""

    def __init__(self, managed_root: Path):
        self.managed_root = managed_root

    def ffmpeg(self) -> BinaryChoice | None:
        return self._resolve("ffmpeg", "PEACH_FFMPEG")

    def ffprobe(self) -> BinaryChoice | None:
        return self._resolve("ffprobe", "PEACH_FFPROBE")

    def _resolve(self, executable: str, env_name: str) -> BinaryChoice | None:
        suffix = ".exe" if os.name == "nt" else ""
        configured = os.environ.get(env_name) or ""
        frozen = bool(getattr(sys, "frozen", False))
        managed_bin = self.managed_root / "bin"
        can_cache = shutil.which is _ORIG_WHICH
        cache_key = None
        now = 0.0
        if can_cache:
            cache_key = (
                os.path.abspath(os.fspath(self.managed_root)),
                executable,
                configured,
                os.environ.get("PATH", ""),
                frozen,
                _dir_mtime_ns(managed_bin),
            )
            now = time.monotonic()
            with _RESOLVE_LOCK:
                hit = _RESOLVE_CACHE.get(cache_key)
                if hit is not None and now - hit[0] < _RESOLVE_TTL:
                    return hit[1]

        choice: BinaryChoice | None = None
        if configured:
            path = Path(configured).expanduser()
            if path.is_file():
                choice = BinaryChoice(path.resolve(), "environment")

        if choice is None and frozen:
            bundled = bundled_tools_root() / "ffmpeg" / "bin" / f"{executable}{suffix}"
            if bundled.is_file():
                choice = BinaryChoice(bundled.resolve(), "peach-bundled")

        if choice is None:
            managed = managed_bin / f"{executable}{suffix}"
            if managed.is_file():
                choice = BinaryChoice(managed.resolve(), "peach-managed")

        if choice is None:
            found = shutil.which(executable)
            if found:
                choice = BinaryChoice(Path(found).resolve(), "path")

        if can_cache and cache_key is not None:
            with _RESOLVE_LOCK:
                if len(_RESOLVE_CACHE) >= 64:
                    _RESOLVE_CACHE.clear()
                _RESOLVE_CACHE[cache_key] = (now, choice)
        return choice
