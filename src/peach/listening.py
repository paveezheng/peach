"""服务监听：IPv4/IPv6 双栈套接字，以及只放行局域网 IPv6 的连接边界。"""
from __future__ import annotations

import errno
import importlib.util
import ipaddress
import json
import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

import ifaddr

from .user_messages import message_fields


LOGGER = logging.getLogger(__name__)

#: 长连接保活时长（秒）：大于 10 秒空闲节拍与常见浏览停顿，消除 uvicorn 默认 5 秒断连重建 TLS 握手。
DEFAULT_KEEP_ALIVE_SECONDS = 65
#: HTTP/2 单连接最大并发流数（浏览 60–120 张卡片缩略图无队头阻塞）。
DEFAULT_H2_MAX_STREAMS = 200

#: 这两个监听地址都表示「所有网卡」，统一绑成双栈。
ANY_HOSTS = frozenset({"0.0.0.0", "::", "[::]"})
#: 本机网卡前缀的缓存时间。换网络或拿到新前缀后，最多这么久才认得出新邻居。
PREFIX_SECONDS = 20.0
#: ULA（RFC 4193），家用路由器常给局域网分这一段，不会路由到公网。
UNIQUE_LOCAL = ipaddress.ip_network("fc00::/7")
#: 表示「这台机器没有可用 IPv6」的错误码；Windows 的 Winsock 码与 POSIX 不同，两套都认。
_NO_IPV6 = frozenset(code for name in (
    "EAFNOSUPPORT", "EADDRNOTAVAIL", "EPROTONOSUPPORT", "WSAEAFNOSUPPORT", "WSAEADDRNOTAVAIL",
) if (code := getattr(errno, name, None)) is not None)


def ipv6_unavailable(exc: OSError) -> bool:
    return exc.errno in _NO_IPV6


def _parse(host: str):
    text = (host or "").strip().lower()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def is_loopback(host: str) -> bool:
    """`localhost` 与任一回环地址（含方括号写法）都算本机。"""
    if (host or "").strip().lower() == "localhost":
        return True
    address = _parse(host)
    return bool(address and address.is_loopback)


def loopback_origin_host(host: str) -> str:
    """托盘与健康检查访问本机服务时用的主机：只监听 `::1` 时走 IPv6 回环，其余走 IPv4。"""
    address = _parse(host)
    return "[::1]" if address is not None and address.version == 6 and address.is_loopback else "127.0.0.1"


def bind(host: str, port: int, *, ipv4_only: bool = False) -> tuple[socket.socket, bool]:
    """绑好监听套接字，返回套接字与是否接收 IPv6 连接。

    「所有网卡」绑一个双栈 `::` 套接字，IPv4 连接以 `::ffff:a.b.c.d` 进来；系统或容器
    关掉了 IPv6、或调用方要求 `ipv4_only` 时绑 `0.0.0.0`。uvicorn 自己按 `host` 只建一个
    单栈套接字，asyncio 还会给 IPv6 套接字强制打开 `IPV6_V6ONLY`，所以由这里建好再交给它。
    """
    if host.strip() in ANY_HOSTS:
        if not ipv4_only and socket.has_dualstack_ipv6():
            if port:
                # macOS 等 BSD 系统允许带 SO_REUSEADDR 的 `::` 叠在别人的 `0.0.0.0` 上，IPv4
                # 连接仍归对方。先按旧行为试绑一次 IPv4，端口被占就在这里报错。
                socket.create_server(("0.0.0.0", port)).close()
            try:
                return _inheritable(socket.create_server(
                    ("::", port), family=socket.AF_INET6, dualstack_ipv6=True)), True
            except OSError as exc:
                # 端口被占、权限不够换成 IPv4 也一样失败；只有地址族不可用才退回。
                if not ipv6_unavailable(exc):
                    raise
                LOGGER.info("IPv6 listening unavailable (%s); listening on IPv4 only", exc)
        return _inheritable(socket.create_server(("0.0.0.0", port))), False
    address = _parse(host)
    if address is None:
        family = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][0]
        target = (host, port)
    else:
        family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
        target = (str(address), port)
    return _inheritable(socket.create_server(target, family=family)), family == socket.AF_INET6


def _inheritable(sock: socket.socket) -> socket.socket:
    sock.set_inheritable(True)
    return sock


def _unmapped(pair):
    if not pair:
        return pair
    address = _parse(str(pair[0]))
    if address is not None and address.version == 6 and address.ipv4_mapped is not None:
        return (str(address.ipv4_mapped), *pair[1:])
    return pair


def local_ipv6_networks() -> tuple[ipaddress.IPv6Network, ...]:
    """本机各网卡上的 IPv6 前缀，按 /64 归并。

    Windows 把临时地址和 DHCPv6 地址报成 /128；同一链路上的邻居仍在它的 /64 里。
    """
    networks = set()
    for adapter in ifaddr.get_adapters():
        for entry in adapter.ips:
            if not entry.is_IPv6:
                continue
            address = ipaddress.IPv6Address(entry.ip[0].split("%", 1)[0])
            if address.is_loopback or address.is_link_local:
                continue
            prefix = min(entry.network_prefix, 64)
            networks.add(ipaddress.IPv6Network(f"{address}/{prefix}", strict=False))
    return tuple(sorted(networks))


def configured_ipv6_networks(text: str) -> tuple[ipaddress.IPv6Network, ...]:
    """`PEACH_LAN_IPV6_PREFIXES` 里逗号分隔的额外局域网前缀。

    Docker 开了 IPv6 的网络里，容器自己的前缀是 Docker 分配的 ULA，宿主机局域网的
    前缀不在网卡上，需要在这里写明。
    """
    networks = []
    for item in text.split(","):
        if not item.strip():
            continue
        try:
            network = ipaddress.ip_network(item.strip(), strict=False)
        except ValueError:
            raise ValueError(f"PEACH_LAN_IPV6_PREFIXES: {item.strip()} is not an IPv6 prefix") from None
        if network.version != 6:
            raise ValueError(f"PEACH_LAN_IPV6_PREFIXES: {item.strip()} is not an IPv6 prefix")
        networks.append(network)
    return tuple(networks)


class LanBoundary:
    """连接层的入口：还原 IPv4 映射地址，拒绝来自局域网以外的 IPv6 连接。

    IPv4 走家用 NAT，外网进不来；IPv6 地址则是全球可路由的，路由器放行就能直连。
    所以 IPv6 只收回环、链路本地、ULA 与本机网卡同前缀的邻居，其余一律 403。判据是
    TCP 连接的真实来源，必须放在代理头改写之前：Tunnel 的边缘头会把来源换成公网访客。
    """

    def __init__(self, app, networks: Callable[[], tuple] = local_ipv6_networks,
                 refresh_seconds: float = PREFIX_SECONDS, extra: tuple = ()) -> None:
        self.app = app
        self._networks = networks
        self._extra = extra
        self._refresh_seconds = refresh_seconds
        self._cached: tuple = ()
        self._stamp = float("-inf")
        self._lock = threading.Lock()

    def _local_networks(self, *, fresh: bool = False) -> tuple:
        with self._lock:
            now = time.monotonic()
            if fresh or now - self._stamp >= self._refresh_seconds:
                try:
                    self._cached = self._networks()
                except OSError:
                    LOGGER.warning("Could not read local IPv6 prefixes", exc_info=True)
                self._stamp = now
            return self._cached

    def allows(self, host: str) -> bool:
        address = _parse(host)
        if address is None or address.version == 4:
            return True
        if address.is_loopback or address.is_link_local or address in UNIQUE_LOCAL:
            return True
        if any(address in network for network in self._extra):
            return True
        if any(address in network for network in self._local_networks()):
            return True
        # 刚换网络时缓存里还是旧前缀，拒绝之前重读一次。
        return any(address in network for network in self._local_networks(fresh=True))

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        scope["client"] = _unmapped(scope.get("client"))
        scope["server"] = _unmapped(scope.get("server"))
        client = scope.get("client")
        if client and not self.allows(str(client[0])):
            LOGGER.warning("Refused IPv6 connection from outside the local network: %s", client[0])
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            body = json.dumps(message_fields("api.listening.outsideLan", key="error"), ensure_ascii=False).encode()
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"application/json; charset=utf-8"),
                                    (b"content-length", str(len(body)).encode()),
                                    (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


def _real_socket_fd(sock: object) -> int | None:
    if not isinstance(sock, socket.socket):
        return None
    try:
        fd = sock.fileno()
    except OSError:
        return None
    return fd if isinstance(fd, int) and fd >= 0 else None


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def preferred_loop_factory():
    """在 POSIX 上优先选用 uvloop、在 Windows 上优先选用 winloop，不可用时退回标准 asyncio。"""
    if os.name == "nt":
        try:
            import winloop  # type: ignore[import-not-found]
            return winloop.new_event_loop
        except ImportError:
            return None
    try:
        import uvloop
        return uvloop.new_event_loop
    except ImportError:
        return None


def select_server_backend(*, sock: object, tls: bool, preference: str | None = None) -> str:
    """选择 ASGI 运行时：优先 Rust Granian（HTTP/2 + HTTP/1.1），依次回退 Hypercorn（TLS h2）与 Uvicorn。"""
    if _real_socket_fd(sock) is None:
        return "uvicorn"
    pref = (preference if preference is not None else os.environ.get("PEACH_ASGI_SERVER", "auto")).strip().lower()
    if pref == "uvicorn":
        return "uvicorn"
    if pref == "hypercorn":
        return "hypercorn" if _has_module("hypercorn") else "uvicorn"
    if pref == "granian":
        if os.name != "nt" and _has_module("granian"):
            return "granian"
        if tls and _has_module("hypercorn"):
            return "hypercorn"
        return "uvicorn"
    # auto 模式：POSIX 实套接字优先 Rust Granian；Windows 或缺失时 TLS 走 Hypercorn HTTP/2，其余走 Uvicorn。
    if os.name != "nt" and _has_module("granian"):
        return "granian"
    if tls and _has_module("hypercorn"):
        return "hypercorn"
    return "uvicorn"


def build_granian_server(wrapped_app, sock: socket.socket, *, keep_alive: int = DEFAULT_KEEP_ALIVE_SECONDS, **options):
    """构造挂载在已绑定双栈套接字上的嵌入式 Rust Granian 服务器（HTTP/1.1 + HTTP/2 auto）。"""
    from granian.constants import HTTPModes, Interfaces, SSLProtocols
    from granian.http import HTTP1Settings, HTTP2Settings
    from granian.net import SocketHolder
    from granian.server.embed import Server as EmbedServer

    ssl_certfile = options.get("ssl_certfile")
    ssl_keyfile = options.get("ssl_keyfile")
    host = str(sock.getsockname()[0])
    port = int(sock.getsockname()[1])
    dup_fd = os.dup(sock.fileno())

    class _PreboundGranianServer(EmbedServer):
        def _init_shared_socket(self):
            self._shd = SocketHolder(dup_fd, False)
            self._sfd = self._shd.get_fd()
            self._ssp = None

    http1 = HTTP1Settings(keep_alive=True, header_read_timeout=max(30000, keep_alive * 1000))
    http2 = HTTP2Settings(
        adaptive_window=True,
        max_concurrent_streams=DEFAULT_H2_MAX_STREAMS,
        keep_alive_interval=30,
        keep_alive_timeout=20,
    )
    return _PreboundGranianServer(
        wrapped_app,
        address=host,
        port=port,
        interface=Interfaces.ASGI,
        http=HTTPModes.auto,
        http1_settings=http1,
        http2_settings=http2,
        ssl_cert=Path(ssl_certfile) if ssl_certfile else None,
        ssl_key=Path(ssl_keyfile) if ssl_keyfile else None,
        ssl_protocol_min=SSLProtocols.tls12,
        log_enabled=bool(options.get("log_enabled", False)),
    )


def build_hypercorn_config(sock: socket.socket, *, keep_alive: int = DEFAULT_KEEP_ALIVE_SECONDS, **options):
    """构造支持 HTTP/2 ALPN (`h2`) 与 65 秒长连接的 Hypercorn 配置。"""
    import hypercorn.config

    config = hypercorn.config.Config()
    if os.name != "nt":
        config.bind = [f"fd://{os.dup(sock.fileno())}"]
    else:
        host = str(sock.getsockname()[0])
        port = int(sock.getsockname()[1])
        config.bind = [f"[{host}]:{port}" if ":" in host else f"{host}:{port}"]
    config.alpn_protocols = ["h2", "http/1.1"]
    config.keep_alive_timeout = float(keep_alive)
    config.h2_max_concurrent_streams = DEFAULT_H2_MAX_STREAMS
    if options.get("ssl_certfile"):
        config.certfile = str(options["ssl_certfile"])
    if options.get("ssl_keyfile"):
        config.keyfile = str(options["ssl_keyfile"])
    config.accesslog = None
    return config


def _serve_granian(wrapped_app, sock: socket.socket, *, keep_alive: int, options: dict) -> None:
    import asyncio
    import functools
    import signal

    from . import startup_diagnostics
    from .error_reporting import asyncio_handler

    server = build_granian_server(wrapped_app, sock, keep_alive=keep_alive, **options)
    if startup_diagnostics.active():
        def _record_ready():
            startup_diagnostics.finish("completed")
        server.on_startup(_record_ready)

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(functools.partial(asyncio_handler, uvicorn_server=None))
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, server.stop)
            except (NotImplementedError, RuntimeError):
                pass
        await server.serve()

    try:
        asyncio.run(run(), loop_factory=preferred_loop_factory())
    except KeyboardInterrupt:
        pass


def _serve_hypercorn(wrapped_app, sock: socket.socket, *, keep_alive: int, options: dict) -> None:
    import asyncio
    import functools
    import signal

    import hypercorn.asyncio

    from . import startup_diagnostics
    from .error_reporting import asyncio_handler

    config = build_hypercorn_config(sock, keep_alive=keep_alive, **options)

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(functools.partial(asyncio_handler, uvicorn_server=None))
        stop_event = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except (NotImplementedError, RuntimeError):
                pass
        if startup_diagnostics.active():
            startup_diagnostics.finish("completed")
        await hypercorn.asyncio.serve(wrapped_app, config, shutdown_trigger=stop_event.wait)

    try:
        asyncio.run(run(), loop_factory=preferred_loop_factory())
    except KeyboardInterrupt:
        pass


def _serve_uvicorn(wrapped_app, sock: socket.socket, *, keep_alive: int, options: dict) -> None:
    import asyncio
    import functools

    import uvicorn

    from . import startup_diagnostics
    from .error_reporting import asyncio_handler

    uvicorn_options = dict(options)
    uvicorn_options.setdefault("timeout_keep_alive", keep_alive)
    config = uvicorn.Config(
        wrapped_app,
        host=str(sock.getsockname()[0]), port=int(sock.getsockname()[1]),
        workers=1, proxy_headers=False, **uvicorn_options,
    )
    if startup_diagnostics.active():
        class RecordedServer(uvicorn.Server):
            async def startup(self, sockets=None):
                with startup_diagnostics.stage("web_startup") as outcome:
                    await super().startup(sockets=sockets)
                    if not self.started:
                        outcome("failed")
                startup_diagnostics.finish("completed" if self.started else "failed")

        server = RecordedServer(config)
    else:
        server = uvicorn.Server(config)

    async def run():
        asyncio.get_running_loop().set_exception_handler(
            functools.partial(asyncio_handler, uvicorn_server=server))
        await server.serve(sockets=[sock])

    loop_factory = config.get_loop_factory()
    if loop_factory is None and isinstance(uvicorn.Config, type) and isinstance(config, uvicorn.Config):
        loop_factory = preferred_loop_factory()
    try:
        asyncio.run(run(), loop_factory=loop_factory)
    except KeyboardInterrupt:
        pass
    if not server.started:
        raise SystemExit(uvicorn.config.STARTUP_FAILURE)


def serve(app, sock: socket.socket, **options) -> None:
    """在 `bind` 绑好的套接字上运行 ASGI 应用。

    优先选用支持 HTTP/2（`h2`）与 HTTP/1.1 的 Rust Granian + uvloop/winloop，
    在不支持嵌入套接字交接或不可用时依次平滑回退到 Hypercorn（TLS ALPN `h2`）与 Uvicorn（65 秒保活）。
    保留 `LanBoundary`、`ProxyHeadersMiddleware` 与 `error_reporting.asyncio_handler` 重监听语义。
    """
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    try:
        extra = configured_ipv6_networks(os.environ.get("PEACH_LAN_IPV6_PREFIXES", ""))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    # 代理头在连接边界之内处理，保持默认只信任 127.0.0.1 的口径。
    trusted = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")
    wrapped_app = LanBoundary(ProxyHeadersMiddleware(app, trusted_hosts=trusted), extra=extra)
    keep_alive = int(options.pop("timeout_keep_alive", DEFAULT_KEEP_ALIVE_SECONDS))
    tls = bool(options.get("ssl_certfile") and options.get("ssl_keyfile"))
    backend = select_server_backend(sock=sock, tls=tls)

    if backend == "granian":
        try:
            _serve_granian(wrapped_app, sock, keep_alive=keep_alive, options=options)
            return
        except Exception:
            LOGGER.warning("Granian embedded server failed; falling back to next ASGI backend", exc_info=True)
            backend = "hypercorn" if (tls and _has_module("hypercorn")) else "uvicorn"

    if backend == "hypercorn":
        try:
            _serve_hypercorn(wrapped_app, sock, keep_alive=keep_alive, options=options)
            return
        except Exception:
            LOGGER.warning("Hypercorn server failed; falling back to Uvicorn", exc_info=True)

    _serve_uvicorn(wrapped_app, sock, keep_alive=keep_alive, options=options)
