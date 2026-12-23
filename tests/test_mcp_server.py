import asyncio
import base64
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from unittest.mock import AsyncMock

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pptx import Presentation
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from landppt import main
from landppt.api import landppt_api
from landppt.api.mcp_operations import Operations, _result
from landppt.auth import middleware
from landppt.auth.request_context import current_user_id
from landppt.core.config import app_config
from landppt.database.models import Base, Project, User
from landppt.services import background_tasks, task_store
from landppt.services.export_infra.project_cover_renderer import RenderResources
from landppt.services.storage import artifact_service
from landppt.services.storage.local_storage import LocalArtifactStorage
from landppt.tasks import queue, worker
from landppt.tasks.handlers import export_tasks
from landppt.web.route_modules import artifact_library_routes, export_routes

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


@pytest.fixture
async def export_store(monkeypatch, tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + (tmp_path / "exports.db").as_posix())
    try:
        factory = async_sessionmaker(engine)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as session:
            session.add(User(id=1, username="alice", password_hash="fixture"))
            await session.flush()
            session.add(Project(project_id="deck", user_id=1, title="Export", topic="Export", scenario="general"))
            await session.commit()
        for module in (artifact_service, artifact_library_routes, task_store):
            monkeypatch.setattr(module, "AsyncSessionLocal", factory)
        service = artifact_service.ArtifactService(LocalArtifactStorage(str(tmp_path / "files")))
        monkeypatch.setattr(export_routes, "get_artifact_service", lambda: service)
        monkeypatch.setattr(export_tasks, "get_artifact_service", lambda: service)
        manager = background_tasks.BackgroundTaskManager()
        monkeypatch.setattr(manager, "_get_cache", AsyncMock(return_value=None))
        monkeypatch.setattr(background_tasks, "get_task_manager", lambda: manager)
        monkeypatch.setattr(export_tasks, "get_task_manager", lambda: manager)
        monkeypatch.setattr(app_config, "task_execution_mode", "inline")
        yield manager, service
    finally:
        await engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("export_format", ["html", "pptx_client"])
async def test_package_export_and_temporary_download(http, export_store, monkeypatch, export_format):
    if export_format == "pptx_client":
        playwright = pytest.importorskip("playwright.async_api")
        async with playwright.async_playwright() as driver:
            if not Path(driver.chromium.executable_path).is_file():
                pytest.skip("Playwright Chromium is not installed")

    manager, service = export_store
    if export_format == "html":
        monkeypatch.setattr(app_config, "task_execution_mode", "queue")
        broker = asyncio.Queue()

        async def enqueue(task_id, task_type, queue_name=None):
            await broker.put(queue.QueueMessage(task_id, task_type))

        async def dequeue(queue_name=None):
            return broker.get_nowait()

        monkeypatch.setattr(queue, "enqueue_task", enqueue)
        monkeypatch.setattr(worker, "dequeue_task", dequeue)
        monkeypatch.setattr(
            worker, "get_task_manager", lambda: background_tasks.BackgroundTaskManager()
        )

    notes = SimpleNamespace(slide_index=1, script_content="First slide notes")
    monkeypatch.setattr(
        export_tasks, "SpeechScriptRepository",
        lambda: SimpleNamespace(get_current_speech_scripts_by_project=AsyncMock(return_value=[notes]), close=lambda: None),
    )
    outside = AsyncMock(side_effect=AssertionError("Unexpected public resource"))
    monkeypatch.setattr(RenderResources, "_public", outside)
    project = SimpleNamespace(
        project_id="deck", topic="研发/汇报", project_metadata={},
        slides_data=[
            {"page_number": 2, "html_content": "<h1>Second slide</h1>"},
            {"page_number": 1, "html_content": """<h1>First slide</h1>
                <div style="width:220px;height:100px;background:#123456"></div>
                <script>document.querySelector('h1').append(' rendered')</script>"""},
        ],
    )

    async def get_project(project_id, user_id):
        return project if project_id == project.project_id and user_id == 1 else None

    monkeypatch.setattr(export_routes.ppt_service.project_manager, "get_project", get_project)
    remote = "http://ppt.example.org"

    async def call(tool, key="alice", **arguments):
        response = await http.post(
            remote + "/mcp",
            headers={
                "Authorization": f"Bearer {key}", "X-Forwarded-Proto": "https",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0", "method": "tools/call", "id": 1,
                "params": {"name": tool, "arguments": arguments},
            },
        )
        result = response.json()["result"]
        return result if result.get("isError") else result["structuredContent"]

    args = {"project_id": project.project_id, "format": export_format}
    assert (await call("landppt_export", key="bob", **args))["isError"]
    started = await call("landppt_export", **args)
    task_id = started["task_id"]
    if export_format == "html":
        assert (await call("landppt_get_task", task_id=task_id))["status"] == "pending"
        await worker.Worker()._run_next_task()
    elif task_id in manager.running_tasks:
        await asyncio.wait_for(manager.running_tasks[task_id], timeout=45)
    status = await call("landppt_get_task", task_id=task_id)
    assert status["status"] == "completed", status
    assert status["result"]["slide_count"] == 2
    private_url = status["download_url"]
    assert private_url.startswith("https://ppt.example.org/")
    assert (await http.get(private_url)).status_code == 401
    assert (await http.get(private_url, headers={"X-API-Key": "bob"})).status_code == 404
    protected = await http.get(private_url, headers={"X-API-Key": "alice"})
    assert protected.status_code == 200

    assert (await call("landppt_get_download", key="bob", task_id=task_id, confirm=True))["isError"]
    assert (await call("landppt_get_download", task_id=task_id))["isError"]
    link = await call("landppt_get_download", task_id=task_id, confirm=True)
    assert link["requires_auth"] is False
    assert link["download_url"].startswith("https://ppt.example.org/")
    assert (await http.get(urlsplit(link["download_url"])._replace(query="").geturl())).status_code == 404
    downloaded = await http.get(link["download_url"])
    assert downloaded.status_code == 200
    assert downloaded.content == protected.content
    assert downloaded.headers["cache-control"] == "private, no-store"
    assert downloaded.headers["content-type"] == link["content_type"]
    assert "attachment" in downloaded.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
        if export_format == "html":
            assert archive.namelist() == ["index.html", "slides/slide_1.html", "slides/slide_2.html"]
            assert b"Second slide" in archive.read("slides/slide_1.html")
            assert b"First slide" in archive.read("slides/slide_2.html")
        else:
            deck = Presentation(io.BytesIO(downloaded.content))
            assert len(deck.slides) == 2
            for slide, text in zip(deck.slides, ["First slide rendered", "Second slide"]):
                assert any(shape.has_text_frame and text == shape.text for shape in slide.shapes)
            assert "First slide notes" in deck.slides[0].notes_slide.notes_text_frame.text
            assert b'val="123456"' in archive.read("ppt/slides/slide1.xml")
    assert not outside.called

    renewed = await call("landppt_get_download", task_id=task_id, confirm=True)
    assert (await http.get(link["download_url"])).status_code == 404
    artifact = await service.get_artifact(status["result"]["artifact_id"])
    link_state = artifact.metadata_json["download_link"]
    assert link_state["expires_at"] == renewed["expires_at"]
    link_state["expires_at"] = 0
    await service.update_artifact_metadata(artifact.id, metadata_json=artifact.metadata_json)
    assert (await http.get(renewed["download_url"])).status_code == 404
    files = await http.get(remote + "/api/artifact-library", headers={"X-API-Key": "alice"})
    assert [item["id"] for item in files.json()["files"]] == [artifact.id]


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
