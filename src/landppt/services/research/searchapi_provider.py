"""
SearchApi web search provider for research functionality.

Opt-in: only used when RESEARCH_PROVIDER=searchapi. Requires an API key.
Each research query runs one Google search through SearchApi. Google serves some
links as google.com/goto redirects; by default extra batched calls to the
Google Resolve engine swap them for the publisher URLs (SEARCHAPI_RESOLVE_LINKS=false
keeps the redirects).
"""

from __future__ import annotations

import asyncio
import logging
import time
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
# Total seconds one search may spend resolving redirects, resends included.
_RESOLVE_BUDGET = 60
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

        One batched Google Resolve call per round. Links that are not ready yet are sent
        again after the `retry_after` of the response, as the API asks. A link it does not
        resolve, or any failure, keeps the redirect: resolution never turns a successful
        search into an error.
        """
        pending = {str(index): result["link_token"] for index, result in enumerate(results) if result.get("link_token")}
        total = len(pending)
        resolved = 0
        rounds_without_progress = 0
        deadline = time.monotonic() + _RESOLVE_BUDGET
        while pending and rounds_without_progress < 2:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                async with session.post(
                    SEARCH_URL,
                    params={"engine": "google_resolve"},
                    json={"results": [{"link_token": token, "id": row_id} for row_id, token in pending.items()]},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=remaining),
                ) as resp:
                    if resp.status >= 400:
                        logger.warning("SearchApi link resolution returned HTTP %s; keeping the redirects", resp.status)
                        break
                    payload = await resp.json(content_type=None)
            except (ValueError, aiohttp.ClientError, TimeoutError) as e:
                logger.warning("SearchApi link resolution failed (%s); keeping the redirects", type(e).__name__)
                break
            entries = payload.get("results") if isinstance(payload, dict) else None
            resolved_before = resolved
            for entry in entries if isinstance(entries, list) else []:
                row_id = entry.get("id") if isinstance(entry, dict) else None
                if not isinstance(row_id, str) or row_id not in pending:
                    continue
                if entry.get("link_token"):
                    # With an error it will never resolve; without one it is not ready yet.
                    if entry.get("error"):
                        del pending[row_id]
                    continue
                del pending[row_id]
                link = entry.get("link")
                if isinstance(link, str) and link.startswith(("http://", "https://")):
                    results[int(row_id)]["url"] = link
                    resolved += 1
            rounds_without_progress = 0 if resolved > resolved_before else rounds_without_progress + 1
            retry_after = payload.get("retry_after") if isinstance(payload, dict) else None
            wait = max(0, retry_after) if isinstance(retry_after, (int, float)) else 0
            if not pending or time.monotonic() + wait >= deadline:
                break
            await asyncio.sleep(wait)
        if resolved < total:
            logger.info("SearchApi resolved %d of %d redirect links; the rest keep the redirect", resolved, total)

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
