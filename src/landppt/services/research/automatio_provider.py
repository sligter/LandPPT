"""
Automatio web search provider for research functionality.

Opt-in: only used when RESEARCH_PROVIDER=automatio. Requires an API key.
Each research query runs one search (1 credit) through https://automatio.ai/api-docs.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import aiohttp

from ...core.config import ai_config
from ...utils.http_clients import shared_http_session

logger = logging.getLogger(__name__)

SEARCH_URL = "https://automatio.ai/api/v1/tools/web_search"
_MASKED_KEYS = {"********", "••••••••", "***"}
_ACCESS_STATUSES = {401, 403}
_MAX_MESSAGE_LENGTH = 200
# One search returns about 10 results; the API has no count parameter.
_MAX_RESULTS = 10


class AutomatioSearchError(RuntimeError):
    """Automatio could not complete a research search."""


class AutomatioAccessError(AutomatioSearchError):
    """Automatio rejected the key, or no key is configured."""

    def __init__(self, status: Optional[int], message: str = "") -> None:
        self.status = status
        reason = f"HTTP {status}" if status else "未配置 API Key"
        detail = f"：{message}" if message else ""
        super().__init__(
            f"Automatio 联网检索请求被拒绝（{reason}）{detail}，请检查研究服务的 API Key"
        )


def _error_message(payload: Any) -> str:
    """The `error` field of an Automatio response body, trimmed."""
    message = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(message, str):
        return ""
    return message.strip()[:_MAX_MESSAGE_LENGTH]


class AutomatioContentProvider:
    """Automatio content search provider for research functionality."""

    def __init__(self, user_id: Optional[int] = None):
        self.user_id = user_id

    async def _load_user_config(self) -> Dict[str, Any]:
        """Saved settings for this scope: the user's values over the system values."""
        try:
            from ..db_config_service import get_db_config_service

            return await get_db_config_service().get_all_config(user_id=self.user_id) or {}
        except Exception as e:
            logger.warning("Failed to load Automatio config: %s", e)
            return {}

    def _load_user_config_sync(self) -> Dict[str, Any]:
        try:
            from ..db_config_service import get_db_config_service

            return get_db_config_service().get_all_config_sync(user_id=self.user_id) or {}
        except Exception as e:
            logger.warning("Failed to load Automatio config: %s", e)
            return {}

    @staticmethod
    def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
        try:
            return max(minimum, min(maximum, int(value)))
        except (TypeError, ValueError):
            return default

    def _settings(self, user_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Saved value (user, then system), then the environment, then the built-in default."""
        user_config = user_config or {}
        api_key = str(user_config.get("automatio_api_key") or ai_config.automatio_api_key or "").strip()
        if api_key in _MASKED_KEYS:
            api_key = str(ai_config.automatio_api_key or "").strip()
        max_results = self._bounded_int(
            user_config.get("automatio_max_results") or ai_config.automatio_max_results, 10, 1, _MAX_RESULTS
        )
        timeout = self._bounded_int(
            user_config.get("automatio_timeout") or ai_config.automatio_timeout, 60, 1, 300
        )
        return {"api_key": api_key, "max_results": max_results, "timeout": timeout}

    def is_available(self) -> bool:
        return bool(self._settings(self._load_user_config_sync())["api_key"])

    async def get_status(self) -> Dict[str, Any]:
        settings = self._settings(await self._load_user_config())
        return {
            "provider": "automatio",
            "available": bool(settings["api_key"]),
            "has_api_key": bool(settings["api_key"]),
            "max_results": settings["max_results"],
            "timeout": settings["timeout"],
        }

    @staticmethod
    def _normalize_results(payload: Any, max_results: int) -> List[Dict[str, Any]]:
        """Map `data.results` to title/url/content."""
        data = payload.get("data") if isinstance(payload, dict) else None
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise AutomatioSearchError("Automatio returned an unreadable response")
        return [
            {
                "title": item.get("title") or "",
                "url": item["url"],
                "content": item.get("description") or "",
            }
            for item in items
            if isinstance(item, dict) and item.get("url")
        ][:max_results]

    async def search(self, query: str, language: Optional[str] = None) -> List[Dict[str, Any]]:
        settings = self._settings(await self._load_user_config())
        api_key = settings["api_key"]
        if not api_key:
            raise AutomatioAccessError(None)
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        body = {"query": query}
        # The API refuses "zh" and every code longer than two letters; the query itself carries the language then.
        code = str(language or "").strip().lower()
        if len(code) == 2 and code != "zh":
            body["language"] = code
        timeout = aiohttp.ClientTimeout(total=settings["timeout"])
        async with shared_http_session(timeout=timeout) as session:
            async with session.post(SEARCH_URL, json=body, headers=headers) as resp:
                try:
                    payload = await resp.json(content_type=None)
                except (ValueError, aiohttp.ClientError):
                    payload = None
                if resp.status in _ACCESS_STATUSES:
                    raise AutomatioAccessError(resp.status, _error_message(payload))
                if resp.status >= 400:
                    message = _error_message(payload)
                    raise AutomatioSearchError(
                        f"Automatio search returned HTTP {resp.status}" + (f": {message}" if message else "")
                    )
        if isinstance(payload, dict) and payload.get("success") is False:
            raise AutomatioSearchError(f"Automatio search failed: {_error_message(payload) or 'no reason given'}")
        return self._normalize_results(payload, settings["max_results"])
