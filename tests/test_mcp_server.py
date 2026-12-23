import asyncio
import base64
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from landppt import main
from landppt.api import landppt_api
from landppt.api.mcp_operations import Operations, _result
from landppt.auth import middleware
from landppt.auth.request_context import current_user_id
from landppt.core.config import app_config
from landppt.services import background_tasks

URL = "http://localhost:8000/mcp"


@pytest.fixture
def anyio_backend():
    # SDK lifespan and teardown must run in the same AnyIO task.
    return "asyncio"


@pytest.fixture
async def http(monkeypatch):
    monkeypatch.setattr(main, "startup_event", AsyncMock())
    monkeypatch.setattr(main, "shutdown_event", AsyncMock())
    monkeypatch.setattr(app_config, "mcp_hosts", "ppt.example.org")

    def iter_db():
        yield None

    monkeypatch.setattr(middleware, "get_db", iter_db)

    def resolve(db, key):
        if key in {"alice", "bob"}:
            return SimpleNamespace(id=1 if key == "alice" else 2, is_admin=False)

    monkeypatch.setattr(
        main.auth_middleware.auth_service, "get_user_by_api_key", resolve
    )
    monkeypatch.setattr(
        main.auth_middleware,
        "_get_user_from_session_cache",
        AsyncMock(return_value=resolve(None, "alice")),
    )
    async with main.app.router.lifespan_context(main.app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app)
        ) as http:
            yield http


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
async def test_key_only_transport_and_host_origin_checks(http, path):
    url = f"http://localhost:8000{path}"
    for headers in ({}, {"Cookie": "session_id=valid"}, {"X-API-Key": "invalid"}):
        response = await http.post(url, headers=headers, json={})
        assert response.status_code == 401
    http.headers["X-API-Key"] = "alice"
    bad_host = await http.post(f"http://untrusted.example{path}", json={})
    assert bad_host.status_code == 421
    bad_origin = await http.post(
        url, headers={"Origin": "https://untrusted.example"}, json={}
    )
    assert bad_origin.status_code == 403
    # The HTTPS proxy sends HTTP upstream. A working alias must not redirect.
    response = await http.post(
        f"http://ppt.example.org{path}",
        headers={
            "Origin": "https://ppt.example.org",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )
    assert response.status_code == 200
    assert "location" not in response.headers
    assert response.json()["result"]["tools"]


@pytest.mark.anyio
async def test_sdk_discovery_and_upload(http, monkeypatch):
    async def process(path, filename):
        data = Path(path).read_bytes()
        return dict(
            filename=filename,
            size=len(data),
            type="txt",
            processed_content=data.decode(),
            message="ok",
        )

    monkeypatch.setattr(landppt_api.file_processor, "process_file", process)
    http.headers["Authorization"] = "Bearer alice"
    async with streamable_http_client(URL, http_client=http) as (read, write, _):
        async with ClientSession(read, write) as session:
            initialized = await session.initialize()
            assert initialized.serverInfo.name == "LandPPT"
            tools = {tool.name for tool in (await session.list_tools()).tools}
            assert {
                "landppt_generate",
                "landppt_get_task",
                "landppt_export",
                "landppt_call",
            } <= tools
            result = await session.call_tool(
                "landppt_search", {"keyword": "narration-video"}
            )
            assert result.structuredContent["total"] > 0
            result = await session.call_tool(
                "landppt_describe", {"operation": "POST /projects/create-and-confirm"}
            )
            spec = result.structuredContent
            ref = spec["requestBody"]["content"]["multipart/form-data"]["schema"][
                "$ref"
            ]
            fields = spec["components"]["schemas"][ref.split("/")[-1]]["properties"]
            assert {"content_mode", "file_upload", "topic"} <= fields.keys()
            result = await session.call_tool(
                "landppt_call",
                {
                    "operation": "POST /api/upload",
                    "files": [
                        {
                            "field": "file",
                            "filename": "a.txt",
                            "content_base64": base64.b64encode(b"example").decode(),
                        }
                    ],
                },
            )
            assert result.structuredContent["processed_content"] == "example"
            for operation, params in [
                ("GET /api/auth/api-keys", {}),
                ("GET /api/projects/{project_id}", {"project_id": "../config/all"}),
                (
                    "GET /api/global-master-templates/packages/{version_id}",
                    {"version_id": "settings"},
                ),
                ("DELETE /api/projects/{project_id}", {"project_id": "example"}),
                (
                    "POST /api/projects/{project_id}/share/generate",
                    {"project_id": "example"},
                ),
            ]:
                result = await session.call_tool(
                    "landppt_call", {"operation": operation, "path_params": params}
                )
                assert result.isError, operation


@pytest.mark.anyio
async def test_concurrent_clients_keep_identity_and_project_scope(http, monkeypatch):
    def service(owner):
        async def list_projects(**kwargs):
            await asyncio.sleep(0)
            assert kwargs["user_id"] == current_user_id.get() == owner
            return {
                "total": owner,
                "projects": [],
                "page": kwargs["page"],
                "page_size": kwargs["page_size"],
            }

        return SimpleNamespace(
            project_manager=SimpleNamespace(list_projects=list_projects)
        )

    monkeypatch.setattr(landppt_api, "get_ppt_service_for_user", service)

    async def call(headers):
        result = await http.post(
            URL,
            headers={**headers, "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "method": "tools/call",
                "id": 1,
                "params": {"name": "landppt_list_projects", "arguments": {"page": 3}},
            },
        )
        return result.json()["result"]["structuredContent"]

    alice, bob = await asyncio.gather(
        call({"X-API-Key": "alice"}),
        call({"Authorization": "Bearer bob", "Cookie": "session_id=valid"}),
    )
    assert alice["total"] == 1 and bob["total"] == 2
    assert alice["page"] == bob["page"] == 3


@pytest.mark.anyio
async def test_completed_export_link_respects_task_owner(http, monkeypatch):
    task = background_tasks.BackgroundTask(
        task_id="test-export",
        task_type="pdf_generation",
        status=background_tasks.TaskStatus.COMPLETED,
        metadata={"user_id": 1},
        result={"pdf_path": "private.pdf"},
    )
    manager = SimpleNamespace(get_task_async=AsyncMock(return_value=task))
    monkeypatch.setattr(background_tasks, "get_task_manager", lambda: manager)

    async def get_task(key):
        response = await http.post(
            URL,
            headers={"X-API-Key": key, "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "landppt_get_task",
                    "arguments": {"task_id": task.task_id},
                },
            },
        )
        return response.json()["result"]

    owner = await get_task("alice")
    assert (
        owner["structuredContent"]["download_url"]
        == "http://localhost:8000/api/landppt/tasks/test-export/download"
    )
    assert "private.pdf" not in str(owner)
    other = await get_task("bob")
    assert other["isError"] and "404" in other["content"][0]["text"]


def test_operation_catalog_limits_and_input_references():
    catalog = Operations(main.app)
    for op in catalog.items:
        catalog.describe(op)
        assert not op.startswith(
            ("GET /api/config", "POST /admin", "POST /api/database")
        )
    assert "GET /api/landppt/tasks/{task_id}/download" in catalog.items
    assert "POST /api/projects/{project_id}/speech-script/generate" in catalog.items
    assert "POST /api/global-master-templates/packages-pptx/import" in catalog.items
    assert "POST /api/projects/{project_id}/agent" in catalog.items


def test_stream_errors_and_partial_generation_are_not_lost():
    def stream(event):
        return _result(
            httpx.Response(
                200,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                text=f"data: {event}\n\n",
                request=httpx.Request(
                    "GET", "http://localhost/api/projects/p/slides/stream"
                ),
            )
        )

    with pytest.raises(ValueError, match="blocked"):
        stream('{"type":"error","message":"blocked"}')
    with pytest.raises(ValueError, match="interrupted"):
        stream('{"type":"progress"}')
    assert stream('{"type":"complete","partial":true,"failed_pages":[2]}')[
        "failed_pages"
    ] == [2]


def test_mcp_can_be_disabled(monkeypatch, load_isolated_module):
    monkeypatch.setattr(app_config, "enable_mcp", False)
    module = load_isolated_module("landppt.main")
    assert module.app.state.mcp_status == "disabled"
    assert not any(route.path == "/mcp" for route in module.app.routes)


def test_source_mount_without_mcp_sdk_keeps_web_available(monkeypatch, load_isolated_module):
    import builtins

    monkeypatch.setattr(app_config, "enable_mcp", True)
    original = builtins.__import__

    def without_sdk(name, *args, **kwargs):
        if name == "api.mcp_server":
            raise ModuleNotFoundError("No module named 'mcp'", name="mcp")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_sdk)
    module = load_isolated_module("landppt.main")
    assert module.app.state.mcp_status == "missing"
    paths = {route.path for route in module.app.routes}
    assert "/auth/profile" in paths and "/health" in paths and "/mcp" not in paths
