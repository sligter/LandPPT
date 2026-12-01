"""
Shared outbound HTTP session (aiohttp) with connection reuse.

Creating a new ``aiohttp.ClientSession`` per call pays a fresh TCP + TLS handshake
every time and throws the connection pool away. ``shared_http_session`` hands out a
view over one long-lived session per event loop instead, so keep-alive connections
are reused across calls.

Usage mirrors the old pattern::

    async with shared_http_session(timeout=aiohttp.ClientTimeout(total=30)) as session:
        async with session.post(url, json=payload) as resp:
            ...

The view applies the given default ``timeout``/``headers`` to each request and does
not close the underlying session on exit. Cookies are never stored, so state cannot
leak between users or providers sharing the session.
"""

from __future__ import annotations

import asyncio
import logging
import os
import weakref
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Mapping, Optional

import aiohttp

logger = logging.getLogger(__name__)

_sessions: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, aiohttp.ClientSession]" = (
    weakref.WeakKeyDictionary()
)


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def _new_session() -> aiohttp.ClientSession:
    connector = aiohttp.TCPConnector(
        # 0 = unlimited, matching the old per-call sessions; set to cap total sockets.
        limit=_env_int("LANDPPT_HTTP_POOL_LIMIT", 0),
        limit_per_host=_env_int("LANDPPT_HTTP_POOL_LIMIT_PER_HOST", 0),
        ttl_dns_cache=300,
    )
    return aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar())


def get_shared_aiohttp_session() -> aiohttp.ClientSession:
    """Return the shared session for the running event loop, creating it if needed."""
    loop = asyncio.get_running_loop()
    session = _sessions.get(loop)
    if session is None or session.closed:
        session = _new_session()
        _sessions[loop] = session
    return session


class SharedSessionView:
    """Request-only facade over the shared session with per-use defaults."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        timeout: Optional[aiohttp.ClientTimeout] = None,
        headers: Optional[Mapping[str, str]] = None,
    ):
        self._session = session
        self._timeout = timeout
        self._headers = dict(headers) if headers else None

    def request(self, method: str, url: Any, **kwargs: Any):
        if self._timeout is not None and kwargs.get("timeout") is None:
            kwargs["timeout"] = self._timeout
        if self._headers:
            merged = dict(self._headers)
            merged.update(kwargs.get("headers") or {})
            kwargs["headers"] = merged
        return self._session.request(method, url, **kwargs)

    def get(self, url: Any, **kwargs: Any):
        return self.request("GET", url, **kwargs)

    def post(self, url: Any, **kwargs: Any):
        return self.request("POST", url, **kwargs)

    def put(self, url: Any, **kwargs: Any):
        return self.request("PUT", url, **kwargs)

    def patch(self, url: Any, **kwargs: Any):
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: Any, **kwargs: Any):
        return self.request("DELETE", url, **kwargs)

    def options(self, url: Any, **kwargs: Any):
        return self.request("OPTIONS", url, **kwargs)

    def head(self, url: Any, **kwargs: Any):
        # aiohttp's ClientSession.head() does not follow redirects by default.
        kwargs.setdefault("allow_redirects", False)
        return self.request("HEAD", url, **kwargs)


def shared_sessions_enabled() -> bool:
    """Kill switch: LANDPPT_HTTP_SHARED_SESSION=false restores one session per call."""
    return os.getenv("LANDPPT_HTTP_SHARED_SESSION", "true").strip().lower() not in ("0", "false", "no", "off")


@asynccontextmanager
async def shared_http_session(
    timeout: Optional[aiohttp.ClientTimeout] = None,
    headers: Optional[Mapping[str, str]] = None,
) -> AsyncIterator[Any]:
    """Drop-in replacement for ``async with aiohttp.ClientSession(timeout=..., headers=...)``."""
    if not shared_sessions_enabled():
        kwargs: dict = {}
        if timeout is not None:
            kwargs["timeout"] = timeout
        if headers:
            kwargs["headers"] = headers
        async with aiohttp.ClientSession(**kwargs) as session:
            yield session
        return

    yield SharedSessionView(get_shared_aiohttp_session(), timeout=timeout, headers=headers)


async def close_shared_http_sessions() -> None:
    """Close the session bound to the running loop (call on app/worker shutdown)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    session = _sessions.pop(loop, None)
    if session is not None and not session.closed:
        try:
            await session.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to close shared HTTP session: %s", exc)
