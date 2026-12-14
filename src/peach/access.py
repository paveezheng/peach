"""本机访问密码与浏览器会话；内部 API 凭据由 auth 管理。

浏览器会话是签名令牌，同时在访问策略旁的 `browser-sessions.json` 里每台设备记一行：
只存令牌摘要、设备简称、来源网段与时间，不存令牌本身。签名管伪造，这份记录管撤销。
"""
from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
from typing import NamedTuple

from filelock import FileLock
from itsdangerous import BadData, URLSafeSerializer

from .executors import run_background
from .fsutil import atomic_write_text
from .user_messages import UserValueError

try:
    import msgspec as _msgspec
except ImportError:  # pragma: no cover
    _msgspec = None

_ORIG_JSON_LOADS = json.loads

if _msgspec is not None:
    class _PolicySchema(_msgspec.Struct, forbid_unknown_fields=False):
        mode: str
        revision: str
        key: str
        salt: str | None = None
        hash: str | None = None

    class _SessionsDocSchema(_msgspec.Struct, forbid_unknown_fields=False):
        revision: str
        sessions: dict[str, dict]
        revoked: dict[str, int]

    _POLICY_DECODER = _msgspec.json.Decoder(_PolicySchema)
    _SESSIONS_DECODER = _msgspec.json.Decoder(_SessionsDocSchema)
    _JSON_ENCODER = _msgspec.json.Encoder()
else:  # pragma: no cover
    _POLICY_DECODER = None
    _SESSIONS_DECODER = None
    _JSON_ENCODER = None

COOKIE = "peach_session"
SESSIONS = "browser-sessions.json"
#: 最近活动只为人看，按分钟落盘就够；每个请求都写会让媒体分段请求排队等文件锁。
ACTIVITY_INTERVAL = 60


_POLICY_CACHE_LOCK = threading.Lock()
_POLICY_CACHE: OrderedDict[Path, tuple[tuple[int, int, int], dict]] = OrderedDict()
_POLICY_CACHE_MAX = 64


class _VerifiedCookie(NamedTuple):
    policy_sig: tuple[int, int, int] | None
    sessions_sig: tuple[int, int, int] | None
    policy_rev: str
    policy_mode: str
    password_login: bool
    expires: int
    session_key: str
    last_seen: int
    checked_at: float
    watch_gen: int
    mutation_gen: int


_VERIFIED_LOCK = threading.Lock()
_VERIFIED_COOKIES: OrderedDict[tuple[Path | None, str], _VerifiedCookie] = OrderedDict()
_VERIFIED_MAX = 512
_ACCESS_MUTATION_GEN = 0
_SECRETS_WATCH_RECHECK = 1.0
#: watchdog 监听 secrets/ 目录时的代数读取表：abs_dir -> (observer, generation_list)。
_SECRETS_WATCHERS: dict[str, tuple[object, list[int]]] = {}
_SECRETS_WATCH_LOCK = threading.Lock()
#: 异步刷盘期间的内存最近活动覆层：(sessions_path, session_key) -> (revision, last_seen, device, network, remote)。
_PENDING_LAST_SEEN: dict[tuple[Path, str], tuple[str, int, str, str, bool]] = {}


def _stat_sig(path: Path | None) -> tuple[int, int, int] | None:
    if path is None:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _secrets_watch_gen(policy_path: Path | None) -> int:
    if policy_path is None:
        return -1
    key = os.path.abspath(os.fspath(policy_path.parent))
    entry = _SECRETS_WATCHERS.get(key)
    return entry[1][0] if entry is not None else -1


def start_secrets_watcher(policy_path: Path | None) -> None:
    """在应用生命周期内用 watchdog 监听 secrets/ 目录，使热鉴权路径跳过 stat。"""
    if policy_path is None:
        return
    directory = policy_path.parent
    if not directory.is_dir():
        return
    key = os.path.abspath(os.fspath(directory))
    with _SECRETS_WATCH_LOCK:
        if key in _SECRETS_WATCHERS:
            return
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except Exception:
            return
        gen = [0]

        class _Handler(FileSystemEventHandler):
            def on_any_event(self, event) -> None:
                gen[0] += 1
                invalidate_auth_cache(directory)

        observer = Observer()
        try:
            observer.schedule(_Handler(), key, recursive=False)
            observer.daemon = True
            observer.start()
        except Exception:
            return
        _SECRETS_WATCHERS[key] = (observer, gen)


def stop_secrets_watcher(policy_path: Path | None = None) -> None:
    with _SECRETS_WATCH_LOCK:
        if policy_path is None:
            items = list(_SECRETS_WATCHERS.items())
            _SECRETS_WATCHERS.clear()
        else:
            key = os.path.abspath(os.fspath(policy_path.parent))
            entry = _SECRETS_WATCHERS.pop(key, None)
            items = [(key, entry)] if entry is not None else []
    for _, (observer, _) in items:
        try:
            observer.stop()
            observer.join(timeout=2.0)
        except Exception:
            pass


def invalidate_auth_cache(path_or_dir: Path | None = None) -> None:
    """策略变更或会话撤销时同步清空已验证 cookie 缓存，确保吊销零延迟生效。"""
    global _ACCESS_MUTATION_GEN
    with _VERIFIED_LOCK:
        _ACCESS_MUTATION_GEN += 1
        if path_or_dir is None:
            _VERIFIED_COOKIES.clear()
        else:
            target = os.path.abspath(os.fspath(path_or_dir))
            for key in list(_VERIFIED_COOKIES):
                p = key[0]
                if p is None:
                    continue
                p_abs = os.path.abspath(os.fspath(p))
                if p_abs == target or os.path.dirname(p_abs) == target:
                    _VERIFIED_COOKIES.pop(key, None)


def _record_verified(
    policy_path: Path | None,
    cookie_value: str,
    entry: _VerifiedCookie,
) -> None:
    cache_key = (policy_path, cookie_value)
    with _VERIFIED_LOCK:
        _VERIFIED_COOKIES[cache_key] = entry
        _VERIFIED_COOKIES.move_to_end(cache_key)
        while len(_VERIFIED_COOKIES) > _VERIFIED_MAX:
            _VERIFIED_COOKIES.popitem(last=False)


def _cached_verified_session(
    policy_path: Path | None,
    cookie_value: str,
    *,
    require_password: bool = False,
    client_info=None,
) -> bool | None:
    """命中已验证 cookie LRU 缓存时直接返回 True（0 HMAC、0 SHA256，启用 watchdog 时 0 stat）。

    返回 None 表示未命中或可能变化，需回落完整校验。
    """
    if not cookie_value or len(cookie_value) > 2048:
        return None
    cache_key = (policy_path, cookie_value)
    with _VERIFIED_LOCK:
        entry = _VERIFIED_COOKIES.get(cache_key)
        mutation_gen = _ACCESS_MUTATION_GEN
    if entry is None or entry.mutation_gen != mutation_gen:
        return None
    now_wall = time.time()
    if entry.expires <= now_wall:
        with _VERIFIED_LOCK:
            _VERIFIED_COOKIES.pop(cache_key, None)
        return None
    if require_password and (entry.policy_mode != "password" or not entry.password_login):
        return False

    now_mono = time.monotonic()
    watch_gen = _secrets_watch_gen(policy_path)
    if not (watch_gen >= 0 and entry.watch_gen == watch_gen and now_mono - entry.checked_at < _SECRETS_WATCH_RECHECK):
        policy_sig = _stat_sig(policy_path)
        sess_sig = _stat_sig(sessions_path(policy_path)) if policy_path is not None else None
        if policy_sig != entry.policy_sig or sess_sig != entry.sessions_sig:
            with _VERIFIED_LOCK:
                _VERIFIED_COOKIES.pop(cache_key, None)
            return None
        if watch_gen >= 0:
            entry = entry._replace(watch_gen=watch_gen, checked_at=now_mono)
            _record_verified(policy_path, cookie_value, entry)

    if policy_path is not None and entry.session_key and now_wall - entry.last_seen >= ACTIVITY_INTERVAL:
        sess = Sessions(sessions_path(policy_path))
        sess._schedule_touch(
            entry.policy_rev,
            entry.session_key,
            now_wall=now_wall,
            client_info=client_info,
        )
        _record_verified(policy_path, cookie_value, entry._replace(last_seen=int(now_wall)))
    return True


def verify_request_cookie(
    policy_path: Path | None,
    legacy_token: str,
    cookie_value: str,
    *,
    require_password: bool = False,
    client_info=None,
) -> tuple[bool, str | None]:
    """热路径整合：优先命中 cookie LRU；未命中时加载策略并走完整签名+会话校验后写入 LRU。

    返回 `(authorized, policy_mode)`，仅当策略明确为 `open` 且未要求密码会话时也能短路。
    """
    if cookie_value:
        cached = _cached_verified_session(
            policy_path, cookie_value, require_password=require_password, client_info=client_info,
        )
        if cached is not None:
            return cached, None
    policy = load(policy_path)
    if policy["mode"] == "legacy":
        policy["key"] = legacy_token
    if not require_password and policy["mode"] == "open":
        return True, "open"
    if not cookie_value:
        return False, policy["mode"]
    sess = Sessions(sessions_path(policy_path)) if policy_path is not None else None
    ok = valid_session(
        policy,
        cookie_value,
        sess,
        require_password=require_password,
        client_info=client_info,
        _policy_path=policy_path,
    )
    return ok, policy["mode"]


def load(path: Path | None) -> dict:
    """缺少策略的已有部署继续要求原访问口令，损坏的策略拒绝访问。"""
    if path is None:
        return {"mode": "legacy", "revision": "legacy"}
    try:
        stat = path.stat()
    except FileNotFoundError:
        with _POLICY_CACHE_LOCK:
            _POLICY_CACHE.pop(path, None)
        return {"mode": "legacy", "revision": "legacy"}
    except OSError:
        with _POLICY_CACHE_LOCK:
            _POLICY_CACHE.pop(path, None)
        return {"mode": "locked", "revision": "locked"}
    signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    with _POLICY_CACHE_LOCK:
        cached = _POLICY_CACHE.get(path)
        if cached is not None and cached[0] == signature:
            _POLICY_CACHE.move_to_end(path)
            return dict(cached[1])
    try:
        if _POLICY_DECODER is not None and json.loads is _ORIG_JSON_LOADS:
            decoded = _POLICY_DECODER.decode(path.read_bytes())
            if decoded.mode not in {"open", "password"}:
                raise ValueError("invalid access policy")
            if decoded.mode == "password" and (decoded.salt is None or decoded.hash is None):
                raise ValueError("invalid password hash")
            policy = {"mode": decoded.mode, "revision": decoded.revision, "key": decoded.key}
            if decoded.salt is not None:
                policy["salt"] = decoded.salt
            if decoded.hash is not None:
                policy["hash"] = decoded.hash
        else:
            policy = json.loads(path.read_text(encoding="utf-8"))
            if (policy["mode"] not in {"open", "password"}
                    or not isinstance(policy["revision"], str)
                    or not isinstance(policy["key"], str)):
                raise ValueError("invalid access policy")
            if policy["mode"] == "password" and not all(isinstance(policy[k], str) for k in ("salt", "hash")):
                raise ValueError("invalid password hash")
    except FileNotFoundError:
        with _POLICY_CACHE_LOCK:
            _POLICY_CACHE.pop(path, None)
        return {"mode": "legacy", "revision": "legacy"}
    except (OSError, ValueError, KeyError, TypeError, *(() if _msgspec is None else (_msgspec.DecodeError,))):
        policy = {"mode": "locked", "revision": "locked"}
    with _POLICY_CACHE_LOCK:
        _POLICY_CACHE[path] = (signature, dict(policy))
        _POLICY_CACHE.move_to_end(path)
        while len(_POLICY_CACHE) > _POLICY_CACHE_MAX:
            _POLICY_CACHE.popitem(last=False)
    return dict(policy)


def validate_password(password: str, confirmation: str) -> None:
    if password != confirmation:
        raise UserValueError("errors.access.passwordMismatch")
    if password and not 8 <= len(password) <= 256:
        raise UserValueError("errors.access.passwordLength")


def _digest(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt),
                          n=32768, r=8, p=1, maxmem=67108864, dklen=32).hex()


def verify(policy: dict, password: str, legacy_token: str = "") -> bool:
    if len(password) > 256:
        return False
    if policy["mode"] == "legacy":
        return bool(legacy_token) and hmac.compare_digest(password.encode(), legacy_token.encode())
    if policy["mode"] != "password":
        return False
    try:
        return hmac.compare_digest(_digest(password, policy["salt"]), policy["hash"])
    except (ValueError, KeyError):
        return False


def save(path: Path, password: str) -> dict:
    """原子替换策略。每次更改都会撤销已签发的浏览器会话，设备记录随之清空。"""
    validate_password(password, password)
    policy = {"mode": "password" if password else "open",
              "revision": secrets.token_hex(16), "key": secrets.token_urlsafe(32)}
    if password:
        policy["salt"] = secrets.token_hex(16)
        policy["hash"] = _digest(password, policy["salt"])
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".access-", suffix=".json")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(policy, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    with _POLICY_CACHE_LOCK:
        _POLICY_CACHE.pop(path, None)
    invalidate_auth_cache(path)
    try:
        Sessions(sessions_path(path)).reset(policy["revision"])
    except OSError:
        pass  # 清不掉也无妨：记录的代次已与新策略不符，旧行一概不认。
    return policy


def public(policy: dict) -> dict:
    return {"mode": policy["mode"], "revision": policy["revision"]}


@lru_cache(maxsize=16)
def _cached_signer(key: str) -> URLSafeSerializer:
    return URLSafeSerializer(key, salt="peach-browser-access")


def _signer(policy: dict) -> URLSafeSerializer:
    return _cached_signer(policy["key"])


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def issue(policy: dict, days: int, sessions: Sessions | None = None, *,
          device: str = "", network: str = "", remote: bool = False, password_login: bool = False) -> tuple[str, int | None]:
    """签发令牌并登记这台设备；记录写不进去时抛 OSError，不发一个校验不过的令牌。"""
    if type(days) is not int or not 0 <= days <= 365:
        raise UserValueError("errors.access.invalidRememberDays")
    seconds = days * 86400 if days else 43200
    expires = int(time.time()) + seconds
    # 随机 `id` 让同一秒、同一时长的两次登录也各得一个令牌，记录里才是两行。
    value = _signer(policy).dumps({"revision": policy["revision"], "expires": expires,
                                   "id": secrets.token_urlsafe(16), "password_login": password_login})
    if sessions is not None:
        sessions.add(policy["revision"], digest(value), expires=expires,
                     device=device, network=network, remote=remote)
    return value, seconds if days else None


def valid_session(policy: dict, value: str, sessions: Sessions | None = None, *,
                  device: str = "", network: str = "", remote: bool = False,
                  require_password: bool = False, client_info=None,
                  _policy_path: Path | None = None) -> bool:
    """核签名、代次与期限；给了设备记录时还要求记录里有这一行。

    升级前签发的令牌载荷里没有 `id`，记录里也没有它：头一次见到时补登一行，不让已登录
    的设备在升级后被一起登出；撤销后留墓碑到它原本的到期时间，不会被再次补登。
    """
    if policy["mode"] not in {"password", "legacy"} or len(value) > 2048:
        return False
    try:
        payload = _signer(policy).loads(value)
        if (payload["revision"] != policy["revision"]
                or (require_password and (policy["mode"] != "password" or payload.get("password_login", True) is not True))
                or type(payload["expires"]) is not int or payload["expires"] <= time.time()):
            return False
    except (BadData, KeyError, TypeError):
        return False
    if sessions is None:
        return True
    session_key = digest(value)
    ok = sessions.check(policy["revision"], session_key, expires=payload["expires"],
                        legacy="id" not in payload, device=device, network=network, remote=remote,
                        client_info=client_info)
    if ok and _policy_path is not None:
        with _VERIFIED_LOCK:
            mutation_gen = _ACCESS_MUTATION_GEN
        data = sessions._read()
        row = data["sessions"].get(session_key) if data["revision"] == policy["revision"] else None
        last_seen = row["last_seen"] if row is not None else int(time.time())
        pending = _PENDING_LAST_SEEN.get((sessions.path, session_key))
        if pending is not None and pending[0] == policy["revision"]:
            last_seen = max(last_seen, pending[1])
        _record_verified(
            _policy_path,
            value,
            _VerifiedCookie(
                policy_sig=_stat_sig(_policy_path),
                sessions_sig=_stat_sig(sessions.path),
                policy_rev=policy["revision"],
                policy_mode=policy["mode"],
                password_login=bool(payload.get("password_login", True)),
                expires=payload["expires"],
                session_key=session_key,
                last_seen=last_seen,
                checked_at=time.monotonic(),
                watch_gen=_secrets_watch_gen(_policy_path),
                mutation_gen=mutation_gen,
            ),
        )
    return ok


def sessions_path(policy_path: Path) -> Path:
    return policy_path.with_name(SESSIONS)


_SYSTEMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("CrOS", "ChromeOS"),
            ("Windows", "Windows"), ("Macintosh", "macOS"), ("Linux", "Linux"))
_BROWSERS = (("EdgiOS/", "Edge"), ("EdgA/", "Edge"), ("Edg/", "Edge"), ("OPR/", "Opera"),
             ("FxiOS/", "Firefox"), ("Firefox/", "Firefox"), ("SamsungBrowser/", "Samsung Internet"),
             ("CriOS/", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))


#: 安卓平板的系统词。会话文件里旧会话记的是中文原值，列出时换成它（会话到期后自然消失）。
ANDROID_TABLET, _LEGACY_ANDROID_TABLET = "Android tablet", "Android 平板"


def _current_device(device: str) -> str:
    system = device.rpartition(" · ")[2]
    return device[:len(device) - len(system)] + ANDROID_TABLET if system == _LEGACY_ANDROID_TABLET else device


def device_name(user_agent: str) -> str:
    """User-Agent 只取浏览器与系统两个词，原文不落盘；认不出时留空，由页面写「未识别」。"""
    browser = next((name for mark, name in _BROWSERS if mark in user_agent), "")
    system = next((name for mark, name in _SYSTEMS if mark in user_agent), "")
    if system == "Android" and "Mobile" not in user_agent:
        system = ANDROID_TABLET  # 安卓平板的 User-Agent 不带 Mobile；页面据此换平板图标并按界面语言写名字
    return " · ".join(part for part in (browser, system) if part)


def network_of(address: str) -> str:
    """来源只记网段（IPv4 /24、IPv6 /64），够认出是哪个网络，不留完整地址。"""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return ""
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "loopback"
    return str(ipaddress.ip_network(f"{ip}/{24 if ip.version == 4 else 64}", strict=False))


_CACHE: dict[Path, tuple[tuple[int, int, int], dict]] = {}
_CACHE_LOCK = threading.Lock()
_TOUCHING: set[tuple[Path, str]] = set()
_LIMIT = 200
_ID = re.compile(r"[0-9a-f]{16}")
_FIELDS = frozenset({"id", "device", "network", "remote", "created_at", "last_seen", "expires", "legacy"})


def _empty(revision: str) -> dict:
    return {"revision": revision, "sessions": {}, "revoked": {}}


class Sessions:
    """访问策略旁的设备记录。

    每个请求都要读，按文件身份缓存解析结果；写入走文件锁加原子替换。记录与策略代次不符
    时整份作废：改密码由 `save` 清空，漏清的旧文件也不会放行旧行。
    """

    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return _empty("")
        signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        with _CACHE_LOCK:
            cached = _CACHE.get(self.path)
        if cached and cached[0] == signature:
            return cached[1]
        try:
            if _SESSIONS_DECODER is not None and json.loads is _ORIG_JSON_LOADS:
                decoded = _SESSIONS_DECODER.decode(self.path.read_bytes())
                raw_sessions = decoded.sessions
                raw_revoked = decoded.revoked
                data = {
                    "revision": decoded.revision,
                    "sessions": {
                        key: row for key, row in raw_sessions.items()
                        if isinstance(row, dict) and _FIELDS <= row.keys()
                        and all(type(row[field]) is int for field in ("created_at", "last_seen", "expires"))
                    },
                    "revoked": {key: expires for key, expires in raw_revoked.items() if type(expires) is int},
                }
            else:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if (not isinstance(data.get("revision"), str) or not isinstance(data.get("sessions"), dict)
                        or not isinstance(data.get("revoked"), dict)):
                    raise ValueError("invalid sessions")
                data["sessions"] = {key: row for key, row in data["sessions"].items()
                                    if isinstance(row, dict) and _FIELDS <= row.keys()
                                    and all(type(row[field]) is int for field in ("created_at", "last_seen", "expires"))}
                data["revoked"] = {key: expires for key, expires in data["revoked"].items() if type(expires) is int}
        except (OSError, ValueError, AttributeError, *(() if _msgspec is None else (_msgspec.DecodeError,))):
            # 读不出来就当作没有记录：新令牌一律不认，宁可重新登录也不放过已撤销的设备。
            data = _empty("")
        with _CACHE_LOCK:
            _CACHE[self.path] = (signature, data)
        return data

    def _update(self, revision: str, change, *, authoritative: bool, timeout: float = 5) -> bool:
        """在锁内重读、清掉过期行再改。非权威写入（补登、最近活动）遇到别的代次就放弃，
        免得一个读到旧策略的请求把改密码后的新记录冲掉。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.path.with_suffix(".lock")), timeout=timeout):
            data = self._read()
            if data["revision"] != revision:
                if data["revision"] and not authoritative:
                    return False
                data = _empty(revision)
            now = time.time()
            data = {"revision": revision,
                    "sessions": {key: dict(row) for key, row in data["sessions"].items() if row["expires"] > now},
                    "revoked": {key: expires for key, expires in data["revoked"].items() if expires > now}}
            if change(data, now) is False:
                return False
            if len(data["sessions"]) > _LIMIT:
                keep = sorted(data["sessions"].items(), key=lambda item: item[1]["last_seen"])[-_LIMIT:]
                data["sessions"] = dict(keep)
            atomic_write_text(self.path, json.dumps(data, ensure_ascii=False, indent=1) + "\n", mode=0o600)
        with _CACHE_LOCK:
            _CACHE.pop(self.path, None)
        return True

    def _schedule_touch(
        self,
        revision: str,
        key: str,
        *,
        now_wall: float,
        device: str = "",
        network: str = "",
        remote: bool = False,
        client_info=None,
    ) -> None:
        """将 60 秒一次的 last_seen 落盘移出请求线程，同时更新内存覆层确保立即可见。"""
        touch_key = (self.path, key)
        with _CACHE_LOCK:
            if touch_key in _TOUCHING:
                return
            _TOUCHING.add(touch_key)
        try:
            if client_info is not None:
                info = client_info()
                device = info.get("device", device)
                network = info.get("network", network)
                remote = bool(info.get("remote", remote))
            stamp = int(now_wall)
            with _CACHE_LOCK:
                _PENDING_LAST_SEEN[touch_key] = (revision, stamp, device, network, remote)
        except Exception:
            with _CACHE_LOCK:
                _TOUCHING.discard(touch_key)
            raise

        def _worker() -> None:
            try:
                def touch(data, _now):
                    if key not in data["sessions"]:
                        return False
                    effective = max(int(_now), stamp)
                    data["sessions"][key].update(
                        last_seen=effective,
                        device=device or data["sessions"][key]["device"],
                        network=network,
                        remote=remote,
                    )
                try:
                    self._update(revision, touch, authoritative=False, timeout=0)
                except OSError:
                    pass
            finally:
                with _CACHE_LOCK:
                    _TOUCHING.discard(touch_key)

        run_background(_worker)

    @staticmethod
    def _row(now: float, expires: int, device: str, network: str, remote: bool, legacy: bool) -> dict:
        return {"id": secrets.token_hex(8), "device": device, "network": network, "remote": remote,
                "created_at": int(now), "last_seen": int(now), "expires": expires, "legacy": legacy}

    def add(self, revision: str, key: str, *, expires: int, device: str, network: str, remote: bool) -> None:
        def change(data, now):
            data["sessions"][key] = self._row(now, expires, device, network, remote, legacy=False)
        self._update(revision, change, authoritative=True)

    def check(self, revision: str, key: str, *, expires: int, legacy: bool,
              device: str = "", network: str = "", remote: bool = False, client_info=None) -> bool:
        data = self._read()
        current = data["revision"] == revision
        row = data["sessions"].get(key) if current else None
        if row is None:
            if not legacy or (current and key in data["revoked"]):
                return False
            if client_info is not None:
                info = client_info()
                device = info.get("device", device)
                network = info.get("network", network)
                remote = bool(info.get("remote", remote))

            def register(data, now):
                if key in data["revoked"]:
                    return False
                data["sessions"].setdefault(key, self._row(now, expires, device, network, remote, legacy=True))
            # 补登失败照旧放行：它在升级前本来就有效，下一个请求会再试着登记。
            try:
                self._update(revision, register, authoritative=False, timeout=0)
            except OSError:
                pass
            return True
        now_wall = time.time()
        last_seen = row["last_seen"]
        pending = _PENDING_LAST_SEEN.get((self.path, key))
        if pending is not None and pending[0] == revision:
            last_seen = max(last_seen, pending[1])
        if now_wall - last_seen >= ACTIVITY_INTERVAL:
            self._schedule_touch(
                revision, key, now_wall=now_wall, device=device, network=network, remote=remote,
                client_info=client_info,
            )
        return True

    def rows(self, revision: str, current: str = "") -> list[dict]:
        data = self._read()
        if data["revision"] != revision:
            return []
        now = time.time()
        rows = []
        for key, row in data["sessions"].items():
            if row["expires"] <= now:
                continue
            last_seen = row["last_seen"]
            device = row["device"]
            network = row["network"]
            remote = row["remote"]
            pending = _PENDING_LAST_SEEN.get((self.path, key))
            if pending is not None and pending[0] == revision and pending[1] >= last_seen:
                last_seen = pending[1]
                device = pending[2] or device
                network = pending[3]
                remote = pending[4]
            rows.append({
                "id": row["id"], "device": _current_device(device), "network": network, "remote": remote,
                "created_at": row["created_at"], "last_seen": last_seen, "expires": row["expires"],
                "legacy": row["legacy"], "current": key == current,
            })
        return sorted(rows, key=lambda row: (not row["current"], -row["last_seen"]))

    def revoke(self, revision: str, *, session_id: str = "", keep: str = "") -> int:
        """撤销一行（`session_id`）或除 `keep` 以外的全部；返回撤销了几台。"""
        if session_id and not _ID.fullmatch(session_id):
            return 0
        removed = []

        def change(data, now):
            for key, row in list(data["sessions"].items()):
                if (row["id"] == session_id) if session_id else key != keep:
                    del data["sessions"][key]
                    removed.append(key)
                    if row["legacy"]:
                        data["revoked"][key] = row["expires"]
            return bool(removed)
        self._update(revision, change, authoritative=False)
        if removed:
            with _CACHE_LOCK:
                for key in removed:
                    _PENDING_LAST_SEEN.pop((self.path, key), None)
            invalidate_auth_cache(self.path.parent)
        return len(removed)

    def reset(self, revision: str) -> None:
        self._update(revision, lambda data, now: data.update(_empty(revision)), authoritative=True)
        with _CACHE_LOCK:
            for key in [k for k in _PENDING_LAST_SEEN if k[0] == self.path]:
                _PENDING_LAST_SEEN.pop(key, None)
        invalidate_auth_cache(self.path.parent)
