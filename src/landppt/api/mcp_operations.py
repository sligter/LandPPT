"""Discover and invoke LandPPT business routes without accepting arbitrary URLs."""

import base64
import json
import re
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Request
from pydantic import BaseModel, Field
from starlette.routing import Match

from ..auth.middleware import _extract_api_key


# Admit business families, not all authenticated operations: account credentials,
# provider configuration, system administration and maintenance stay outside MCP.
_FAMILIES = (
    "/api/projects",
    "/api/landppt/tasks",
    "/api/artifacts",
    "/api/artifact-library",
    "/api/source-library",
    "/api/global-master-templates",
    "/api/speech-style-templates",
    "/api/upload",
    "/api/files",
    "/api/ai",
    "/api/image",
    "/api/research",
    "/api/notifications",
    "/v1",
)
_EXCLUDED = (
    "/api/ai/providers/",
    "/api/image/cache/",
    "/api/image/test",
    "/api/global-master-templates/packages/settings",
    "/api/research/reports",
)
_SINGLE = {
    "/api/auth/me",
    "/api/scenarios",
    "/api/outline/generate",
    "/api/slides/generate",
    "/api/unattended/stages",
    "/credits/api/balance",
    "/credits/api/pricing",
    "/credits/api/transactions",
    "/credits/api/checkin-status",
    "/credits/api/checkin",
    "/credits/api/check",
    "/projects/create-and-confirm",
}
_PROJECT_ACTIONS = {
    "start-workflow",
    "confirm-requirements",
    "outline-stream",
    "generate-outline-with-options",
    "generate-outline",
    "regenerate-outline",
    "generate-file-outline",
    "update-outline",
    "confirm-outline",
    "sources",
}

# Some handlers read request.json() directly and have no OpenAPI body schema.
_BODY_HINTS = {
    "/projects/{project_id}/update-outline": "outline_content (JSON string)",
    "/projects/{project_id}/regenerate-outline": "custom_requirements (optional)",
    "/api/projects/{project_id}/free-template/generate": "force=false, stream=false for JSON",
    "/api/projects/{project_id}/free-template/confirm": "save_to_library=false, optional html_template",
    "/api/projects/{project_id}/free-template/adjust": "adjustment_request",
    "/api/projects/{project_id}/slides/{slide_index}/save": "html_content, optional slide_data (0-based index)",
    "/api/projects/{project_id}/slides/batch-save": "slides_data",
    "/api/projects/{project_id}/slides/cleanup": "current_slide_count",
}


def _allowed(path: str) -> bool:
    if path.startswith(_EXCLUDED):
        return False
    if path.startswith("/projects/{project_id}/"):
        return path.removeprefix("/projects/{project_id}/") in _PROJECT_ACTIONS
    return path in _SINGLE or any(
        path == p or path.startswith(p + "/") for p in _FAMILIES
    )


def _needs_confirmation(method: str, path: str) -> bool:
    return method == "DELETE" or path.endswith(
        (
            "/share/generate",
            "/download-link",
            "/restore",
            "/clear-all",
            "/batch-delete",
            "/deduplicate",
            "/slides/cleanup",
            "/{action}",
        )
    )


def _input_schemas(document: dict, inputs: dict) -> dict:
    """Keep only definitions reachable from this operation's inputs."""
    schemas = {}
    pending = [inputs]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            pending.extend(node.values())
            if "$ref" in node:
                name = node["$ref"].rsplit("/", 1)[-1]
                if name not in schemas:
                    schemas[name] = document["components"]["schemas"][name]
                    pending.append(schemas[name])
    return schemas


class Upload(BaseModel):
    field: str = Field(pattern=r"^[\w.-]+$")
    filename: str = Field(pattern=r"^[^/\\:\x00-\x1f]+$")
    content_base64: str
    content_type: str = Field(
        default="application/octet-stream", pattern=r"^[\w.+-]+/[\w.+-]+$"
    )


class Operations:
    def __init__(self, app: FastAPI):
        self.app = app
        self.items = {
            f"{method.upper()} {path}": spec
            for path, methods in app.openapi()["paths"].items()
            if _allowed(path)
            for method, spec in methods.items()
            if method in {"get", "post", "put", "patch", "delete"}
        }

    def search(self, keyword: str, offset: int) -> dict:
        matches = [
            {"operation": key, "summary": spec.get("summary", "")}
            for key, spec in self.items.items()
            if keyword.casefold()
            in f"{key} {spec.get('summary')} {spec.get('description')}".casefold()
        ]
        return {"total": len(matches), "operations": matches[offset : offset + 30]}

    def describe(self, operation: str) -> dict:
        if operation not in self.items:
            raise ValueError("Unknown operation. Use landppt_search first.")
        method, path = operation.split(" ")
        spec = self.items[operation]
        inputs = {
            k: spec[k]
            for k in ("summary", "description", "parameters", "requestBody")
            if k in spec
        }
        if path in _BODY_HINTS and method != "GET":
            inputs["json_fields"] = _BODY_HINTS[path]
        if method == "PUT" and path.endswith("/speech-scripts/slide/{slide_index}"):
            inputs["json_fields"] = (
                "script_content, optional slide_title, estimated_duration, speaker_notes"
            )
        inputs["components"] = {"schemas": _input_schemas(self.app.openapi(), inputs)}
        inputs["requires_confirmation"] = _needs_confirmation(method, path)
        return inputs


def _render_path(app: FastAPI, method: str, template: str, params: dict) -> str:
    if set(params) != set(re.findall(r"{(\w+)}", template)):
        raise ValueError("Provide the exact path_params from landppt_describe.")
    values = {key: str(value) for key, value in params.items()}
    for value in values.values():
        if value in ("", ".", "..") or re.search(r"[/\\%?#\x00-\x1f]", value):
            raise ValueError("Expected a single path segment per parameter.")
    path = template.format(**values)
    # A dynamic id must never select a different, more specific endpoint.
    scope = {"type": "http", "method": method, "path": path}
    for route in app.routes:
        if route.matches(scope)[0] == Match.FULL:
            if getattr(route, "path_format", None) == template:
                return quote(path, safe="/")
            break
    raise ValueError("Path parameters do not resolve to the requested operation.")


def _check_result(data: Any) -> None:
    if isinstance(data, dict) and (
        data.get("success") is False
        or data.get("type") == "error"
        or data.get("status") == "error"
        or (data.get("error") and not data.get("task_id"))
    ):
        raise ValueError(str(data.get("message") or data.get("error") or data)[:2000])


def _result(response: httpx.Response) -> dict:
    if not response.is_success:
        detail = (
            response.text[:2000]
            if response.status_code < 500
            else "LandPPT server error"
        )
        if (
            response.url.path == "/projects/create-and-confirm"
            and response.status_code == 500
        ):
            if response.headers.get("content-type", "").startswith("application/json"):
                project_id = response.json().get("project_id")
                if project_id:
                    detail = (
                        f"Requirements not confirmed. Resume project_id={project_id}."
                    )
        raise ValueError(f"HTTP {response.status_code}: {detail}")
    mime = response.headers.get("content-type", "").split(";")[0]
    if mime == "text/event-stream":
        events = []
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if not raw or raw == "[DONE]":
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                event = raw
            _check_result(event)
            events.append(event)
        if response.url.path.endswith("/slides/stream"):
            if (
                not events
                or not isinstance(events[-1], dict)
                or events[-1].get("type") != "complete"
            ):
                raise ValueError(
                    "Slide stream interrupted. Check the project before retrying."
                )
            return events[-1]
        return {"events": events}
    if not response.content:
        return {"status_code": response.status_code}
    if mime == "application/json":
        data = response.json()
        _check_result(data)
        return data if isinstance(data, dict) else {"data": data}
    if mime.startswith("text/") and "content-disposition" not in response.headers:
        return {"text": response.text}
    if response.request.method == "GET":
        return {
            "download_url": str(response.url),
            "requires_auth": True,
            "content_type": mime,
        }
    return {
        "content_type": mime,
        "content_base64": base64.b64encode(response.content).decode("ascii"),
    }


class LandPPTClient:
    """One incoming credential, in-process dispatch, no cookies or redirect following."""

    def __init__(self, ops: Operations, request: Request):
        self.ops = ops
        self.user_id = request.state.user.id
        self.key = _extract_api_key(request)
        origin = request.url.replace(path="/", query="", fragment="")
        # In-process requests must retain the public scheme at an HTTPS-terminating
        # proxy. Keep the MCP-validated Host rather than taking a forwarded host.
        forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        self.origin = str(origin.replace(scheme="https") if forwarded_proto == "https" else origin)

    async def call(
        self,
        operation: str,
        path_params: dict | None = None,
        *,
        query: dict | None = None,
        body: Any = None,
        form: dict | None = None,
        files: list[Upload] | None = None,
        confirm: bool = False,
    ) -> dict:
        if operation not in self.ops.items:
            raise ValueError("Unknown operation. Use landppt_search first.")
        method, template = operation.split(" ")
        if _needs_confirmation(method, template) and not confirm:
            raise ValueError("Obtain explicit user approval, then set confirm=true.")
        path = _render_path(self.ops.app, method, template, path_params or {})
        if body is not None and (form or files):
            raise ValueError("Send either a JSON body or form/files.")
        if (
            isinstance(body, dict)
            and "user_id" in body
            and body["user_id"] != self.user_id
        ):
            raise ValueError("Cannot act as another user.")
        uploads = [
            (
                f.field,
                (
                    f.filename,
                    base64.b64decode(f.content_base64, validate=True),
                    f.content_type,
                ),
            )
            for f in files or []
        ]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.ops.app, raise_app_exceptions=False),
            base_url=self.origin,
            headers={"Authorization": f"Bearer {self.key}"},
        ) as client:
            # Large private artifacts should go directly to an authenticated downloader,
            # not through the model context or an ASGI response buffer.
            if method == "GET" and template.endswith("/download"):
                url = client.build_request(method, path, params=query).url
                return {"download_url": str(url), "requires_auth": True}
            response = await client.request(
                method, path, params=query, json=body, data=form, files=uploads
            )
        return _result(response)
