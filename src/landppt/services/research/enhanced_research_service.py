"""
Enhanced Research Service with SearXNG and Deep Content Analysis

This service integrates multiple search providers (Tavily, DeepSeek, SearXNG, Keenable, SearchApi, Automatio) with deep content
extraction and analysis using LangChain and BeautifulSoup for comprehensive research.
"""

import asyncio
import inspect
import logging
import time
from datetime import datetime
from typing import Dict, List, Optional, Any, Union
from dataclasses import dataclass

from langchain_core.documents import Document

from ...ai import get_ai_provider, AIMessage, MessageRole
from ...core.config import ai_config
from ..deep_research_service import DEEPResearchService, ResearchReport, ResearchStep
from ..prompts.system_prompts import SystemPrompts
from .searxng_provider import SearXNGContentProvider, SearXNGSearchResponse
from .keenable_provider import KeenableAccessError, KeenableContentProvider, KeenableSearchError
from .searchapi_provider import SearchApiAccessError, SearchApiContentProvider, SearchApiSearchError
from .automatio_provider import AutomatioAccessError, AutomatioContentProvider, AutomatioSearchError
from .content_extractor import WebContentExtractor, ExtractedContent
from ..runtime.ai_execution import scoped_ai_conversation

logger = logging.getLogger(__name__)


@dataclass
class EnhancedResearchStep:
    """Enhanced research step with multiple data sources"""
    step_number: int
    query: str
    description: str
    tavily_results: Optional[List[Dict[str, Any]]] = None
    searxng_results: Optional[SearXNGSearchResponse] = None
    extracted_content: Optional[List[ExtractedContent]] = None
    analysis: str = ""
    completed: bool = False
    duration: float = 0.0
    deepseek_results: Optional[List[Dict[str, Any]]] = None
    keenable_results: Optional[List[Dict[str, Any]]] = None
    searchapi_results: Optional[List[Dict[str, Any]]] = None
    automatio_results: Optional[List[Dict[str, Any]]] = None


@dataclass
class EnhancedResearchReport:
    """Enhanced research report with comprehensive data"""
    topic: str
    language: str
    steps: List[EnhancedResearchStep]
    executive_summary: str
    key_findings: List[str]
    recommendations: List[str]
    sources: List[str]
    content_analysis: Dict[str, Any]
    created_at: datetime
    total_duration: float
    provider_stats: Dict[str, Any]


class EnhancedResearchService:
    """Enhanced research service with multiple providers and deep content analysis"""
    
    def __init__(self, user_id: Optional[int] = None):
        self.user_id = user_id
        self._ai_provider = None  # 缓存的AI提供者
        self.deep_research_service = DEEPResearchService(user_id=user_id)
        self.deepseek_provider = self.deep_research_service.deepseek_provider
        self.searxng_provider = SearXNGContentProvider(user_id=user_id)
        self.keenable_provider = KeenableContentProvider(user_id=user_id)
        self.searchapi_provider = SearchApiContentProvider(user_id=user_id)
        self.automatio_provider = AutomatioContentProvider(user_id=user_id)
        self.content_extractor = WebContentExtractor()
        
        # Text processing - 使用基于 max_tokens 的简单快速分块策略
        # 保存 FastChunker 类引用，在使用时动态实例化以获取用户配置的 max_tokens
        self.FastChunkerClass = None
        try:
            # 尝试导入 FastChunker
            import sys
            import os
            sys.path.append(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
            from summeryanyfile.core.chunkers.fast_chunker import FastChunker
            
            self.FastChunkerClass = FastChunker
            logger.info(f"FastChunker 类已加载，将在使用时动态获取用户配置的 max_tokens")
        except ImportError as e:
            logger.warning(f"无法导入 FastChunker，使用简单分块策略: {e}")
            # 回退到简单的分块策略
            self.FastChunkerClass = None
        
    @property
    def ai_provider(self):
        """Get AI provider - 同步版本，用于兼容现有代码"""
        if self._ai_provider:
            return self._ai_provider
        return get_ai_provider()

    async def _emit_stream_event(self, event_callback, event: Dict[str, Any]) -> None:
        """Best-effort event emission for enhanced research streaming."""
        if not event_callback:
            return
        try:
            maybe_awaitable = event_callback(event)
            if inspect.isawaitable(maybe_awaitable):
                await maybe_awaitable
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Failed to emit enhanced research event: {exc}")

    async def _collect_llm_response(
        self,
        prompt: str,
        *,
        temperature: float,
        event_callback=None,
        stage: str,
        title: str,
        step_number: Optional[int] = None,
    ) -> str:
        """Collect a full LLM response while emitting every visible chunk."""
        await self._emit_stream_event(
            event_callback,
            {
                "type": "llm_start",
                "stage": stage,
                "title": title,
                "step_number": step_number,
            },
        )

        ai_provider = await self.get_ai_provider_async()
        prompt = SystemPrompts.with_text_cache_prefix(prompt)
        chunks: List[str] = []

        try:
            async for chunk in ai_provider.stream_text_completion(
                prompt=prompt,
                temperature=temperature,
            ):
                if not chunk:
                    continue
                chunks.append(chunk)
                await self._emit_stream_event(
                    event_callback,
                    {
                        "type": "llm_chunk",
                        "stage": stage,
                        "title": title,
                        "step_number": step_number,
                        "content": chunk,
                    },
                )
        except Exception as stream_error:  # noqa: BLE001
            logger.warning(f"Streaming enhanced research LLM response failed for stage '{stage}': {stream_error}")
            response = await ai_provider.text_completion(prompt=prompt, temperature=temperature)
            fallback_content = (response.content or "").strip()
            if fallback_content:
                chunks.append(fallback_content)
                await self._emit_stream_event(
                    event_callback,
                    {
                        "type": "llm_chunk",
                        "stage": stage,
                        "title": title,
                        "step_number": step_number,
                        "content": fallback_content,
                    },
                )

        content = "".join(chunks).strip()
        await self._emit_stream_event(
            event_callback,
            {
                "type": "llm_complete",
                "stage": stage,
                "title": title,
                "step_number": step_number,
                "content_length": len(content),
            },
        )
        return content
    
    async def get_ai_provider_async(self):
        """Get AI provider from user database config - 异步版本"""
        if self.user_id is not None:
            try:
                from ..db_config_service import get_user_ai_provider
                provider = await get_user_ai_provider(self.user_id)
                if provider:
                    logger.info(f"EnhancedResearchService: Using AI provider from user database config (user_id={self.user_id})")
                    return provider
            except Exception as e:
                logger.warning(f"Failed to get user AI provider from database: {e}")
                from ..managed_provider_service import ManagedProviderError
                if isinstance(e, ManagedProviderError):
                    raise
        
        # 回退到全局配置
        return get_ai_provider()
    
    def is_available(self) -> bool:
        """Check if enhanced research service is available"""
        # At least one search provider must be available
        tavily_available = self.deep_research_service.is_tavily_available()
        deepseek_available = self.deepseek_provider.is_available()
        searxng_available = self.searxng_provider.is_available()
        ai_available = self.ai_provider is not None
        
        provider = self.deep_research_service._get_research_provider_sync()
        if provider == 'deepseek':
            return ai_available and deepseek_available
        if provider == 'keenable':
            return ai_available
        if provider == 'searchapi':
            return ai_available and self.searchapi_provider.is_available()
        if provider == 'automatio':
            return ai_available and self.automatio_provider.is_available()
        return ai_available and (tavily_available or searxng_available)
    
    def get_available_providers(self) -> List[str]:
        """Get list of available search providers"""
        providers = []
        if self.deep_research_service.is_tavily_available():
            providers.append('tavily')
        if self.deepseek_provider.is_available():
            providers.append('deepseek')
        if self.searxng_provider.is_available():
            providers.append('searxng')
        # Keenable is keyless, so only advertise it when it has been selected.
        if self.deep_research_service._get_research_provider_sync() == 'keenable':
            providers.append('keenable')
        if self.searchapi_provider.is_available():
            providers.append('searchapi')
        if self.automatio_provider.is_available():
            providers.append('automatio')
        return providers

    async def _get_user_max_tokens(self) -> int:
        """从用户数据库配置获取 max_tokens，回退到全局配置"""
        if self.user_id is not None:
            try:
                from ..db_config_service import get_db_config_service
                config_service = get_db_config_service()
                user_config = await config_service.get_all_config(user_id=self.user_id)
                if user_config.get('max_tokens'):
                    try:
                        max_tokens = int(user_config['max_tokens'])
                        logger.info(f"从用户配置获取 max_tokens={max_tokens}")
                        return max_tokens
                    except (ValueError, TypeError):
                        pass
            except Exception as e:
                logger.warning(f"获取用户 max_tokens 配置失败: {e}")
        
        # 回退到全局配置
        return ai_config.max_tokens

    async def _get_research_provider_async(self) -> str:
        return await self.deep_research_service._get_research_provider_async()

    async def split_text_async(self, text: str) -> List[str]:
        """
        异步分块文本，使用用户配置的 max_tokens
        
        Args:
            text: 要分块的文本
            
        Returns:
            文本块列表
        """
        if self.FastChunkerClass:
            # 动态获取用户配置的 max_tokens
            max_tokens = await self._get_user_max_tokens()
            try:
                # 动态创建 FastChunker 实例
                text_splitter = self.FastChunkerClass(max_tokens=max_tokens)
                logger.info(f"使用 FastChunker 进行文本分块，max_tokens={max_tokens}")
                chunks = text_splitter.chunk_text(text)
                return [chunk.content for chunk in chunks]
            except Exception as e:
                logger.warning(f"FastChunker 分块失败，使用简单分块策略: {e}")

        # 简单分块策略：基于 max_tokens 的快速分块
        max_tokens = await self._get_user_max_tokens()
        return self._simple_text_split(text, max_tokens)

    def split_text(self, text: str) -> List[str]:
        """
        同步分块文本（使用全局配置，建议使用 split_text_async）

        Args:
            text: 要分块的文本

        Returns:
            文本块列表
        """
        if self.FastChunkerClass:
            # 使用全局配置的 max_tokens
            try:
                text_splitter = self.FastChunkerClass(max_tokens=ai_config.max_tokens)
                chunks = text_splitter.chunk_text(text)
                return [chunk.content for chunk in chunks]
            except Exception as e:
                logger.warning(f"FastChunker 分块失败，使用简单分块策略: {e}")

        # 简单分块策略：基于 max_tokens 的快速分块
        return self._simple_text_split(text, ai_config.max_tokens)

    def _simple_text_split(self, text: str, max_tokens: int = None) -> List[str]:
        """
        简单的文本分块策略，基于 max_tokens

        Args:
            text: 要分块的文本
            max_tokens: 最大令牌数，如果为None则使用全局配置

        Returns:
            文本块列表
        """
        if not text.strip():
            return []

        # 使用传入的 max_tokens 或回退到全局配置
        effective_max_tokens = max_tokens if max_tokens is not None else ai_config.max_tokens
        
        # 估算每个 token 约 4 个字符
        chars_per_token = 4.0
        chunk_size_tokens = effective_max_tokens // 3  # 使用 max_tokens 的 1/3
        chunk_overlap_tokens = effective_max_tokens // 10  # 重叠 1/10

        max_chars = int(chunk_size_tokens * chars_per_token)
        overlap_chars = int(chunk_overlap_tokens * chars_per_token)

        if len(text) <= max_chars:
            return [text]

        chunks = []
        start = 0

        while start < len(text):
            end = min(start + max_chars, len(text))

            if end >= len(text):
                # 最后一个块
                remaining_text = text[start:]
                if remaining_text.strip():
                    chunks.append(remaining_text)
                break

            # 尝试在自然断点处分割
            chunk_text = text[start:end]
            split_point = self._find_natural_split_point(chunk_text)

            if split_point > 0:
                actual_end = start + split_point
                chunks.append(text[start:actual_end])
                start = actual_end - overlap_chars
            else:
                chunks.append(chunk_text)
                start = end - overlap_chars

            # 防止无限循环
            if start < 0:
                start = 0

        return [chunk for chunk in chunks if chunk.strip()]

    def _find_natural_split_point(self, text: str) -> int:
        """
        在文本中找到自然分割点

        Args:
            text: 要分析的文本

        Returns:
            分割点位置，如果没有找到返回0
        """
        # 分隔符优先级列表
        separators = ["\n\n", "\n", ". ", "。", "! ", "！", "? ", "？", "; ", "；", ", ", "，", " "]

        # 从文本后半部分开始查找
        search_start = len(text) // 2
        for separator in separators:
            pos = text.rfind(separator, search_start)
            if pos != -1:
                return pos + len(separator)

        return 0
    
    @scoped_ai_conversation("enhanced-research")
    async def conduct_enhanced_research(
        self,
        topic: str,
        language: str = "zh",
        context: Optional[Dict[str, Any]] = None,
        event_callback=None,
        *,
        research_provider: Optional[str] = None,
    ) -> EnhancedResearchReport:
        """
        Conduct comprehensive enhanced research with multiple providers

        Args:
            topic: Research topic
            language: Language for research and report
            context: Additional context information (scenario, audience, requirements, etc.)

        Returns:
            EnhancedResearchReport with comprehensive findings
        """
        start_time = time.time()
        logger.info(f"Starting enhanced research for topic: {topic}")

        try:
            research_provider = research_provider or await self._get_research_provider_async()
            # Step 1: Generate research plan with context
            research_plan = await self._generate_research_plan(
                topic,
                language,
                context,
                event_callback=event_callback,
            )
            await self._emit_stream_event(
                event_callback,
                {
                    "type": "plan",
                    "topic": topic,
                    "language": language,
                    "plan": research_plan,
                },
            )

            # Step 2: Execute research steps with multiple providers
            research_steps = []
            keenable_failure = None
            searchapi_failure = None
            automatio_failure = None
            provider_stats = {
                'tavily': 0, 'deepseek': 0, 'searxng': 0, 'keenable': 0, 'searchapi': 0, 'automatio': 0, 'content_extraction': 0
            }

            for i, step_plan in enumerate(research_plan, 1):
                await self._emit_stream_event(
                    event_callback,
                    {
                        "type": "step_started",
                        "step_number": i,
                        "total_steps": len(research_plan),
                        "query": step_plan.get("query", ""),
                        "description": step_plan.get("description", ""),
                    },
                )
                try:
                    step = await self._execute_enhanced_research_step(
                        i,
                        step_plan,
                        topic,
                        language,
                        provider_stats,
                        event_callback=event_callback,
                        research_provider=research_provider,
                    )
                    research_steps.append(step)
                except KeenableAccessError:
                    raise
                except KeenableSearchError as error:
                    keenable_failure = error
                    logger.warning("Keenable search failed at step %s: %s", i, error)
                except SearchApiAccessError:
                    raise
                except SearchApiSearchError as error:
                    searchapi_failure = error
                    logger.warning("SearchApi search failed at step %s: %s", i, error)
                except AutomatioAccessError:
                    raise
                except AutomatioSearchError as error:
                    automatio_failure = error
                    logger.warning("Automatio search failed at step %s: %s", i, error)

                # Add delay between steps
                if i < len(research_plan):
                    await asyncio.sleep(1)

            if keenable_failure is not None and not research_steps:
                raise KeenableSearchError("All Keenable searches failed.") from keenable_failure
            if searchapi_failure is not None and not research_steps:
                raise SearchApiSearchError("All SearchApi searches failed.") from searchapi_failure
            if automatio_failure is not None and not research_steps:
                raise AutomatioSearchError("All Automatio searches failed.") from automatio_failure

            # Step 3: Analyze all collected content
            content_analysis = await self._analyze_collected_content(
                research_steps,
                topic,
                language,
                event_callback=event_callback,
            )

            # Step 4: Generate comprehensive report
            report = await self._generate_enhanced_report(
                topic,
                language,
                research_steps,
                content_analysis,
                time.time() - start_time,
                provider_stats,
                event_callback=event_callback,
            )

            logger.info(f"Enhanced research completed in {report.total_duration:.2f} seconds")
            return report

        except Exception as e:
            logger.error(f"Enhanced research failed: {e}")
            raise
    
    async def _generate_research_plan(
        self,
        topic: str,
        language: str,
        context: Optional[Dict[str, Any]] = None,
        *,
        event_callback=None,
    ) -> List[Dict[str, str]]:
        """Generate research plan using AI with context information"""
        today = datetime.now().strftime("%Y-%m-%d")
        date_hint = f"当前日期/Current date：{today}\n"

        # Extract context information
        scenario = context.get('scenario', '通用') if context else '通用'
        target_audience = context.get('target_audience', '普通大众') if context else '普通大众'
        requirements = context.get('requirements', '') if context else ''
        ppt_style = context.get('ppt_style', 'general') if context else 'general'
        description = context.get('description', '') if context else ''

        # Build context description
        context_info = f"""
项目背景信息：
- 应用场景：{scenario}
- 目标受众：{target_audience}
- 具体要求：{requirements or '无特殊要求'}
- 演示风格：{ppt_style}
- 补充说明：{description or '无'}
"""

        prompt = f"""{date_hint}
作为专业研究员，请根据以下项目信息为主题制定精准的研究计划：

研究主题：{topic}
语言环境：{language}

{context_info}

请基于上述项目背景，生成多个针对性的搜索查询。每个查询应该：

1. **场景适配**：根据应用场景（{scenario}）调整研究重点和深度
2. **受众导向**：考虑目标受众（{target_audience}）的知识背景和关注点
3. **需求匹配**：紧密结合具体要求，确保研究内容的实用性

请严格按照以下JSON格式返回：

```json
[
    {{
        "query": "具体的搜索查询词",
        "description": "这个步骤的研究目标和预期收获"
    }}
]
```

要求：
- 查询词要具体、专业，能获取高质量信息
- 每个查询词不超过 128 个 Unicode 字符
- 根据应用场景和受众特点调整研究角度和深度
- 适合{language}语言环境的搜索习惯
- 每个查询都应该能产生独特且有价值的信息
- 确保研究内容与项目需求高度匹配
"""
        
        try:
            response_text = await self._collect_llm_response(
                prompt=prompt,
                temperature=0.7,
                event_callback=event_callback,
                stage="enhanced_research_plan",
                title="深度研究计划",
            )
            
            # Extract JSON from response
            import json
            import re

            json_match = re.search(r'```json\s*(.*?)\s*```', response_text, re.DOTALL)
            if json_match:
                plan_data = json.loads(json_match.group(1))
                if isinstance(plan_data, list) and len(plan_data) > 0:
                    return plan_data

            # Fallback parsing
            try:
                plan_data = json.loads(response_text)
                if isinstance(plan_data, list):
                    return plan_data
            except:
                pass
                
        except Exception as e:
            logger.error(f"Failed to generate AI research plan: {e}")
            raise Exception(f"Unable to generate research plan for topic '{topic}': {e}")
    
    async def _execute_enhanced_research_step(
        self,
        step_number: int,
        step_plan: Dict[str, str],
        topic: str,
        language: str,
        provider_stats: Dict[str, int],
        *,
        event_callback=None,
        research_provider: Optional[str] = None,
    ) -> EnhancedResearchStep:
        """Execute a single enhanced research step with multiple providers"""
        step_start_time = time.time()
        logger.info(f"Executing enhanced research step {step_number}: {step_plan['query']}")
        
        step = EnhancedResearchStep(
            step_number=step_number,
            query=step_plan['query'],
            description=step_plan['description']
        )
        
        # Determine which providers to use based on configuration
        research_provider = research_provider or await self._get_research_provider_async()
        use_tavily = research_provider in ['tavily', 'both']
        use_searxng = research_provider in ['searxng', 'both'] and self.searxng_provider.is_available()
        use_deepseek = research_provider == 'deepseek'
        use_keenable = research_provider == 'keenable'
        use_searchapi = research_provider == 'searchapi'
        use_automatio = research_provider == 'automatio'
        
        # Execute searches with available providers
        search_tasks = []
        
        if use_tavily:
            search_tasks.append(self._search_with_tavily(step_plan['query'], language))
        
        if use_searxng:
            search_tasks.append(self._search_with_searxng(step_plan['query'], language))
        if use_deepseek:
            search_tasks.append(self.deepseek_provider.search(step_plan['query'], ori_question=topic))
        if use_keenable:
            search_tasks.append(self.keenable_provider.search(step_plan['query'], language))
        if use_searchapi:
            search_tasks.append(self.searchapi_provider.search(step_plan['query'], language))
        if use_automatio:
            search_tasks.append(self.automatio_provider.search(step_plan['query'], language))
        
        # Execute searches concurrently
        search_results = await asyncio.gather(*search_tasks, return_exceptions=True)
        
        # Process search results
        tavily_results = None
        searxng_results = None
        deepseek_results = None
        keenable_results = None
        searchapi_results = None
        automatio_results = None
        
        result_index = 0
        if use_tavily:
            if not isinstance(search_results[result_index], Exception):
                tavily_results = search_results[result_index]
                provider_stats['tavily'] += 1
            result_index += 1
        
        if use_searxng:
            if result_index < len(search_results) and not isinstance(search_results[result_index], Exception):
                searxng_results = search_results[result_index]
                provider_stats['searxng'] += 1
            result_index += 1

        if use_deepseek:
            result = search_results[result_index]
            if isinstance(result, Exception):
                raise result
            deepseek_results = result
            provider_stats['deepseek'] = provider_stats.get('deepseek', 0) + 1
            result_index += 1

        if use_keenable:
            result = search_results[result_index]
            if isinstance(result, KeenableSearchError):
                raise result
            if isinstance(result, Exception):
                raise KeenableSearchError(f"Keenable request failed ({type(result).__name__})") from result
            if isinstance(result, BaseException):
                raise result
            keenable_results = result
            provider_stats['keenable'] = provider_stats.get('keenable', 0) + 1
            result_index += 1

        if use_searchapi:
            result = search_results[result_index]
            if isinstance(result, SearchApiSearchError):
                raise result
            if isinstance(result, Exception):
                raise SearchApiSearchError(f"SearchApi request failed ({type(result).__name__})") from result
            if isinstance(result, BaseException):
                raise result
            searchapi_results = result
            provider_stats['searchapi'] = provider_stats.get('searchapi', 0) + 1
            result_index += 1

        if use_automatio:
            result = search_results[result_index]
            if isinstance(result, AutomatioSearchError):
                raise result
            if isinstance(result, Exception):
                raise AutomatioSearchError(f"Automatio request failed ({type(result).__name__})") from result
            if isinstance(result, BaseException):
                raise result
            automatio_results = result
            provider_stats['automatio'] = provider_stats.get('automatio', 0) + 1
        
        step.tavily_results = tavily_results
        step.searxng_results = searxng_results
        step.deepseek_results = deepseek_results
        step.keenable_results = keenable_results
        step.searchapi_results = searchapi_results
        step.automatio_results = automatio_results

        await self._emit_stream_event(
            event_callback,
            {
                "type": "search_results",
                "step_number": step_number,
                "query": step.query,
                "description": step.description,
                "tavily_results": tavily_results or [],
                "searxng_results": searxng_results.to_dict() if searxng_results else None,
                "deepseek_results": deepseek_results or [],
                "keenable_results": keenable_results or [],
                "searchapi_results": searchapi_results or [],
                "automatio_results": automatio_results or [],
            },
        )
        
        # Extract content from URLs if enabled
        if ai_config.research_enable_content_extraction:
            urls = self._collect_urls_from_results(
                tavily_results, searxng_results, deepseek_results, keenable_results, searchapi_results,
                automatio_results
            )
            if urls:
                if use_deepseek:
                    step.extracted_content = await self._fetch_with_deepseek(urls[:10])
                else:
                    step.extracted_content = await self.content_extractor.extract_multiple(
                        urls[:10], max_concurrent=3  # Limit to top 10 URLs
                    )
                provider_stats['content_extraction'] += len(step.extracted_content or [])
                await self._emit_stream_event(
                    event_callback,
                    {
                        "type": "extracted_content",
                        "step_number": step_number,
                        "query": step.query,
                        "description": step.description,
                        "results": [content.to_dict() for content in (step.extracted_content or [])],
                    },
                )
        
        # Analyze collected data
        step.analysis = await self._analyze_step_data(
            step,
            topic,
            language,
            event_callback=event_callback,
        )
        step.completed = True
        step.duration = time.time() - step_start_time

        await self._emit_stream_event(
            event_callback,
            {
                "type": "step_complete",
                "step_number": step_number,
                "query": step.query,
                "description": step.description,
                "duration": step.duration,
            },
        )
        
        logger.info(f"Completed enhanced research step {step_number} in {step.duration:.2f}s")
        return step

    async def _search_with_tavily(self, query: str, language: str) -> Optional[List[Dict[str, Any]]]:
        """Search using Tavily provider"""
        try:
            return await self.deep_research_service._tavily_search(query, language)
        except Exception as e:
            logger.warning(f"Tavily search failed: {e}")
            return None

    async def _search_with_searxng(self, query: str, language: str) -> Optional[SearXNGSearchResponse]:
        """Search using SearXNG provider"""
        try:
            return await self.searxng_provider.search(query, language)
        except Exception as e:
            logger.warning(f"SearXNG search failed: {e}")
            return None

    def _collect_urls_from_results(self, tavily_results: Optional[List[Dict[str, Any]]],
                                 searxng_results: Optional[SearXNGSearchResponse],
                                 deepseek_results: Optional[List[Dict[str, Any]]] = None,
                                 keenable_results: Optional[List[Dict[str, Any]]] = None,
                                 searchapi_results: Optional[List[Dict[str, Any]]] = None,
                                 automatio_results: Optional[List[Dict[str, Any]]] = None) -> List[str]:
        """Collect URLs from all search results"""
        urls = []

        # Collect from providers that return normalized result dictionaries.
        for results in (tavily_results, deepseek_results, keenable_results, searchapi_results, automatio_results):
            for result in results or []:
                url = result.get('url')
                if url and url not in urls:
                    urls.append(url)

        # Collect from SearXNG results
        if searxng_results:
            for result in searxng_results.results:
                if result.url and result.url not in urls:
                    urls.append(result.url)

        return urls

    async def _fetch_with_deepseek(self, urls: List[str]) -> List[ExtractedContent]:
        semaphore = asyncio.Semaphore(3)

        async def fetch(url):
            async with semaphore:
                try:
                    result = await self.deepseek_provider.fetch(url)
                    if result['content']:
                        return ExtractedContent(**result, metadata={'provider': 'deepseek'})
                except Exception as exc:
                    logger.warning("DeepSeek content extraction failed: %s", exc)
            return None

        results = await asyncio.gather(*(fetch(url) for url in urls))
        return [result for result in results if result is not None]

    async def _analyze_step_data(
        self,
        step: EnhancedResearchStep,
        topic: str,
        language: str,
        *,
        event_callback=None,
    ) -> str:
        """Analyze data collected in a research step"""

        # Prepare content for analysis
        content_parts = []

        if step.deepseek_results:
            content_parts.append("=== DeepSeek搜索结果 ===")
            for i, result in enumerate(step.deepseek_results[:5], 1):
                content_parts.append(f"{i}. {result.get('title', '')}")
                content_parts.append(f"   URL: {result.get('url', '')}")
                content_parts.append(f"   内容: {result.get('content', '')[:800]}")
                content_parts.append("")

        # Add Tavily results
        if step.tavily_results:
            content_parts.append("=== Tavily搜索结果 ===")
            for i, result in enumerate(step.tavily_results[:5], 1):
                content_parts.append(f"{i}. {result.get('title', 'No title')}")
                content_parts.append(f"   URL: {result.get('url', 'No URL')}")
                content_parts.append(f"   内容: {result.get('content', 'No content')[:300]}...")
                content_parts.append("")

        # Add SearXNG results
        if step.searxng_results:
            content_parts.append("=== SearXNG搜索结果 ===")
            for i, result in enumerate(step.searxng_results.results[:5], 1):
                content_parts.append(f"{i}. {result.title}")
                content_parts.append(f"   URL: {result.url}")
                content_parts.append(f"   内容: {result.content[:300]}...")
                content_parts.append("")

        if step.keenable_results:
            content_parts.append("=== Keenable搜索结果 ===")
            for i, result in enumerate(step.keenable_results[:5], 1):
                content_parts.append(f"{i}. {result.get('title', 'No title')}")
                content_parts.append(f"   URL: {result.get('url', 'No URL')}")
                content_parts.append(f"   内容: {result.get('content', 'No content')[:300]}...")
                content_parts.append("")

        if step.searchapi_results:
            content_parts.append("=== SearchApi搜索结果 ===")
            for i, result in enumerate(step.searchapi_results[:5], 1):
                content_parts.append(f"{i}. {result.get('title', 'No title')}")
                content_parts.append(f"   URL: {result.get('url', 'No URL')}")
                content_parts.append(f"   内容: {result.get('content', 'No content')[:300]}...")
                content_parts.append("")

        if step.automatio_results:
            content_parts.append("=== Automatio搜索结果 ===")
            for i, result in enumerate(step.automatio_results[:5], 1):
                content_parts.append(f"{i}. {result.get('title', 'No title')}")
                content_parts.append(f"   URL: {result.get('url', 'No URL')}")
                content_parts.append(f"   内容: {result.get('content', 'No content')[:300]}...")
                content_parts.append("")

        # Add extracted content
        if step.extracted_content:
            content_parts.append("=== 深度内容提取 ===")
            for i, content in enumerate(step.extracted_content[:3], 1):
                content_parts.append(f"{i}. {content.title}")
                content_parts.append(f"   URL: {content.url}")
                content_parts.append(f"   内容: {content.content[:500]}...")
                content_parts.append("")

        combined_content = "\n".join(content_parts)

        # Generate analysis
        today = datetime.now().strftime("%Y-%m-%d")
        date_hint = f"当前日期/Current date：{today}\n"
        analysis_prompt = f"""{date_hint}
作为专业研究分析师，请分析以下搜索结果并提供深入见解：

研究主题：{topic}
研究步骤：{step.description}
搜索查询：{step.query}

搜索结果：
{combined_content}

请提供：
1. 关键信息总结
2. 重要发现和洞察
3. 数据质量评估
4. 与研究主题的相关性分析

要求：
- 分析要深入、专业
- 突出最有价值的信息
- 指出信息的可靠性
- 语言使用{language}
"""

        try:
            return await self._collect_llm_response(
                prompt=analysis_prompt,
                temperature=0.3,
                event_callback=event_callback,
                stage="enhanced_step_analysis",
                title=f"深度研究分析 #{step.step_number}",
                step_number=step.step_number,
            )
        except Exception as e:
            logger.warning(f"Failed to generate step analysis: {e}")
            return f"分析步骤 {step.step_number}: {step.description}\n查询: {step.query}\n收集到相关信息，等待进一步分析。"

    async def _analyze_collected_content(
        self,
        steps: List[EnhancedResearchStep],
        topic: str,
        language: str,
        *,
        event_callback=None,
    ) -> Dict[str, Any]:
        """Analyze all collected content for patterns and insights"""

        # Collect all content
        all_content = []
        total_sources = 0
        content_stats = {
            'tavily_results': 0,
            'deepseek_results': 0,
            'searxng_results': 0,
            'keenable_results': 0,
            'searchapi_results': 0,
            'automatio_results': 0,
            'extracted_pages': 0,
            'total_words': 0
        }

        for step in steps:
            if step.deepseek_results:
                content_stats['deepseek_results'] += len(step.deepseek_results)
                total_sources += len(step.deepseek_results)
            if step.tavily_results:
                content_stats['tavily_results'] += len(step.tavily_results)
                total_sources += len(step.tavily_results)

            if step.searxng_results:
                content_stats['searxng_results'] += len(step.searxng_results.results)
                total_sources += len(step.searxng_results.results)

            if step.keenable_results:
                content_stats['keenable_results'] += len(step.keenable_results)
                total_sources += len(step.keenable_results)

            if step.searchapi_results:
                content_stats['searchapi_results'] += len(step.searchapi_results)
                total_sources += len(step.searchapi_results)

            if step.automatio_results:
                content_stats['automatio_results'] += len(step.automatio_results)
                total_sources += len(step.automatio_results)

            if step.extracted_content:
                content_stats['extracted_pages'] += len(step.extracted_content)
                for content in step.extracted_content:
                    content_stats['total_words'] += content.word_count

            all_content.append(step.analysis)

        # Generate comprehensive analysis
        combined_analysis = "\n\n".join(all_content)

        analysis_prompt = f"""
当前日期/Current date：{datetime.now().strftime("%Y-%m-%d")}

作为高级研究分析师，请对以下研究主题进行综合分析：

研究主题：{topic}
语言：{language}

各步骤分析结果：
{combined_analysis}

请提供综合性分析，包括：
1. 跨步骤的关键模式和趋势
2. 信息的一致性和矛盾点
3. 研究的完整性评估
4. 重要的知识空白
5. 信息来源的多样性和可靠性

要求：
- 分析要全面、深入
- 识别重要的连接和关系
- 评估研究质量
- 使用{language}语言
"""

        try:
            comprehensive_analysis = await self._collect_llm_response(
                prompt=analysis_prompt,
                temperature=0.3,
                event_callback=event_callback,
                stage="enhanced_comprehensive_analysis",
                title="跨步骤综合分析",
            )

            return {
                'comprehensive_analysis': comprehensive_analysis,
                'content_stats': content_stats,
                'total_sources': total_sources,
                'analysis_quality': 'high' if total_sources >= 20 else 'medium' if total_sources >= 10 else 'basic'
            }
        except Exception as e:
            logger.warning(f"Failed to generate comprehensive analysis: {e}")
            return {
                'comprehensive_analysis': f"收集了来自{total_sources}个来源的信息，等待进一步分析。",
                'content_stats': content_stats,
                'total_sources': total_sources,
                'analysis_quality': 'basic'
            }

    async def _generate_enhanced_report(
        self,
        topic: str,
        language: str,
        steps: List[EnhancedResearchStep],
        content_analysis: Dict[str, Any],
        duration: float,
        provider_stats: Dict[str, Any],
        *,
        event_callback=None,
    ) -> EnhancedResearchReport:
        """Generate comprehensive enhanced research report"""

        # Collect all findings
        all_findings = []
        all_sources = []

        for step in steps:
            all_findings.append(step.analysis)

            # Collect sources
            for result in step.deepseek_results or []:
                url = result.get('url')
                if url and url not in all_sources:
                    all_sources.append(url)
            if step.tavily_results:
                for result in step.tavily_results:
                    url = result.get('url')
                    if url and url not in all_sources:
                        all_sources.append(url)

            if step.searxng_results:
                for result in step.searxng_results.results:
                    if result.url and result.url not in all_sources:
                        all_sources.append(result.url)

            if step.keenable_results:
                for result in step.keenable_results:
                    url = result.get('url')
                    if url and url not in all_sources:
                        all_sources.append(url)

            if step.searchapi_results:
                for result in step.searchapi_results:
                    url = result.get('url')
                    if url and url not in all_sources:
                        all_sources.append(url)

            if step.automatio_results:
                for result in step.automatio_results:
                    url = result.get('url')
                    if url and url not in all_sources:
                        all_sources.append(url)

        # Generate executive summary directly from research content
        summary_prompt = f"""
当前日期/Current date：{datetime.now().strftime("%Y-%m-%d")}

基于以下研究内容，为主题"{topic}"生成一个全面的研究摘要：

研究发现：
{chr(10).join(all_findings)}

综合分析：
{content_analysis.get('comprehensive_analysis', '')}

请生成一个包含以下内容的完整摘要：
1. 主要发现和关键信息
2. 重要洞察和趋势
3. 实用建议和推荐
4. 结论和要点

要求：
- 摘要要全面、专业、准确
- 突出最重要和最有价值的信息
- 包含具体的发现
- 语言使用{language}
"""

        try:
            executive_summary = await self._collect_llm_response(
                prompt=summary_prompt,
                temperature=0.3,
                event_callback=event_callback,
                stage="enhanced_report_summary",
                title="深度研究总结",
            )
        except Exception as e:
            logger.warning(f"Failed to generate executive summary: {e}")
            executive_summary = f"针对主题'{topic}'的综合研究报告，包含{len(steps)}个研究步骤的深入分析。"
        report = EnhancedResearchReport(
            topic=topic,
            language=language,
            steps=steps,
            executive_summary=executive_summary,
            key_findings=[],  # 不再单独提取关键发现
            recommendations=[],  # 不再单独生成建议
            sources=all_sources,
            content_analysis=content_analysis,
            created_at=datetime.now(),
            total_duration=duration,
            provider_stats=provider_stats
        )
        await self._emit_stream_event(
            event_callback,
            {
                "type": "report_ready",
                "topic": topic,
                "language": language,
                "executive_summary": executive_summary,
                "content_analysis": content_analysis,
                "sources": all_sources,
            },
        )
        return report

    def get_status(self) -> Dict[str, Any]:
        """Get enhanced research service status"""
        return {
            'service': 'enhanced_research',
            'available': self.is_available(),
            'providers': {
                'tavily': self.deep_research_service.is_tavily_available(),
                'deepseek': self.deepseek_provider.is_available(),
                'searxng': self.searxng_provider.is_available(),
                'keenable': self.keenable_provider.is_available(),
                'searchapi': self.searchapi_provider.is_available(),
                'automatio': self.automatio_provider.is_available(),
                'content_extraction': ai_config.research_enable_content_extraction
            },
            'configuration': {
                'research_provider': self.deep_research_service._get_research_provider_sync(),
                'enable_content_extraction': ai_config.research_enable_content_extraction,
                'max_content_length': ai_config.research_max_content_length,
                'extraction_timeout': ai_config.research_extraction_timeout
            },
            'ai_provider': ai_config.default_ai_provider
        }
