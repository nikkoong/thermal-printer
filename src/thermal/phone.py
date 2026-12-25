"""Phone access: a second listener on the local network, guarded by a pairing key.

The main service stays on 127.0.0.1.  When phone access is on, the same app is also served on
the next port up, on all interfaces.  Requests from this computer need no key; anything else
must present the key, which the phone gets by scanning a QR code.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import ipaddress
import secrets
import socket
import subprocess
import sys
from functools import lru_cache
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlencode

import uvicorn
from starlette.datastructures import Headers
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import Config

COOKIE = "thermal_key"
HEADER = "x-thermal-key"
_LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}
_LOCAL_FLAG = "thermal_local"

_LOCKED_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Thermal</title><style>
:root{color-scheme:light dark}body{margin:0;min-height:100vh;display:grid;place-content:center;
text-align:center;padding:32px;font:17px/1.45 -apple-system,system-ui,sans-serif}
h1{font-size:22px;margin:0 0 8px}p{margin:0;opacity:.6;max-width:320px}</style>
<h1>Pair this phone</h1>
<p>On the computer connected to your printer, open Thermal, click the phone icon, and scan the code.</p>
"""


def new_key() -> str:
    return secrets.token_urlsafe(24)


def ensure_key(config: Config) -> str:
    if not config.access_key:
        config.access_key = new_key()
        config.save_values({"access_key": config.access_key})
    return config.access_key


def is_exposed(config: Config) -> bool:
    """True when the main listener itself is reachable from other devices."""
    if config.api_host in _LOOPBACK_NAMES:
        return False
    try:
        return not ipaddress.ip_address(config.api_host).is_loopback
    except ValueError:
        return True


def phone_port(config: Config) -> int:
    return config.api_port if is_exposed(config) else config.api_port + 1


def _lan_address() -> str | None:
    # Connecting a UDP socket sends nothing; it only asks the OS which interface it would use.
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))
        address = probe.getsockname()[0]
        if not ipaddress.ip_address(address).is_loopback:
            return address
    return None


@lru_cache(maxsize=1)
def _bonjour_name() -> str | None:
    """The Mac's ``name.local``, which keeps working when its IP address changes."""
    if sys.platform != "darwin":
        return None
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        name = subprocess.check_output(
            ["scutil", "--get", "LocalHostName"], text=True, timeout=3
        ).strip()
        if name:
            return f"{name}.local"
    return None


def phone_urls(config: Config) -> list[str]:
    """Pairing links, best first."""
    query = urlencode({"key": ensure_key(config)})
    hosts = [host for host in (_bonjour_name(), _lan_address()) if host]
    return [f"http://{host}:{phone_port(config)}/?{query}" for host in hosts]


def is_local(scope: Scope) -> bool:
    return bool(scope.get(_LOCAL_FLAG))


def _hostname(headers: Headers) -> str:
    host = headers.get("host", "")
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0].lower()


class AccessMiddleware:
    """Let this computer in; ask everyone else for the pairing key."""

    def __init__(self, app: ASGIApp, config: Config) -> None:
        self.app = app
        self.config = config

    def _valid(self, candidate: str | None) -> bool:
        key = self.config.access_key
        return bool(key and candidate) and hmac.compare_digest(
            candidate.encode(), key.encode()
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "lifespan":
                await self.app(scope, receive, send)
            return  # The app has no websocket routes.

        headers = Headers(scope=scope)
        client = (scope.get("client") or ("", 0))[0]
        # Checking the Host header too means a reverse proxy or a DNS-rebinding page, which
        # both connect from 127.0.0.1, do not count as this computer.
        local = client in {"127.0.0.1", "::1"} and _hostname(headers) in _LOOPBACK_NAMES
        scope[_LOCAL_FLAG] = local
        if local:
            await self.app(scope, receive, send)
            return

        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        if scope["method"] == "GET" and self._valid(query.get("key", [""])[0]):
            response = RedirectResponse("/", status_code=303)
            response.set_cookie(
                COOKIE,
                self.config.access_key or "",
                max_age=365 * 24 * 3600,
                httponly=True,
                samesite="lax",
            )
            await response(scope, receive, send)
            return

        cookie = SimpleCookie(headers.get("cookie", "")).get(COOKIE)
        if self._valid(headers.get(HEADER)) or self._valid(cookie.value if cookie else None):
            await self.app(scope, receive, send)
            return

        if scope["path"].startswith("/api/"):
            denied = JSONResponse(
                {"detail": "This device is not paired. Scan the code in Thermal again."},
                status_code=401,
            )
        else:
            denied = HTMLResponse(_LOCKED_PAGE, status_code=401)
        await denied(scope, receive, send)


class _BackgroundServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):
        # The main server owns Ctrl-C.
        yield


class PhoneServer:
    """The extra network listener, which can be switched on and off while running."""

    def __init__(self, app: ASGIApp, config: Config) -> None:
        self.app = app
        self.config = config
        self._server: _BackgroundServer | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        ensure_key(self.config)
        if self.running or is_exposed(self.config):
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", phone_port(self.config)))
        except OSError:
            sock.close()
            raise
        self._server = _BackgroundServer(
            uvicorn.Config(
                self.app,
                lifespan="off",
                log_level="warning",
                proxy_headers=False,
                timeout_graceful_shutdown=2,
            )
        )
        self._task = asyncio.create_task(self._server.serve(sockets=[sock]))

    async def stop(self) -> None:
        if self._server is not None and self._task is not None:
            self._server.should_exit = True
            await self._task
        self._server = None
        self._task = None
