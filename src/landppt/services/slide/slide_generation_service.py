import asyncio
import logging
from collections import deque
from typing import TYPE_CHECKING, Any, Dict, Optional

from ...core.config import app_config
from .svg_page.render_mode import attach_render_mode


logger = logging.getLogger(__name__)

# How often the queue re-checks for a stop request while pages are generating.
CANCEL_POLL_SECONDS = 2.0


if TYPE_CHECKING:
    from ..enhanced_ppt_service import EnhancedPPTService


class SlideGenerationService:
    """Own the long-running slide generation orchestration workflow."""

    def __init__(self, service: "EnhancedPPTService"):
        self._service = service

    def __getattr__(self, name: str):
        return getattr(self._service, name)

    @staticmethod
    def _build_generated_slide_record(
        slide: Dict[str, Any],
        idx: int,
        html_content: Optional[str],
        error: Optional[BaseException],
    ) -> Dict[str, Any]:
        """Build the saved/streamed record for one finished page."""
        failure_reason = None
        if error is not None:
            failure_reason = str(error)
            html_content = (
                "<div style='padding: 50px; text-align: center; color: red;'>"
                f"生成失败：{failure_reason}</div>"
            )
        elif slide.get("_generation_degraded"):
            failure_reason = "页面生成尚未通过校验，请重新生成此页。"

        slide_data = {
            "page_number": idx + 1,
            "title": slide.get("title", f"第{idx+1}页"),
            "html_content": html_content,
            "is_user_edited": False,
        }
        if failure_reason is not None:
            # Flagged so the skip-existing check re-generates this page
            # instead of treating it as finished.
            slide_data["generation_failed"] = True
            slide_data["generation_error"] = failure_reason
        for key in ("composition_brief", "render_mode", "svg_report"):
            if slide.get(key):
                slide_data[key] = slide[key]
        return slide_data

    async def _generate_slides_streaming_impl(self, project_id: str):
            """Internal implementation of slide generation streaming"""
            try:
                import json
                import time
                db_manager_status = None
                cache = None

                project = await self.project_manager.get_project(project_id)
                if project and (getattr(project, "project_metadata", None) or {}).get("generation_mode") == "package":
                    from .package_generation.workflow import PackageWorkflow
                    async for chunk in PackageWorkflow(self._service).run(project_id):
                        yield chunk
                    return
                if not project:
                    error_data = {'error': '项目未找到'}
                    yield f"data: {json.dumps(error_data)}\n\n"
                    return

                # 检查并确保大纲数据正确
                outline = None
                slides = []

                # 首先尝试从项目中获取大纲
                if project.outline and isinstance(project.outline, dict):
                    outline = project.outline
                    slides = outline.get('slides', [])
                    logger.info(f"Found outline in project with {len(slides)} slides")

                # 如果没有slides或slides为空，尝试从数据库重新加载
                if not slides:
                    logger.info(f"No slides found in project outline, attempting to reload from database")
                    logger.error(f"DEBUG: Full outline structure for project {project_id}:")
                    logger.error(f"Outline type: {type(project.outline)}")
                    if project.outline:
                        logger.error(f"Outline keys: {list(project.outline.keys()) if isinstance(project.outline, dict) else 'Not a dict'}")
                        if isinstance(project.outline, dict) and 'slides' in project.outline:
                            logger.error(f"Slides type: {type(project.outline['slides'])}, content: {project.outline['slides']}")

                    try:
                        from ..db_project_manager import DatabaseProjectManager
                        db_manager = DatabaseProjectManager()

                        # 重新从数据库获取项目数据
                        fresh_project = await db_manager.get_project(project_id)
                        if fresh_project and fresh_project.outline:
                            outline = fresh_project.outline
                            slides = outline.get('slides', [])
                            logger.info(f"Reloaded outline from database with {len(slides)} slides")

                            # 更新内存中的项目数据
                            project.outline = outline
                        else:
                            logger.error(f"Failed to reload project from database or outline is None")
                            if fresh_project:
                                logger.error(f"Fresh project outline type: {type(fresh_project.outline)}")

                    except Exception as db_error:
                        logger.error(f"Failed to reload outline from database: {db_error}")
                        import traceback
                        logger.error(f"Database reload traceback: {traceback.format_exc()}")

                # 如果仍然没有slides，检查是否有大纲内容需要解析
                if not slides and outline and 'content' in outline:
                    logger.info(f"Found outline content, attempting to parse slides")
                    try:
                        # 尝试解析大纲内容
                        parsed_outline = self._parse_outline_content(outline['content'], project)
                        slides = parsed_outline.get('slides', [])
                        logger.info(f"Parsed {len(slides)} slides from outline content")

                        # 更新大纲数据
                        outline['slides'] = slides
                        project.outline = outline

                    except Exception as parse_error:
                        logger.error(f"Failed to parse outline content: {parse_error}")

                # 特殊处理：如果outline直接包含slides数组但为空，尝试从content字段解析
                if not slides and outline and isinstance(outline, dict):
                    # 检查是否有content字段包含JSON格式的大纲
                    content_field = outline.get('content', '')
                    if content_field and isinstance(content_field, str):
                        logger.info(f"Attempting to parse slides from content field")
                        try:
                            import json
                            # 尝试解析content字段中的JSON
                            content_data = json.loads(content_field)
                            if isinstance(content_data, dict) and 'slides' in content_data:
                                slides = content_data['slides']
                                logger.info(f"Successfully parsed {len(slides)} slides from content JSON")

                                # 更新outline中的slides
                                outline['slides'] = slides
                                project.outline = outline
                        except json.JSONDecodeError as json_error:
                            logger.error(f"Failed to parse content as JSON: {json_error}")
                        except Exception as content_error:
                            logger.error(f"Failed to extract slides from content: {content_error}")

                # 最后尝试：如果outline本身就是完整的大纲数据（包含title和slides）
                if not slides and outline and isinstance(outline, dict):
                    # 检查outline是否直接包含slides数组
                    direct_slides = outline.get('slides', [])
                    if direct_slides and isinstance(direct_slides, list):
                        slides = direct_slides
                        logger.info(f"Found {len(slides)} slides directly in outline")
                    # 或者检查是否有嵌套的大纲结构
                    elif 'outline' in outline and isinstance(outline['outline'], dict):
                        nested_slides = outline['outline'].get('slides', [])
                        if nested_slides and isinstance(nested_slides, list):
                            slides = nested_slides
                            logger.info(f"Found {len(slides)} slides in nested outline structure")

                # 额外调试：打印outline结构以便诊断
                if not slides:
                    logger.error(f"DEBUG: Full outline structure for project {project_id}:")
                    logger.error(f"Outline type: {type(outline)}")
                    if outline:
                        logger.error(f"Outline keys: {list(outline.keys()) if isinstance(outline, dict) else 'Not a dict'}")
                        if isinstance(outline, dict):
                            for key, value in outline.items():
                                logger.error(f"  {key}: {type(value)} - {len(value) if isinstance(value, (list, dict, str)) else value}")
                                if key == 'slides' and isinstance(value, list):
                                    logger.error(f"    Slides count: {len(value)}")
                                    if value:
                                        logger.error(f"    First slide: {value[0] if len(value) > 0 else 'None'}")
                                elif key == 'content' and isinstance(value, str):
                                    logger.error(f"    Content preview: {value[:200]}...")

                    # 尝试直接从outline中提取slides，不管结构如何
                    if isinstance(outline, dict):
                        # 递归搜索slides字段
                        def find_slides_recursive(obj, path=""):
                            if isinstance(obj, dict):
                                for k, v in obj.items():
                                    current_path = f"{path}.{k}" if path else k
                                    if k == 'slides' and isinstance(v, list) and v:
                                        logger.info(f"Found slides at path: {current_path} with {len(v)} items")
                                        return v
                                    elif isinstance(v, (dict, list)):
                                        result = find_slides_recursive(v, current_path)
                                        if result:
                                            return result
                            elif isinstance(obj, list):
                                for i, item in enumerate(obj):
                                    current_path = f"{path}[{i}]" if path else f"[{i}]"
                                    if isinstance(item, (dict, list)):
                                        result = find_slides_recursive(item, current_path)
                                        if result:
                                            return result
                            return None

                        found_slides = find_slides_recursive(outline)
                        if found_slides:
                            slides = found_slides
                            logger.info(f"Successfully found {len(slides)} slides through recursive search")

                # 最后的fallback：如果仍然没有slides，返回错误而不是生成默认大纲
                if not slides:
                    error_message = "❌ 错误：未找到PPT大纲数据，请先完成大纲生成步骤"
                    logger.error(f"No slides found for project {project_id}")
                    logger.error(f"Project outline structure: {type(project.outline)}")
                    if project.outline:
                        logger.error(f"Outline keys: {list(project.outline.keys()) if isinstance(project.outline, dict) else 'Not a dict'}")
                        if isinstance(project.outline, dict) and 'slides' in project.outline:
                            logger.error(f"Slides type: {type(project.outline['slides'])}, length: {len(project.outline['slides']) if isinstance(project.outline['slides'], list) else 'Not a list'}")
                    error_data = {'error': error_message}
                    yield f"data: {json.dumps(error_data)}\n\n"
                    return

                # 如果没有确认需求，使用默认需求配置
                if not project.confirmed_requirements:
                    logger.info(f"Project {project_id} has no confirmed requirements, using default configuration")
                    confirmed_requirements = {
                        "topic": project.topic,
                        "target_audience": "普通大众",
                        "focus_content": ["核心概念", "主要特点"],
                        "tech_highlights": ["技术要点", "实践应用"],
                        "page_count_settings": {"mode": "ai_decide"},
                        "ppt_style": "general",
                        "description": f"基于主题 '{project.topic}' 的PPT演示"
                    }
                else:
                    confirmed_requirements = project.confirmed_requirements

                # 页面绘制方式来自项目元数据；以运行时键注入，不改变创意指导的缓存指纹。
                render_mode = attach_render_mode(confirmed_requirements, project)
                logger.info("Slide render mode for project %s: %s", project_id, render_mode)

                # 确保我们有有效的大纲和slides数据
                if not outline:
                    outline = project.outline

                if not slides:
                    slides = outline.get('slides', []) if outline else []

                # 最终检查：如果仍然没有slides，返回错误
                if not slides:
                    error_message = "❌ 错误：大纲中没有幻灯片信息，请检查大纲生成是否完成"
                    logger.error(f"No slides found after all attempts for project {project_id}")
                    error_data = {'error': error_message}
                    yield f"data: {json.dumps(error_data)}\n\n"
                    return

                logger.info(f"Starting PPT generation for project {project_id} with {len(slides)} slides")

                # Mark PPT creation stage as running (important for reconnect/follow-mode streaming)
                db_manager_status = None
                generated_slide_indices: set[int] = set()
                processed_slide_indices: set[int] = set()
                # Slides whose generation raised. Kept separate from
                # generated_slide_indices so failures are neither billed nor
                # reported as successes.
                failed_slide_indices: set[int] = set()
                ppt_creation_started_at = time.time()
                credits_provider_name: str | None = None
                credits_reference_id: str | None = None
                credits_expected_new_slides = 0
                credits_should_bill = False
                try:
                    from ..db_project_manager import DatabaseProjectManager
                    db_manager_status = DatabaseProjectManager()
                    await db_manager_status.update_stage_status(
                        project_id,
                        "ppt_creation",
                        "running",
                        0.0,
                        {"started_at": ppt_creation_started_at}
                    )
                except Exception as status_error:
                    logger.warning(f"Failed to update PPT creation stage to running: {status_error}")

                async def sync_ppt_creation_progress(extra_result: Optional[Dict[str, Any]] = None) -> None:
                    if db_manager_status is None:
                        return

                    total_slides = len(slides)
                    progress_value = 0.0
                    if total_slides > 0:
                        progress_value = min((len(processed_slide_indices) / total_slides) * 100, 99.0)

                    result_payload = {
                        "started_at": ppt_creation_started_at,
                        "slides_count": total_slides,
                        "processed_slides": len(processed_slide_indices),
                    }
                    if extra_result:
                        result_payload.update(extra_result)

                    try:
                        await db_manager_status.update_stage_status(
                            project_id,
                            "ppt_creation",
                            "running",
                            progress_value,
                            result_payload,
                        )
                    except Exception as progress_error:
                        logger.warning(f"Failed to sync PPT creation progress: {progress_error}")

                # Credits check before generating any new slides (only for LandPPT official provider).
                if app_config.enable_credits_system and self.user_id is not None:
                    try:
                        _, slide_settings = await self.get_role_provider_async("slide_generation")
                        credits_provider_name = slide_settings.get("provider")
                        credits_should_bill = (credits_provider_name or "").strip().lower() == "landppt"
                    except Exception as provider_error:
                        logger.warning(f"Failed to resolve slide_generation provider for credits: {provider_error}")
                        credits_should_bill = False

                if credits_should_bill:
                    try:
                        from ..db_project_manager import DatabaseProjectManager
                        db_manager = DatabaseProjectManager()
                        existing_slides = await db_manager.list_slides(project_id)
                        existing_with_html = {
                            int(s.get("page_number", 0)) - 1
                            for s in (existing_slides or [])
                            if s and s.get("html_content") and int(s.get("page_number", 0)) > 0
                        }
                        credits_expected_new_slides = sum(
                            1 for idx in range(len(slides)) if idx not in existing_with_html
                        )
                    except Exception as scan_error:
                        logger.warning(f"Failed to pre-scan existing slides for credits: {scan_error}")
                        credits_expected_new_slides = len(slides)

                    if credits_expected_new_slides > 0:
                        credits_reference_id = f"{project_id}:ppt_creation:{int(ppt_creation_started_at * 1000)}"
                        try:
                            from ..credits_service import CreditsService
                            from ...database.database import AsyncSessionLocal

                            async with AsyncSessionLocal() as session:
                                credits_service = CreditsService(session)
                                required = credits_service.get_operation_cost(
                                    "slide_generation", credits_expected_new_slides
                                )
                                balance = await credits_service.get_balance(self.user_id)
                                if balance < required:
                                    message = f"积分不足，PPT生成需要{required}积分，当前余额{balance}积分"
                                    try:
                                        if db_manager_status is None:
                                            from ..db_project_manager import DatabaseProjectManager
                                            db_manager_status = DatabaseProjectManager()
                                        await db_manager_status.update_stage_status(
                                            project_id,
                                            "ppt_creation",
                                            "failed",
                                            None,
                                            {
                                                "message": message,
                                                "failed_at": time.time(),
                                                "required": required,
                                                "balance": balance,
                                                "provider": credits_provider_name,
                                            },
                                        )
                                    except Exception:
                                        pass
                                    yield f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"
                                    return
                        except Exception as credits_error:
                            message = f"积分检查失败: {credits_error}"
                            try:
                                if db_manager_status is None:
                                    from ..db_project_manager import DatabaseProjectManager
                                    db_manager_status = DatabaseProjectManager()
                                await db_manager_status.update_stage_status(
                                    project_id,
                                    "ppt_creation",
                                    "failed",
                                    None,
                                    {"message": message, "failed_at": time.time()},
                                )
                            except Exception:
                                pass
                            yield f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"
                            return

                # Cache service (used for cooperative cancellation)
                try:
                    from ..cache_service import get_cache_service
                    cache = await get_cache_service()
                except Exception:
                    cache = None

                # Load system prompt
                system_prompt = self._load_prompts_md_system_prompt()

                # Initialize slides data if not exists
                if not project.slides_data:
                    project.slides_data = []

                # 队列并发生成：始终保持最多 N 页在生成，任一页完成立即补位下一页。
                user_gen_config = await self._get_user_generation_config()
                parallel_enabled = user_gen_config["enable_parallel_generation"]
                max_in_flight = (
                    max(1, int(user_gen_config["parallel_slides_count"]))
                    if parallel_enabled else 1
                )
                design_context_prepared = False
                logger.info("📦 页面队列生成，最多同时生成 %d 页", max_in_flight)
                logger.info("创意指导模式：统一使用全局规则与页面类型指导")

                async def is_cancelled() -> bool:
                    """Cooperative cancellation (stop/pause button or API request)."""
                    try:
                        return bool(await self._is_slides_generation_cancelled(project_id, cache=cache))
                    except Exception as cancel_check_error:
                        # Never silently: a broken cancel check makes the stop
                        # button a no-op for the whole run.
                        logger.error(
                            "Cancellation check failed for project %s: %s",
                            project_id, cancel_check_error, exc_info=True
                        )
                        return False

                async def load_reusable_slide(idx: int) -> Optional[Dict[str, Any]]:
                    """Return the saved slide when it can be kept instead of regenerated."""
                    page_number = idx + 1
                    existing_slide = None
                    # 优先从数据库获取单个幻灯片的最新状态，避免并发请求时内存数据不一致
                    try:
                        from ..db_project_manager import DatabaseProjectManager
                        db_slide = await DatabaseProjectManager().get_single_slide(project_id, idx)
                        if db_slide and db_slide.get('html_content'):
                            existing_slide = db_slide
                    except Exception as db_error:
                        logger.warning(f"从数据库获取幻灯片失败，回退到内存数据: {db_error}")

                    if not existing_slide and project.slides_data:
                        for s in project.slides_data:
                            if s and s.get('page_number') == page_number:
                                existing_slide = s
                                break

                    if existing_slide and (existing_slide.get('render_mode') or 'html') != render_mode:
                        logger.info("第%d页绘制方式已改变，将重新生成", page_number)
                        return None
                    # A slide saved by a FAILED run holds an error div. It must not
                    # count as "already generated", or the broken page can never be
                    # repaired by re-running generation.
                    if (
                        existing_slide
                        and existing_slide.get('generation_failed')
                        and not existing_slide.get('is_user_edited', False)
                    ):
                        logger.info("第%d页上次生成失败，将重新生成", page_number)
                        return None
                    if existing_slide and existing_slide.get('html_content'):
                        return existing_slide
                    return None

                async def generate_page(idx: int, slide: Dict[str, Any]):
                    # Only produce HTML here; shared project state is updated by the
                    # dispatcher loop so concurrent pages never race on it.
                    try:
                        html_content = await self._generate_single_slide_html_with_prompts(
                            slide, confirmed_requirements, system_prompt,
                            idx + 1, len(slides), slides, project.slides_data, project_id
                        )
                        return html_content, None
                    except Exception as error:
                        return None, error

                pending_indices = deque(range(len(slides)))
                in_flight: Dict["asyncio.Task", int] = {}
                cancelled = False
                try:
                    while pending_indices or in_flight:
                        if await is_cancelled():
                            cancelled = True
                            break

                        # 补位：队列未满时持续派发下一页
                        skipped_any = False
                        while pending_indices and len(in_flight) < max_in_flight:
                            idx = pending_indices.popleft()
                            slide = slides[idx]
                            existing_slide = await load_reusable_slide(idx)
                            if existing_slide:
                                if existing_slide.get('is_user_edited', False):
                                    skip_message = f'第{idx+1}页已被用户编辑，跳过重新生成'
                                else:
                                    skip_message = f'第{idx+1}页已存在，跳过生成'
                                while len(project.slides_data) <= idx:
                                    project.slides_data.append(None)
                                project.slides_data[idx] = existing_slide
                                skip_data = {
                                    'type': 'slide_skipped',
                                    'current': idx + 1,
                                    'total': len(slides),
                                    'message': skip_message,
                                    'slide_data': existing_slide
                                }
                                yield f"data: {json.dumps(skip_data)}\n\n"
                                processed_slide_indices.add(idx)
                                skipped_any = True
                                continue

                            if not design_context_prepared:
                                await self._prepare_project_creative_guidance(
                                    project_id=project_id,
                                    slide_data=slides[0],
                                    confirmed_requirements=confirmed_requirements,
                                    all_slides=slides,
                                    total_pages=len(slides),
                                    prewarm_slide_guides=0,
                                    async_prewarm_remaining_slide_guides=True,
                                )
                                design_context_prepared = True

                            progress_data = {
                                'type': 'progress',
                                'current': idx + 1,
                                'total': len(slides),
                                'message': f'正在生成第{idx+1}页：{slide.get("title", "")}...'
                            }
                            yield f"data: {json.dumps(progress_data)}\n\n"
                            logger.info(f"Generating slide {idx+1}/{len(slides)}: {slide.get('title', '')}")
                            in_flight[asyncio.create_task(generate_page(idx, slide))] = idx

                        if skipped_any:
                            await sync_ppt_creation_progress()
                        if not in_flight:
                            continue

                        # 等待任一页完成；超时只为及时响应停止请求
                        done, _ = await asyncio.wait(
                            in_flight,
                            timeout=CANCEL_POLL_SECONDS,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for task in sorted(done, key=lambda t: in_flight[t]):
                            idx = in_flight.pop(task)
                            html_content, error = task.result()
                            if error:
                                logger.error(f"❌ 第{idx+1}页生成失败: {error}")
                            slide_data = self._build_generated_slide_record(
                                slides[idx], idx, html_content, error
                            )
                            generation_failed = bool(slide_data.get("generation_failed"))
                            if not generation_failed:
                                logger.info(f"✅ 第{idx+1}页生成成功")

                            while len(project.slides_data) <= idx:
                                project.slides_data.append(None)
                            project.slides_data[idx] = slide_data

                            # 保存到数据库（重连/跟随模式依赖已保存的页面）
                            try:
                                from ..db_project_manager import DatabaseProjectManager
                                project.updated_at = time.time()
                                if generation_failed:
                                    failed_slide_indices.add(idx)
                                else:
                                    generated_slide_indices.add(idx)
                                await DatabaseProjectManager().save_single_slide(
                                    project_id, idx, slide_data, skip_if_user_edited=True
                                )
                                logger.info(f"💾 第{idx+1}页已保存到数据库")
                            except Exception as save_error:
                                logger.error(f"保存第{idx+1}页失败: {save_error}")

                            yield f"data: {json.dumps({'type': 'slide', 'slide_data': slide_data})}\n\n"
                            processed_slide_indices.add(idx)
                            await sync_ppt_creation_progress(
                                {"last_error": str(error)} if error else None
                            )
                finally:
                    # Stop request, client disconnect or an unexpected error: in-flight
                    # pages are abandoned now and regenerate on the next run.
                    for task in in_flight:
                        task.cancel()
                    if in_flight:
                        await asyncio.gather(*in_flight, return_exceptions=True)
                        logger.info("已取消 %d 个进行中的页面生成", len(in_flight))
                    in_flight.clear()

                if cancelled:
                    cancel_message = "已收到停止请求，已停止生成。"
                    try:
                        if db_manager_status is None:
                            from ..db_project_manager import DatabaseProjectManager
                            db_manager_status = DatabaseProjectManager()
                        await db_manager_status.update_stage_status(
                            project_id,
                            "ppt_creation",
                            "cancelled",
                            None,
                            {"message": cancel_message, "cancelled_at": time.time()}
                        )
                    except Exception:
                        pass
                    yield f"data: {json.dumps({'type': 'error', 'message': cancel_message})}\n\n"
                    return

                # Generate combined HTML
                project.slides_html = self._combine_slides_to_full_html(
                    project.slides_data, outline.get('title', project.title)
                )
                # Only claim completion when every page actually rendered. A partially
                # failed run stays in_progress so the user can retry: the good pages
                # are skipped and the flagged failures regenerate.
                has_failures = bool(failed_slide_indices)
                project.status = "in_progress" if has_failures else "completed"
                project.updated_at = time.time()

                # Update project status and stage completion (slides already saved individually)
                try:
                    from ..db_project_manager import DatabaseProjectManager
                    db_manager = DatabaseProjectManager()

                    # Update project with final slides_html and slides_data (without recreating individual slides)
                    await db_manager.update_project_data(project_id, {
                        "slides_html": project.slides_html,
                        "slides_data": project.slides_data,
                        "status": project.status,
                        "updated_at": time.time()
                    })
                    logger.info(f"Successfully updated project data for project {project_id}")

                    failed_pages = sorted(index + 1 for index in failed_slide_indices)
                    if has_failures:
                        await db_manager.update_stage_status(
                            project_id,
                            "ppt_creation",
                            "failed",
                            None,
                            {
                                "slides_count": len(slides),
                                "failed_pages": failed_pages,
                                "succeeded_count": len(slides) - len(failed_pages),
                                "message": f"以下页面生成失败：{failed_pages}",
                                "failed_at": time.time(),
                            }
                        )
                        logger.warning(
                            "PPT creation for project %s finished with %d failed page(s): %s",
                            project_id, len(failed_pages), failed_pages
                        )
                    else:
                        await db_manager.update_stage_status(
                            project_id,
                            "ppt_creation",
                            "completed",
                            100.0,
                            {"slides_count": len(slides), "completed_at": time.time()}
                        )
                        logger.info(f"Successfully updated PPT creation stage to completed for project {project_id}")

                except Exception as save_error:
                    logger.error(f"Failed to update project status in database: {save_error}")
                    # Continue anyway, as the data is still in memory

                # Bill credits once per PPT creation run (best-effort; only for billable providers).
                if (
                    app_config.enable_credits_system
                    and credits_should_bill
                    and credits_reference_id
                    and self.user_id is not None
                    and generated_slide_indices
                ):
                    try:
                        from sqlalchemy import select, func
                        from ...database.models import CreditTransaction
                        from ...database.database import AsyncSessionLocal
                        from ..credits_service import CreditsService

                        async with AsyncSessionLocal() as session:
                            billed_stmt = select(func.count(CreditTransaction.id)).where(
                                CreditTransaction.user_id == self.user_id,
                                CreditTransaction.transaction_type == "consume",
                                CreditTransaction.reference_id == credits_reference_id,
                                CreditTransaction.amount < 0,
                            )
                            already_billed = (await session.execute(billed_stmt)).scalar() or 0
                            if not already_billed:
                                credits_service = CreditsService(session)
                                billed_ok, billed_msg = await credits_service.consume_credits(
                                    user_id=self.user_id,
                                    operation_type="slide_generation",
                                    quantity=len(generated_slide_indices),
                                    description=f"PPT generation: {getattr(project, 'topic', '')}",
                                    reference_id=credits_reference_id,
                                )
                                if billed_ok:
                                    logger.info(
                                        "Billed %s slides for project %s (%s): %s",
                                        len(generated_slide_indices),
                                        project_id,
                                        credits_reference_id,
                                        billed_msg,
                                    )
                                else:
                                    logger.warning(
                                        "Slide credits billing skipped/failed for project %s: %s",
                                        project_id,
                                        billed_msg,
                                    )
                    except Exception as billing_error:
                        logger.error(
                            "Credits consumption error for ppt_creation (project=%s): %s",
                            project_id,
                            billing_error,
                            exc_info=True,
                        )

                # Send completion message. Report the real outcome: previously this
                # always claimed every page succeeded, even when pages were error divs.
                if has_failures:
                    failed_pages = sorted(index + 1 for index in failed_slide_indices)
                    complete_response = {
                        'type': 'complete',
                        'partial': True,
                        'failed_pages': failed_pages,
                        'succeeded': len(slides) - len(failed_pages),
                        'total': len(slides),
                        'message': (
                            f'⚠️ PPT制作部分完成：{len(slides) - len(failed_pages)}/{len(slides)} 页成功，'
                            f'第 {", ".join(str(page) for page in failed_pages)} 页生成失败，可重新生成这些页面'
                        ),
                    }
                else:
                    complete_response = {
                        'type': 'complete',
                        'partial': False,
                        'succeeded': len(slides),
                        'total': len(slides),
                        'message': f'✅ PPT制作完成！成功生成 {len(slides)} 页幻灯片',
                    }
                yield f"data: {json.dumps(complete_response)}\n\n"

            except Exception as e:
                logger.error(f"Error in streaming PPT generation: {e}")
                # Persist failure state so reconnect/follow-mode can stop promptly
                try:
                    if db_manager_status is None:
                        from ..db_project_manager import DatabaseProjectManager
                        db_manager_status = DatabaseProjectManager()
                    await db_manager_status.update_stage_status(
                        project_id,
                        "ppt_creation",
                        "failed",
                        None,
                        {"message": str(e), "failed_at": time.time()}
                    )
                except Exception:
                    pass
                error_message = f'生成过程中出现错误：{str(e)}'
                error_response = {'type': 'error', 'message': error_message}
                yield f"data: {json.dumps(error_response)}\n\n"
