import asyncio
import base64
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from ...api.models import (
    PPTGenerationRequest,
    PPTOutline,
    EnhancedPPTOutline,
    SlideContent,
    PPTProject,
    TodoBoard,
    FileOutlineGenerationResponse,
)
from ...ai import get_ai_provider, get_role_provider, AIMessage, MessageRole
from ...ai.base import TextContent, ImageContent
from ...core.config import ai_config, app_config
from ..audience_content import is_production_direction, slide_text_blocks
from ..runtime.ai_execution import ExecutionContext
from ..prompts import prompts_manager
from ..research.enhanced_research_service import EnhancedResearchService
from ..research.enhanced_report_generator import EnhancedReportGenerator
from ..pyppeteer_pdf_converter import get_pdf_converter
from ..image.image_service import ImageService
from ..image.adapters.ppt_prompt_adapter import PPTSlideContext
from ...utils.thread_pool import run_blocking_io, to_thread
from .composition_planning_service import guidance_fingerprint


logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .slide_html_validation_service import SlideHtmlValidationService

class SlideHtmlRecoveryService:
    """Extracted logic from SlideHtmlValidationService."""

    def __init__(self, service: 'SlideHtmlValidationService'):
        self._service = service

    def __getattr__(self, name: str):
        return getattr(self._service, name)

    async def _generate_html_with_retry(self, context: str, system_prompt: str, slide_data: Dict[str, Any], page_number: int, total_pages: int, max_retries: int=3) -> str:
        """Generate HTML with retry mechanism for incomplete responses"""
        slide_data.pop("_generation_degraded", None)
        leaked_directions = False
        for attempt in range(max_retries):
            try:
                logger.info(f'Generating HTML for slide {page_number}, attempt {attempt + 1}/{max_retries}')
                retry_context = context
                if attempt > 0:
                    retry_context += f'\n\n    **重要提醒（第{attempt + 1}次尝试）：**\n    - 前面的尝试可能生成了不完整的HTML，请确保这次生成完整的HTML文档\n    - 必须包含完整的HTML结构：<!DOCTYPE html>, <html>, <head>, <body>等标签\n    - 确保所有标签都正确闭合\n    - 使用markdown代码块格式：```html\n[完整HTML代码]\n```\n    - 不要截断HTML代码，确保以</html>结束\n    '
                if leaked_directions:
                    retry_context += "\n上次画面出现了制作说明。仅保留面向观众的主题文案与必要图例。"
                brief = slide_data.get("composition_brief")
                composition_in_prompt = bool(brief) and (
                    json.dumps(brief, ensure_ascii=False) in retry_context
                    or str(brief) in retry_context
                )
                logger.info(
                    "Composition prompt submission project=%s page=%s total_pages=%s attempt=%s "
                    "attached=%s brief_fingerprint=%s",
                    slide_data.get("_composition_project_id"), page_number, total_pages,
                    attempt + 1, composition_in_prompt,
                    guidance_fingerprint(brief) if composition_in_prompt else "none",
                )
                response = await self._text_completion_for_role('slide_generation', prompt=retry_context, system_prompt=system_prompt, temperature=max(0.1, ai_config.temperature), stream_response=True)
                logger.info(
                    "Slide completion page=%s attempt=%s model=%s finish_reason=%s usage=%s",
                    page_number, attempt + 1, getattr(response, "model", None),
                    getattr(response, "finish_reason", None), getattr(response, "usage", None),
                )
                try:
                    html_content = self._clean_html_response(response.content)
                    html_content = self._inject_anti_overflow_css(html_content)
                    if not html_content or len(html_content.strip()) < 50:
                        logger.warning(f'AI returned empty or too short HTML content for slide {page_number}')
                        continue
                    if any(is_production_direction(line) for line in slide_text_blocks(html_content)):
                        leaked_directions = True
                        logger.warning("Rejecting slide %s with visible production directions", page_number)
                        continue
                except Exception as e:
                    logger.error(f'Error cleaning HTML response for slide {page_number}: {e}')
                    continue
                validation_result = self._validate_html_completeness(html_content)
                logger.info(f"HTML validation result for slide {page_number}, attempt {attempt + 1}: Complete: {validation_result['is_complete']}, Errors: {len(validation_result['errors'])}, Missing elements: {len(validation_result['missing_elements'])}")
                if validation_result['is_complete']:
                    if validation_result['missing_elements']:
                        logger.warning(f"Missing elements (warnings only): {', '.join(validation_result['missing_elements'])}")
                    logger.info(f'Successfully generated complete HTML for slide {page_number} on attempt {attempt + 1}')
                    return await self._apply_auto_layout_repair(html_content, slide_data, page_number, total_pages)
                else:
                    if validation_result['missing_elements']:
                        logger.warning(f"Missing elements (warnings only): {', '.join(validation_result['missing_elements'])}")
                    if validation_result['errors']:
                        logger.error(f"Validation errors: {'; '.join(validation_result['errors'])}")
                    if validation_result['errors']:
                        logger.info(f'🔧 Attempting automatic parser fix for slide {page_number}')
                        parser_fixed_html = self._auto_fix_html_with_parser(html_content)
                        # Re-validate: "the string changed" is not evidence of a fix.
                        # Treating it as one made this branch always win on attempt 1
                        # and left the retry budget below unreachable.
                        if parser_fixed_html != html_content:
                            repaired_validation = self._validate_html_completeness(parser_fixed_html)
                            if repaired_validation['is_complete']:
                                logger.info(f'✅ Parser fix validated for slide {page_number}, returning fixed result')
                                return await self._apply_auto_layout_repair(parser_fixed_html, slide_data, page_number, total_pages)
                            logger.warning(
                                f'Parser fix for slide {page_number} still invalid: '
                                f"{'; '.join(repaired_validation['errors'])}"
                            )
                        else:
                            logger.info(f'🔧 Parser did not change HTML for slide {page_number}')
                        if attempt < max_retries - 1:
                            logger.info(f'🔄 HTML has errors after parser fix, retrying fresh generation for slide {page_number}...')
                            continue
                        else:
                            logger.warning(f'❌ All generation and parser fix attempts failed, using fallback for slide {page_number}')
                            fallback_html = self._generate_fallback_slide_html(slide_data, page_number, total_pages)
                            return await self._apply_auto_layout_repair(fallback_html, slide_data, page_number, total_pages)
                    else:
                        logger.info(f'✅ HTML is valid with only missing element warnings for slide {page_number}')
                        return await self._apply_auto_layout_repair(html_content, slide_data, page_number, total_pages)
            except Exception as e:
                error_msg = str(e)
                logger.error(f'Error in HTML generation attempt {attempt + 1} for slide {page_number}: {error_msg}')
                if 'Expecting value' in error_msg or 'JSON' in error_msg:
                    logger.warning(f'JSON parsing error detected, this might be due to malformed AI response')
                    if attempt < max_retries - 1:
                        logger.info('Waiting 1 second before retry due to JSON parsing error...')
                        await asyncio.sleep(1)
                        continue
                if attempt == max_retries - 1:
                    logger.error(f'All attempts failed with errors, using fallback for slide {page_number}')
                    fallback_html = self._generate_fallback_slide_html(slide_data, page_number, total_pages)
                    return await self._apply_auto_layout_repair(fallback_html, slide_data, page_number, total_pages)
                continue
        fallback_html = self._generate_fallback_slide_html(slide_data, page_number, total_pages)
        return await self._apply_auto_layout_repair(fallback_html, slide_data, page_number, total_pages)

    def _fix_incomplete_html(self, html_content: str, slide_data: Dict[str, Any], page_number: int, total_pages: int) -> str:
        """Try to fix incomplete HTML by adding missing elements"""
        import re
        html_content = html_content.strip()
        if len(html_content) < 50:
            return self._generate_fallback_slide_html(slide_data, page_number, total_pages)
        if not html_content.lower().startswith('<!doctype'):
            html_content = '<!DOCTYPE html>\n' + html_content
        if not re.search('<html[^>]*>', html_content, re.IGNORECASE):
            html_content = html_content.replace('<!DOCTYPE html>', '<!DOCTYPE html>\n<html lang="zh-CN">')
        if not re.search('</html>', html_content, re.IGNORECASE):
            html_content += '\n</html>'
        if not re.search('<head[^>]*>', html_content, re.IGNORECASE):
            head_section = '<head>\n        <meta charset="UTF-8">\n        <meta name="viewport" content="width=device-width, initial-scale=1.0">\n        <title>{}</title>\n    </head>'.format(slide_data.get('title', f'第{page_number}页'))
            html_content = re.sub('(<html[^>]*>)', '\\1\\n' + head_section, html_content, flags=re.IGNORECASE)
        elif not re.search('</head>', html_content, re.IGNORECASE):
            head_match = re.search('<head[^>]*>', html_content, re.IGNORECASE)
            if head_match:
                head_start = head_match.end()
                if not re.search('<meta[^>]*charset[^>]*>', html_content, re.IGNORECASE):
                    charset_meta = '\n    <meta charset="UTF-8">'
                    html_content = html_content[:head_start] + charset_meta + html_content[head_start:]
                if '<body' in html_content.lower():
                    html_content = re.sub('(<body[^>]*>)', '</head>\\n\\1', html_content, flags=re.IGNORECASE)
                elif '</title>' in html_content.lower():
                    html_content = re.sub('(</title>)', '\\1\\n</head>', html_content, flags=re.IGNORECASE)
                else:
                    html_content = re.sub('(<html[^>]*>.*?<head[^>]*>.*?)(<body|$)', '\\1\\n</head>\\n\\2', html_content, flags=re.IGNORECASE | re.DOTALL)
        if not re.search('<body[^>]*>', html_content, re.IGNORECASE):
            if '</head>' in html_content.lower():
                html_content = re.sub('(</head>)', '\\1\\n<body>', html_content, flags=re.IGNORECASE)
            else:
                html_content = re.sub('(<html[^>]*>)', '\\1\\n<body>', html_content, flags=re.IGNORECASE)
        if not re.search('</body>', html_content, re.IGNORECASE):
            html_content = re.sub('(</html>)', '</body>\\n\\1', html_content, flags=re.IGNORECASE)
        return html_content
