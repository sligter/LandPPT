"""
SearchApi web search provider for research functionality.

Opt-in: only used when RESEARCH_PROVIDER=searchapi. Requires an API key.
Each research query runs one Google search through SearchApi. Google serves some
links as google.com/goto redirects; by default one extra batched call to the
Google Resolve engine swaps them for the publisher URLs (SEARCHAPI_RESOLVE_LINKS=false
keeps the redirects).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import aiohttp

from ...core.config import ai_config
from ...utils.http_clients import shared_http_session

logger = logging.getLogger(__name__)

SEARCH_URL = "https://www.searchapi.io/api/v1/search"
_MASKED_KEYS = {"********", "••••••••", "***"}
_ACCESS_STATUSES = {401, 403}
_MAX_MESSAGE_LENGTH = 200
# Google returns at most 10 organic results per page.
_MAX_RESULTS = 10
_NO_RESULTS_ERROR = "Google didn't return any results."
_RESOLVE_TIMEOUT = 30
# SearchApi validates `hl`; only research languages with a known Google code are sent.
_GOOGLE_HL = {"zh": "zh-cn", "zh-cn": "zh-cn", "zh-hans": "zh-cn", "zh-tw": "zh-tw", "zh-hant": "zh-tw", "en": "en"}


class SearchApiSearchError(RuntimeError):
    """SearchApi could not complete a research search."""


class SearchApiAccessError(SearchApiSearchError):
    """SearchApi rejected the key, or no key is configured."""

    def __init__(self, status: Optional[int], message: str = "") -> None:
        self.status = status
        reason = f"HTTP {status}" if status else "未配置 API Key"
        detail = f"：{message}" if message else ""
        super().__init__(
            f"SearchApi 联网检索请求被拒绝（{reason}）{detail}，请检查研究服务的 API Key"
        )


def _error_message(payload: Any) -> str:
    """The `error` field of a SearchApi response body, trimmed."""
    message = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(message, str):
        return ""
    return message.strip()[:_MAX_MESSAGE_LENGTH]


class SearchApiContentProvider:
    """SearchApi content search provider for research functionality."""

    def __init__(self, user_id: Optional[int] = None):
        self.user_id = user_id

    async def _load_user_config(self) -> Dict[str, Any]:
        """Saved settings for this scope: the user's values over the system values."""
        try:
            from ..db_config_service import get_db_config_service

            return await get_db_config_service().get_all_config(user_id=self.user_id) or {}
        except Exception as e:
            logger.warning("Failed to load SearchApi config: %s", e)
            return {}

    def _load_user_config_sync(self) -> Dict[str, Any]:
        try:
            from ..db_config_service import get_db_config_service

            return get_db_config_service().get_all_config_sync(user_id=self.user_id) or {}
        except Exception as e:
            logger.warning("Failed to load SearchApi config: %s", e)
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
        api_key = str(user_config.get("searchapi_api_key") or ai_config.searchapi_api_key or "").strip()
        if api_key in _MASKED_KEYS:
            api_key = str(ai_config.searchapi_api_key or "").strip()
        max_results = self._bounded_int(
            user_config.get("searchapi_max_results") or ai_config.searchapi_max_results, 10, 1, _MAX_RESULTS
        )
        timeout = self._bounded_int(
            user_config.get("searchapi_timeout") or ai_config.searchapi_timeout, 20, 1, 300
        )
        return {
            "api_key": api_key,
            "max_results": max_results,
            "timeout": timeout,
            "resolve_links": bool(ai_config.searchapi_resolve_links),
        }

    def is_available(self) -> bool:
        return bool(self._settings(self._load_user_config_sync())["api_key"])

    async def get_status(self) -> Dict[str, Any]:
        settings = self._settings(await self._load_user_config())
        return {
            "provider": "searchapi",
            "available": bool(settings["api_key"]),
            "has_api_key": bool(settings["api_key"]),
            "max_results": settings["max_results"],
            "timeout": settings["timeout"],
        }

    @staticmethod
    def _google_hl(language: Optional[str]) -> Optional[str]:
        return _GOOGLE_HL.get(str(language or "").strip().lower().replace("_", "-"))

    @staticmethod
    def _normalize_results(payload: Any, max_results: int) -> List[Dict[str, Any]]:
        """Map `organic_results` to title/url/content and keep each row's link token.

        `link_token` is only present on google.com/goto redirect links; it is popped
        again before the results leave the provider.
        """
        items = payload.get("organic_results") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []
        out: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            url = item.get("link") or ""
            if not url:
                continue
            result = {
                "title": item.get("title") or "",
                "url": url,
                "content": item.get("snippet") or "",
            }
            if isinstance(item.get("link_token"), str) and item["link_token"]:
                result["link_token"] = item["link_token"]
            out.append(result)
            if len(out) >= max_results:
                break
        return out

    async def _resolve_redirects(self, session: Any, headers: Dict[str, str], results: List[Dict[str, Any]]) -> None:
        """Swap google.com/goto redirects for publisher URLs, in place.

        One batched Google Resolve call. A link it does not resolve, or any failure,
        keeps the redirect: resolution never turns a successful search into an error.
        """
        items = [
            {"link_token": result["link_token"], "id": str(index)}
            for index, result in enumerate(results)
            if result.get("link_token")
        ]
        if not items:
            return
        try:
            async with session.post(
                SEARCH_URL,
                params={"engine": "google_resolve"},
                json={"results": items},
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=_RESOLVE_TIMEOUT),
            ) as resp:
                if resp.status >= 400:
                    logger.warning("SearchApi link resolution returned HTTP %s; keeping the redirects", resp.status)
                    return
                payload = await resp.json(content_type=None)
        except (ValueError, aiohttp.ClientError, TimeoutError) as e:
            logger.warning("SearchApi link resolution failed (%s); keeping the redirects", type(e).__name__)
            return
        entries = payload.get("results") if isinstance(payload, dict) else None
        resolved = 0
        for entry in entries if isinstance(entries, list) else []:
            # An entry that still carries its token was not resolved.
            if not isinstance(entry, dict) or entry.get("link_token") or not isinstance(entry.get("link"), str):
                continue
            try:
                index = int(entry.get("id"))
            except (TypeError, ValueError):
                continue
            if 0 <= index < len(results) and entry["link"].startswith(("http://", "https://")):
                results[index]["url"] = entry["link"]
                resolved += 1
        if resolved < len(items):
            logger.info("SearchApi resolved %d of %d redirect links; the rest keep the redirect", resolved, len(items))

    async def search(self, query: str, language: Optional[str] = None) -> List[Dict[str, Any]]:
        settings = self._settings(await self._load_user_config())
        api_key = settings["api_key"]
        if not api_key:
            raise SearchApiAccessError(None)
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        params = {"engine": "google", "q": query}
        hl = self._google_hl(language)
        if hl:
            params["hl"] = hl
        timeout = aiohttp.ClientTimeout(total=settings["timeout"])
        async with shared_http_session(timeout=timeout) as session:
            async with session.get(SEARCH_URL, params=params, headers=headers) as resp:
                try:
                    payload = await resp.json(content_type=None)
                except (ValueError, aiohttp.ClientError):
                    payload = None
                if resp.status in _ACCESS_STATUSES:
                    raise SearchApiAccessError(resp.status, _error_message(payload))
                if resp.status >= 400:
                    message = _error_message(payload)
                    raise SearchApiSearchError(
                        f"SearchApi search returned HTTP {resp.status}" + (f": {message}" if message else "")
                    )
            if not isinstance(payload, dict):
                raise SearchApiSearchError("SearchApi returned an unreadable response")
            message = _error_message(payload)
            if message and message != _NO_RESULTS_ERROR:
                raise SearchApiSearchError(f"SearchApi search failed: {message}")
            # Zero results come back as HTTP 200 with the no-results error, or with no rows at all.
            results = self._normalize_results(payload, settings["max_results"])
            if settings["resolve_links"]:
                await self._resolve_redirects(session, headers, results)
        for result in results:
            result.pop("link_token", None)
        return results
