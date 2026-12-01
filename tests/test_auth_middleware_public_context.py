import pytest
from starlette.requests import Request
from starlette.responses import Response

from landppt.auth import middleware as auth_middleware_module
from landppt.auth.middleware import AuthMiddleware


class _FakeUser:
    def __init__(self, user_id: int = 1, is_admin: bool = False):
        self.id = user_id
        self.is_admin = is_admin


class _FakeAuthService:
    def __init__(self, user=None):
        self.user = user
        self.session_calls = []
        self.api_key_calls = []

    def get_user_by_api_key(self, db, api_key):
        self.api_key_calls.append(api_key)
        return None

    def get_user_by_session(self, db, session_id):
        self.session_calls.append(session_id)
        return self.user


def _build_request(path: str, cookie: str = "") -> Request:
    headers = []
    if cookie:
        headers.append((b"cookie", cookie.encode("utf-8")))

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    return Request(scope)


async def _fake_cached_session_none(session_id):
    return None


async def _fake_call_next(request: Request) -> Response:
    return Response(content="ok", media_type="text/plain")


def _fake_get_db():
    yield object()


@pytest.mark.asyncio
async def test_public_page_populates_request_state_user_when_session_is_valid(
    monkeypatch,
):
    middleware = AuthMiddleware()
    middleware.auth_service = _FakeAuthService(user=_FakeUser(user_id=7))
    monkeypatch.setattr(
        middleware, "_get_user_from_session_cache", _fake_cached_session_none
    )
    monkeypatch.setattr(auth_middleware_module, "get_db", _fake_get_db)

    request = _build_request("/sponsors", "session_id=valid-session")
    response = await middleware(request, _fake_call_next)

    assert response.status_code == 200
    assert request.state.user is not None
    assert request.state.user.id == 7
    assert middleware.auth_service.session_calls == ["valid-session"]


@pytest.mark.asyncio
async def test_public_page_skips_optional_auth_for_static_assets(monkeypatch):
    middleware = AuthMiddleware()
    middleware.auth_service = _FakeAuthService(user=_FakeUser(user_id=9))
    monkeypatch.setattr(
        middleware, "_get_user_from_session_cache", _fake_cached_session_none
    )
    monkeypatch.setattr(auth_middleware_module, "get_db", _fake_get_db)

    request = _build_request("/static/images/logo.png", "session_id=valid-session")
    response = await middleware(request, _fake_call_next)

    assert response.status_code == 200
    assert request.state.user is None
    assert middleware.auth_service.session_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path", ["/api/global-master-templates/packages", "/dashboard"]
)
async def test_authenticated_route_errors_are_not_reported_as_auth_errors(
    monkeypatch, path
):
    from landppt.auth.request_context import current_base_url, current_user_id

    middleware = AuthMiddleware()

    async def cached_user(session_id):
        return _FakeUser(user_id=7)

    monkeypatch.setattr(middleware, "_get_user_from_session_cache", cached_user)
    error = RuntimeError("template_kind column is missing")
    seen_user_ids = []

    async def failing_route(request):
        seen_user_ids.append(current_user_id.get())
        raise error

    previous_user_id = current_user_id.get()
    previous_base_url = current_base_url.get()
    request = _build_request(path, "session_id=valid-session")
    with pytest.raises(RuntimeError) as raised:
        await middleware(request, failing_route)
    assert raised.value is error
    assert seen_user_ids == [7]
    assert current_user_id.get() == previous_user_id
    assert current_base_url.get() == previous_base_url


@pytest.mark.asyncio
async def test_auth_resolution_failure_keeps_auth_error_response(monkeypatch):
    middleware = AuthMiddleware()
    monkeypatch.setattr(
        middleware, "_get_user_from_session_cache", _fake_cached_session_none
    )

    def unavailable_database():
        raise RuntimeError("auth database is unavailable")

    monkeypatch.setattr(auth_middleware_module, "get_db", unavailable_database)
    response = await middleware(
        _build_request(
            "/api/global-master-templates/packages", "session_id=valid-session"
        ),
        _fake_call_next,
    )
    assert response.status_code == 500
    assert b"Authentication error" in response.body


@pytest.mark.asyncio
async def test_anonymous_request_does_not_open_database(monkeypatch):
    middleware = AuthMiddleware()

    def database_must_not_be_used():
        raise AssertionError("anonymous requests must not touch the database")

    monkeypatch.setattr(auth_middleware_module, "get_db", database_must_not_be_used)

    response = await middleware(_build_request("/dashboard"), _fake_call_next)

    assert response.status_code == 302
    assert response.headers["location"] == "/auth/login"


@pytest.mark.asyncio
async def test_session_database_lookup_runs_off_event_loop_thread(monkeypatch):
    import threading

    loop_thread = threading.get_ident()
    lookup_threads = []

    class _ThreadRecordingAuthService(_FakeAuthService):
        def get_user_by_session(self, db, session_id):
            lookup_threads.append(threading.get_ident())
            return super().get_user_by_session(db, session_id)

    middleware = AuthMiddleware()
    middleware.auth_service = _ThreadRecordingAuthService(user=_FakeUser(user_id=3))
    monkeypatch.setattr(
        middleware, "_get_user_from_session_cache", _fake_cached_session_none
    )
    monkeypatch.setattr(auth_middleware_module, "get_db", _fake_get_db)

    request = _build_request("/dashboard", "session_id=valid-session")
    response = await middleware(request, _fake_call_next)

    assert response.status_code == 200
    assert request.state.user.id == 3
    assert lookup_threads and lookup_threads[0] != loop_thread
