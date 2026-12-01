import aiohttp
import pytest

from landppt.utils import http_clients


@pytest.fixture
def shared_sessions_on(monkeypatch):
    monkeypatch.setenv("LANDPPT_HTTP_SHARED_SESSION", "true")


@pytest.mark.asyncio
async def test_shared_session_is_reused_and_survives_context_exit(shared_sessions_on):
    async with http_clients.shared_http_session() as first:
        pass
    async with http_clients.shared_http_session(timeout=aiohttp.ClientTimeout(total=5)) as second:
        pass

    session = http_clients.get_shared_aiohttp_session()
    try:
        assert first._session is session
        assert second._session is session
        assert not session.closed
        assert isinstance(session.cookie_jar, aiohttp.DummyCookieJar)
    finally:
        await http_clients.close_shared_http_sessions()
    assert session.closed


@pytest.mark.asyncio
async def test_view_applies_default_timeout_and_headers(shared_sessions_on, monkeypatch):
    calls = []

    class _RecordingSession:
        closed = False

        def request(self, method, url, **kwargs):
            calls.append((method, url, kwargs))
            return "ctx"

    monkeypatch.setattr(http_clients, "get_shared_aiohttp_session", lambda: _RecordingSession())
    default_timeout = aiohttp.ClientTimeout(total=7)
    override_timeout = aiohttp.ClientTimeout(total=1)

    async with http_clients.shared_http_session(
        timeout=default_timeout, headers={"A": "1", "B": "session"}
    ) as session:
        assert session.post("u1", json={}, headers={"B": "request"}) == "ctx"
        session.get("u2", timeout=override_timeout)
        session.head("u3")

    assert calls[0] == ("POST", "u1", {"json": {}, "headers": {"A": "1", "B": "request"}, "timeout": default_timeout})
    assert calls[1][2]["timeout"] is override_timeout
    assert calls[2][0] == "HEAD" and calls[2][2]["allow_redirects"] is False


@pytest.mark.asyncio
async def test_kill_switch_uses_a_fresh_session_per_call(monkeypatch):
    monkeypatch.setenv("LANDPPT_HTTP_SHARED_SESSION", "false")

    async with http_clients.shared_http_session(timeout=aiohttp.ClientTimeout(total=3)) as session:
        assert isinstance(session, aiohttp.ClientSession)
        assert session.timeout.total == 3
    assert session.closed
