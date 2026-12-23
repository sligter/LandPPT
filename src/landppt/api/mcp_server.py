"""Authenticated Streamable HTTP for agents using LandPPT."""

import asyncio
from contextlib import asynccontextmanager
from functools import cache
from typing import Any, Literal

from fastapi import FastAPI
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.types import Receive, Scope, Send

from ..core.config import app_config
from ..services.background_tasks import get_task_manager
from ..services.video_explainer import ContentMode
from .mcp_operations import LandPPTClient, Operations, Upload

_READ_ONLY = ToolAnnotations(readOnlyHint=True)
_GENERATION = Literal["outline", "free_template", "slides"]
MCP_PATH = "/mcp"


def _project_summary(project: dict) -> dict[str, Any]:
    keys = ("project_id", "title", "topic", "status", "updated_at", "version")
    summary = {key: project[key] for key in keys if key in project}
    if project.get("slides_data") is not None:
        summary["slides_count"] = len(project["slides_data"])
    return summary


async def _generate(
    client: LandPPTClient, project_id: str, stage: _GENERATION
) -> dict[str, Any]:
    path = {"project_id": project_id}
    try:
        if stage == "outline":
            result = await client.call(
                "POST /projects/{project_id}/generate-outline", path
            )
            if result.get("defer_generation"):
                raise ValueError(result["message"])
            return {
                "project_id": project_id,
                "outline_content": result["outline_content"],
            }
        if stage == "free_template":
            await client.call(
                "POST /api/projects/{project_id}/select-template",
                path,
                body={**path, "template_mode": "free"},
            )
            await client.call(
                "POST /api/projects/{project_id}/free-template/generate",
                path,
                body={"stream": False},
            )
            return {
                "project_id": project_id,
                "next": "Review free-template before confirming.",
            }
        result = await client.call("GET /api/projects/{project_id}/slides/stream", path)
        return {**result, "success": not result.get("partial")}
    except ValueError as exc:
        return {"success": False, "error": str(exc)}


def _register_tools(server: FastMCP, app: FastAPI) -> None:
    @cache
    def catalog() -> Operations:
        return Operations(app)

    def client(ctx: Context) -> LandPPTClient:
        return LandPPTClient(catalog(), ctx.request_context.request)

    @server.tool(annotations=_READ_ONLY)
    def landppt_search(
        keyword: str = "", offset: int = Field(default=0, ge=0)
    ) -> dict[str, Any]:
        """查找业务操作，每页 30 项。按路径或说明搜索，如 speech、narration、image、模板、agent、export、share。"""
        return catalog().search(keyword, offset)

    @server.tool(annotations=_READ_ONLY)
    def landppt_describe(operation: str) -> dict[str, Any]:
        """查看操作的参数、请求体和授权提示。operation 使用搜索返回的原文，保留 {project_id} 等占位符。"""
        return catalog().describe(operation)

    @server.tool()
    async def landppt_call(
        ctx: Context,
        operation: str,
        path_params: dict[str, str | int] | None = None,
        query: dict | None = None,
        body: Any = None,
        form: dict | None = None,
        files: list[Upload] | None = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """调用 landppt_describe 中的操作。path_params 填路径参数，query 填查询参数，body 填 JSON 或用 form/files 上传。
        GET 也可能触发生成或计费。删除、恢复或公开分享须用户明确同意后才设 confirm=true。普通下载链接接受同一账号的 API Key 或登录会话。"""
        return await client(ctx).call(
            operation,
            path_params,
            query=query,
            body=body,
            form=form,
            files=files,
            confirm=confirm,
        )

    @server.tool(annotations=_READ_ONLY)
    async def landppt_list_projects(
        ctx: Context,
        search: str = "",
        page: int = Field(default=1, ge=1),
        page_size: int = Field(default=10, ge=1, le=50),
    ) -> dict[str, Any]:
        """列出或搜索当前账号的演示文稿。连接测试首选此工具，不生成内容。"""
        result = await client(ctx).call(
            "GET /api/projects",
            query={"page": page, "page_size": page_size, "search": search},
        )
        return {**result, "projects": [_project_summary(p) for p in result["projects"]]}

    @server.tool(annotations=_READ_ONLY)
    async def landppt_get_project(ctx: Context, project_id: str) -> dict[str, Any]:
        """查看项目状态、大纲、需求和已保存页数。完整内容用 landppt_call 查询 slides-data。"""
        project = await client(ctx).call(
            "GET /api/projects/{project_id}", {"project_id": project_id}
        )
        return {
            **_project_summary(project),
            "outline": project.get("outline"),
            "requirements": project.get("confirmed_requirements"),
            "template_confirmed": (project.get("project_metadata") or {}).get(
                "free_template_confirmed"
            ),
        }

    @server.tool()
    async def landppt_create_project(
        ctx: Context,
        topic: str,
        requirements: str = "",
        pages: int | None = Field(default=None, ge=1),
        audience: str = "普通大众",
        language: str = "zh",
        render_mode: Literal["html", "svg"] = "html",
        content_mode: ContentMode = "presentation",
    ) -> dict[str, Any]:
        """按主题创建并确认需求（可选视频图解模式），只返回项目 ID，不执行生成。文件或模板包用 POST /projects/create-and-confirm。"""
        form = {
            "topic": topic,
            "requirements": requirements,
            "audience_type": audience,
            "language": language,
            "render_mode": render_mode,
            "content_mode": content_mode,
        }
        if pages is not None:
            form.update(page_count_mode="fixed", fixed_pages=pages)
        return await client(ctx).call("POST /projects/create-and-confirm", form=form)

    @server.tool()
    async def landppt_generate(
        ctx: Context, project_id: str, stage: _GENERATION
    ) -> dict[str, Any]:
        """启动一个可能计费的后台步骤，每步用 landppt_get_task 查询。依次生成 outline、选择并生成 free_template、
        审阅确认模板后生成 slides。已选模板包则跳过自由模板。先检查现有项目，勿重复提交。"""
        api = client(ctx)
        await api.call("GET /api/projects/{project_id}", {"project_id": project_id})
        manager = get_task_manager()
        metadata = {"project_id": project_id, "user_id": api.user_id, "stage": stage}
        active = await manager.find_active_task_async("mcp_generation", metadata)
        if active:
            return {"task_id": active.task_id, "project_id": project_id, "stage": stage}
        task_id = await manager.create_task_async("mcp_generation", metadata=metadata)
        manager.running_tasks[task_id] = asyncio.create_task(
            manager.execute_task(task_id, _generate, api, project_id, stage)
        )
        return {"task_id": task_id, "project_id": project_id, "stage": stage}

    @server.tool()
    async def landppt_confirm_template(ctx: Context, project_id: str) -> dict[str, Any]:
        """确认当前项目的自由模板，不写入模板库。预览用 GET /api/projects/{project_id}/free-template。"""
        return await client(ctx).call(
            "POST /api/projects/{project_id}/free-template/confirm",
            {"project_id": project_id},
            body={"save_to_library": False},
        )

    @server.tool()
    async def landppt_export(
        ctx: Context, project_id: str, format: Literal["pptx", "pdf", "pptx_client", "html"]
    ) -> dict[str, Any]:
        """导出已保存的幻灯片，返回 task_id。pptx_client 用客户端转换引擎生成可编辑 PPTX（仅 HTML 项目，无需 Apryse）；html 生成 HTML ZIP；pptx 是旧版标准导出；pdf 生成 PDF。用 landppt_get_task 查询进度。"""
        operations = {
            "pptx": "GET /api/projects/{project_id}/export/pptx",
            "pdf": "POST /api/projects/{project_id}/export/pdf/async",
            "pptx_client": "POST /api/projects/{project_id}/export/pptx-client",
            "html": "POST /api/projects/{project_id}/export/html/async",
        }
        return await client(ctx).call(operations[format], {"project_id": project_id})

    @server.tool(annotations=_READ_ONLY)
    async def landppt_get_task(ctx: Context, task_id: str) -> dict[str, Any]:
        """查询生成或导出任务进度、错误和结果。检查 partial 和 failed_pages。下载地址可用同一账号的 API Key 或登录会话。HTML ZIP 和可编辑 PPTX 也可用 landppt_get_download 生成免登录链接。"""
        api = client(ctx)
        result = await api.call(
            "GET /api/landppt/tasks/{task_id}", {"task_id": task_id}
        )
        if result.get("download_url"):
            result["download_url"] = api.origin.rstrip("/") + result["download_url"]
        return result

    @server.tool()
    async def landppt_get_download(
        ctx: Context, task_id: str, confirm: bool = False
    ) -> dict[str, Any]:
        """为已完成的 HTML ZIP 或可编辑 PPTX 签发 15 分钟免登录链接。持有链接的人可下载该文件；用户明确要求免登录下载或分享文件时才设 confirm=true。重新签发会使上一个链接失效。"""
        api = client(ctx)
        result = await api.call(
            "POST /api/landppt/tasks/{task_id}/download-link",
            {"task_id": task_id},
            confirm=confirm,
        )
        return {**result, "download_url": api.origin.rstrip("/") + result["download_url"]}


class MCPGateway:
    """Serve both MCP URL spellings with one SDK session manager per lifespan."""

    @asynccontextmanager
    async def run(self, app: FastAPI):
        local = ["localhost", "127.0.0.1", "[::1]"]
        local += [f"{host}:*" for host in local]
        remote = [h.strip() for h in app_config.mcp_hosts.split(",") if h.strip()]
        server = FastMCP(
            "LandPPT",
            streamable_http_path=MCP_PATH,
            stateless_http=True,
            json_response=True,
            instructions=(
                "先查询已有项目。生成和导出可能计费，超时后先查状态。"
                "其他功能用 landppt_search → landppt_describe → landppt_call。"
                "导出讲解视频和启动无人值守需要管理员权限。"
            ),
            transport_security=TransportSecuritySettings(
                allowed_hosts=local + remote,
                allowed_origins=[f"http://{h}" for h in local]
                + [f"https://{h}" for h in remote],
            ),
        )
        _register_tools(server, app)
        self.http = server.streamable_http_app()
        async with server.session_manager.run():
            yield

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Normalize only the trailing-slash alias; keep headers and the request body intact.
        if scope["path"].endswith("/"):
            scope = {**scope, "path": scope["path"][:-1]}
            if scope.get("raw_path") is not None:
                scope["raw_path"] = scope["raw_path"].removesuffix(b"/")
        await self.http(scope, receive, send)
