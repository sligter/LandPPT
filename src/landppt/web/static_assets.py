"""Static file serving: gzip for text assets, long cache for hashed bundles."""

import os
import re

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

# Vite emits content-hashed names; a changed file always gets a new URL.
_HASHED_BUNDLE = re.compile(r"^antd/(?:chunks/[\w.-]+|app-[\w-]+)\.(?:js|css)$")
_COMPRESSIBLE = (".js", ".mjs", ".css", ".json", ".svg", ".html", ".txt", ".map")
IMMUTABLE = "public, max-age=31536000, immutable"


class CachedStaticFiles(StaticFiles):
    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        rel = os.path.relpath(full_path, self.directory).replace(os.sep, "/")
        if _HASHED_BUNDLE.match(rel):
            response.headers["Cache-Control"] = IMMUTABLE
        return response


class TextAssetGZip:
    """Gzip only text assets; binaries and Range requests pass through untouched."""

    def __init__(self, app: ASGIApp, minimum_size: int = 1024) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=6)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["path"].lower().endswith(_COMPRESSIBLE)
            and "range" not in Headers(scope=scope)
        ):
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def build_static_app(directory: str) -> ASGIApp:
    return TextAssetGZip(CachedStaticFiles(directory=directory))
