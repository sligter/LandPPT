"""Slide edit agent 的配图能力：调用系统配置的 AI 图片生成服务。

只有用户启用了图片服务且打开了 AI 生成来源时才会创建生成器；
否则 agent 根本看不到 generate_image 工具，避免模型反复尝试必然失败的调用。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

#: 单次 run 最多生成的图片数，防止模型在循环里无节制地出图。
MAX_IMAGES_PER_RUN = 4

#: 图片提示词上限（字符）。
MAX_PROMPT_CHARS = 900


@dataclass
class GeneratedImage:
    url: str
    image_id: str
    width: int
    height: int
    prompt: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "image_id": self.image_id,
            "width": self.width,
            "height": self.height,
            "prompt": self.prompt,
        }


@dataclass
class AgentImageGenerator:
    """绑定到某个用户配置的图片生成器。"""

    user_id: Optional[int]
    image_config: Dict[str, Any]
    processor: Any
    provider_key: str
    sizes: List[Tuple[int, int]] = field(default_factory=list)
    max_images: int = MAX_IMAGES_PER_RUN
    generated: List[GeneratedImage] = field(default_factory=list)

    @classmethod
    async def for_user(cls, user_id: Optional[int]) -> Optional["AgentImageGenerator"]:
        """按用户配置创建生成器；未启用 AI 生图时返回 None。"""
        # 只接受真实的用户 id；测试替身上的 Mock 属性不应触发数据库读取。
        if isinstance(user_id, bool) or not isinstance(user_id, int):
            return None
        try:
            from ...db_config_service import get_db_config_service

            image_config = await get_db_config_service().get_config_by_category(
                "image_service", user_id=user_id
            )
        except Exception:  # noqa: BLE001
            logger.warning("Slide edit agent could not load image config", exc_info=True)
            return None

        if not image_config.get("enable_image_service"):
            return None
        if not image_config.get("enable_ai_generation"):
            return None

        try:
            from ...image.image_service import get_image_service
            from ...ppt_image_processor import PPTImageProcessor

            image_service = get_image_service()
        except Exception:  # noqa: BLE001
            logger.warning("Slide edit agent could not init image service", exc_info=True)
            return None
        if not image_service:
            return None

        processor = PPTImageProcessor(image_service, None, user_id)
        provider_key = (image_config.get("default_ai_image_provider") or "dalle").lower()
        sizes = processor._get_resolution_options(provider_key, image_config) or [
            (1792, 1024),
            (1024, 1792),
            (1024, 1024),
        ]
        return cls(
            user_id=user_id,
            image_config=image_config,
            processor=processor,
            provider_key=provider_key,
            sizes=[(int(w), int(h)) for w, h in sizes[:6]],
        )

    @property
    def remaining(self) -> int:
        return max(0, self.max_images - len(self.generated))

    def describe(self) -> Dict[str, Any]:
        """给模型看的能力说明，放进首轮上下文。"""
        return {
            "enabled": True,
            "provider": self.provider_key,
            "sizes": [f"{w}x{h}" for w, h in self.sizes],
            "max_images_per_run": self.max_images,
        }

    def pick_size(self, width: Any, height: Any) -> Tuple[int, int]:
        """取 provider 支持的尺寸：精确命中优先，否则选宽高比最接近的一档。"""
        options = self.sizes or [(1792, 1024)]
        try:
            w, h = int(width), int(height)
        except (TypeError, ValueError):
            return options[0]
        if w <= 0 or h <= 0:
            return options[0]
        if (w, h) in options:
            return (w, h)
        ratio = w / h
        return min(options, key=lambda size: abs(size[0] / size[1] - ratio))

    async def generate(
        self,
        prompt: str,
        *,
        width: Any = None,
        height: Any = None,
        description: str = "",
        slide_title: str = "",
        project_topic: str = "",
        project_scenario: str = "",
        context_html: str = "",
    ) -> GeneratedImage:
        """生成一张图片并返回可直接写进 HTML 的 URL。失败时抛 ValueError。"""
        clean_prompt = " ".join(str(prompt or "").split())[:MAX_PROMPT_CHARS]
        if not clean_prompt:
            raise ValueError("prompt is required")
        if self.remaining <= 0:
            raise ValueError(
                f"image limit reached: at most {self.max_images} images per run"
            )

        from ...models.slide_image_info import ImagePurpose, ImageRequirement, ImageSource

        size_w, size_h = self.pick_size(width, height)
        requirement = ImageRequirement(
            purpose=ImagePurpose.ILLUSTRATION,
            description=(description or clean_prompt)[:200],
            priority=1,
            source=ImageSource.AI_GENERATED,
            count=1,
            width=size_w,
            height=size_h,
            generation_prompts=[clean_prompt],
        )
        images = await self.processor._process_ai_generated_images(
            requirement=requirement,
            project_topic=project_topic,
            project_scenario=project_scenario,
            slide_title=slide_title,
            slide_content=slide_title,
            image_config=self.image_config,
            page_number=1,
            total_pages=1,
            template_html=context_html or "",
        )
        if not images:
            raise ValueError("image generation failed; check the image provider configuration")

        image = images[0]
        generated = GeneratedImage(
            url=image.absolute_url,
            image_id=image.image_id,
            width=int(image.width or size_w),
            height=int(image.height or size_h),
            prompt=clean_prompt,
        )
        self.generated.append(generated)
        return generated
