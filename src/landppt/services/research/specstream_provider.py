"""
SpecStream web search provider for research functionality.

Opt-in: only used when RESEARCH_PROVIDER=specstream. Requires an API key.
Requests use the fast search tier (speed=fast).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import aiohttp

from ...core.config import ai_config
from ...utils.http_clients import shared_http_session

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.specstream.ai/v1"
_MASKED_KEYS = {"********", "••••••••", "***"}
_ACCESS_STATUSES = {401, 402, 403}
_MAX_MESSAGE_LENGTH = 200


class SpecStreamSearchError(RuntimeError):
    """SpecStream could not complete a research search."""


class SpecStreamAccessError(SpecStreamSearchError):
    """SpecStream rejected the key, or the account has no credit left."""

    def __init__(self, status: Optional[int], message: str = "") -> None:
        self.status = status
        reason = f"HTTP {status}" if status else "未配置 API Key"
        detail = f"：{message}" if message else ""
        super().__init__(
            f"SpecStream 联网检索请求被拒绝（{reason}）{detail}，请检查研究服务的 API Key 或账户额度"
        )


def _error_message(payload: Any) -> str:
    """The `error.message` field of a SpecStream error body, trimmed."""
    error = payload.get("error") if isinstance(payload, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str):
        return ""
    return message.strip()[:_MAX_MESSAGE_LENGTH]


class SpecStreamContentProvider:
    """SpecStream content search provider for research functionality."""

    def __init__(self, user_id: Optional[int] = None):
        self.user_id = user_id

    async def _load_user_config(self) -> Dict[str, Any]:
        """Saved settings for this scope: the user's values over the system values."""
        try:
            from ..db_config_service import get_db_config_service

            return await get_db_config_service().get_all_config(user_id=self.user_id) or {}
        except Exception as e:
            logger.warning("Failed to load SpecStream config: %s", e)
            return {}

    def _load_user_config_sync(self) -> Dict[str, Any]:
        try:
            from ..db_config_service import get_db_config_service

            return get_db_config_service().get_all_config_sync(user_id=self.user_id) or {}
        except Exception as e:
            logger.warning("Failed to load SpecStream config: %s", e)
            return {}

    @staticmethod
    def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
        try:
            return max(minimum, min(maximum, int(value)))
        except (TypeError, ValueError):
            return default

    def _settings(self, user_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Saved value (user, then system), then the environment, then the built-in default.

        The base URL comes only from the environment, so a saved setting can never send
        the shared key to another host.
        """
        user_config = user_config or {}
        api_key = str(user_config.get("specstream_api_key") or ai_config.specstream_api_key or "").strip()
        if api_key in _MASKED_KEYS:
            api_key = str(ai_config.specstream_api_key or "").strip()
        base_url = str(ai_config.specstream_base_url or "").strip().rstrip("/") or DEFAULT_BASE_URL
        max_results = self._bounded_int(
            user_config.get("specstream_max_results") or ai_config.specstream_max_results, 10, 1, 20
        )
        timeout = self._bounded_int(
            user_config.get("specstream_timeout") or ai_config.specstream_timeout, 20, 1, 300
        )
        return {"api_key": api_key, "base_url": base_url, "max_results": max_results, "timeout": timeout}

    def is_available(self) -> bool:
        return bool(self._settings(self._load_user_config_sync())["api_key"])

    async def get_status(self) -> Dict[str, Any]:
        settings = self._settings(await self._load_user_config())
        return {
            "provider": "specstream",
            "available": bool(settings["api_key"]),
            "has_api_key": bool(settings["api_key"]),
            "max_results": settings["max_results"],
            "timeout": settings["timeout"],
        }

    @staticmethod
    def _normalize_results(payload: Any, max_results: int) -> List[Dict[str, Any]]:
        data = payload.get("data") if isinstance(payload, dict) else None
        items = data.get("sources") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        out: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            url = item.get("url") or ""
            if not url:
                continue
            content = item.get("snippet") or ""
            if not content:
                highlights = item.get("highlights")
                if isinstance(highlights, list):
                    content = " ".join(str(h) for h in highlights if h)
            out.append(
                {
                    "title": item.get("title") or "",
                    "url": url,
                    "content": content,
                    "published_date": item.get("published") or "",
                }
            )
            if len(out) >= max_results:
                break
        return out

    async def search(self, query: str, language: Optional[str] = None) -> List[Dict[str, Any]]:
        settings = self._settings(await self._load_user_config())
        api_key = settings["api_key"]
        if not api_key:
            raise SpecStreamAccessError(None)
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        params = {"q": query, "num": str(settings["max_results"]), "speed": "fast"}
        timeout = aiohttp.ClientTimeout(total=settings["timeout"])
        async with shared_http_session(timeout=timeout) as session:
            async with session.get(
                f"{settings['base_url']}/web-search", params=params, headers=headers
            ) as resp:
                try:
                    payload = await resp.json(content_type=None)
                except (ValueError, aiohttp.ClientError):
                    payload = None
                if resp.status in _ACCESS_STATUSES:
                    raise SpecStreamAccessError(resp.status, _error_message(payload))
                if resp.status >= 400:
                    message = _error_message(payload)
                    raise SpecStreamSearchError(
                        f"SpecStream search returned HTTP {resp.status}" + (f": {message}" if message else "")
                    )
        if payload is None:
            raise SpecStreamSearchError("SpecStream returned an unreadable response")
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            raise SpecStreamSearchError("SpecStream returned an invalid search response")
        return self._normalize_results(payload, settings["max_results"])
