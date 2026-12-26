"""Opt-in web search with an optional deployment-wide domain filter."""

import logging
import re
from typing import Optional
from urllib.parse import urlsplit

import aiohttp

from ...core.config import ai_config
from ...utils.http_clients import shared_http_session
from ..research_config import context_dev_key

logger = logging.getLogger(__name__)
_MAX_RESULTS = 10


class ContextDevSearchError(RuntimeError):
    """A search failed; the outline workflow must not retry it on another provider."""


class ContextDevContentProvider:
    def __init__(self, user_id: Optional[int] = None):
        self.user_id = user_id

    async def _api_key(self) -> str:
        from ..db_config_service import get_db_config_service

        try:
            config = await get_db_config_service().get_all_config(user_id=self.user_id)
        except Exception as error:
            logger.warning("Cannot read Context.dev settings: %s", type(error).__name__)
            config = {}
        return context_dev_key(config)

    def is_available(self) -> bool:
        from ..db_config_service import get_db_config_service

        try:
            config = get_db_config_service().get_all_config_sync(user_id=self.user_id)
        except Exception as error:
            logger.warning("Cannot read Context.dev settings: %s", type(error).__name__)
            config = {}
        return bool(context_dev_key(config))

    async def get_status(self) -> dict:
        return {"has_api_key": bool(await self._api_key()), "max_results": _MAX_RESULTS}

    async def search(self, query: str) -> list[dict]:
        api_key = await self._api_key()
        if not api_key:
            raise ContextDevSearchError("Context.dev 未配置 API Key")
        query = str(query or "").strip()
        if not query or len(query) > 500:
            raise ContextDevSearchError("Context.dev 搜索词长度应为 1 至 500 个字符")
        hosts = ai_config.context_dev_domains.strip()
        domains = [host.strip().lower() for host in hosts.split(",")] if hosts else []
        index = {"id": "web"}
        if domains:
            if len(domains) > 100 or any(not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z0-9-]+", d) for d in domains):
                raise ContextDevSearchError("请检查 CONTEXT_DEV_DOMAINS 配置")
            index["includeDomains"] = domains

        try:
            async with shared_http_session(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.post(
                    "https://api.context.dev/v1/search",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"query": query, "limit": _MAX_RESULTS, "index": index},
                    allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        raise ContextDevSearchError(f"Context.dev 搜索失败（HTTP {response.status}）")
                    payload = await response.json(content_type=None)
        except ContextDevSearchError:
            raise
        except Exception:
            raise ContextDevSearchError("Context.dev 搜索请求失败") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ContextDevSearchError("Context.dev 搜索结果格式无效")

        results = []
        for item in payload["results"]:
            if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                continue
            url = item["url"].strip()
            try:
                parsed = urlsplit(url)
                host = parsed.hostname
                _ = parsed.port
            except ValueError:
                continue
            if any(char.isspace() or ord(char) < 32 for char in url):
                continue
            if parsed.scheme not in ("http", "https") or not host or parsed.username is not None or "\\" in url:
                continue
            if domains and not any(host == domain or host.endswith("." + domain) for domain in domains):
                continue
            row = {
                "title": str(item.get("title") or host)[:300],
                "url": url,
                "content": str(item.get("description") or "")[:1200],
            }
            if not any(api_key in value for value in row.values()):
                results.append(row)
            if len(results) >= _MAX_RESULTS:
                break
        return results
