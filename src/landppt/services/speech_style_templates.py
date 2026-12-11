"""Per-user speech script style templates, reusable across projects."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..database.database import AsyncSessionLocal
from ..database.models import SpeechStyleTemplate

MAX_TEMPLATES_PER_USER = 50
MAX_NAME_LENGTH = 50
MAX_SHORT_TEXT = 200
MAX_STYLE_PROMPT = 2000

_TONES = {"conversational", "formal", "casual", "persuasive", "educational", "authoritative", "storytelling", "custom"}
_AUDIENCES = {"general_public", "executives", "students", "technical_experts", "colleagues", "clients", "investors", "custom"}
_COMPLEXITY = {"simple", "moderate", "advanced"}
_PACES = {"slow", "normal", "fast"}
_LANGUAGES = {"zh", "en"}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "language": "zh",
    "tone": "conversational",
    "custom_tone": "",
    "target_audience": "general_public",
    "custom_audience": "",
    "language_complexity": "moderate",
    "speaking_pace": "normal",
    "include_transitions": True,
    "custom_style_prompt": "",
}


class SpeechStyleTemplateError(ValueError):
    """Invalid input; the message is safe to show to the user."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _choice(value: Any, allowed: set, default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def _text(value: Any, limit: int, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SpeechStyleTemplateError(f"{label}格式不正确")
    value = value.strip()
    if len(value) > limit:
        raise SpeechStyleTemplateError(f"{label}不能超过 {limit} 个字符")
    return value


def normalize_settings(raw: Any) -> Dict[str, Any]:
    """Keep only known fields with valid values; unknown values fall back to defaults."""
    if not isinstance(raw, dict):
        raise SpeechStyleTemplateError("模板设置格式不正确")
    settings = {
        "language": _choice(raw.get("language"), _LANGUAGES, DEFAULT_SETTINGS["language"]),
        "tone": _choice(raw.get("tone"), _TONES, DEFAULT_SETTINGS["tone"]),
        "custom_tone": _text(raw.get("custom_tone"), MAX_SHORT_TEXT, "自定义语调"),
        "target_audience": _choice(raw.get("target_audience"), _AUDIENCES, DEFAULT_SETTINGS["target_audience"]),
        "custom_audience": _text(raw.get("custom_audience"), MAX_SHORT_TEXT, "自定义受众"),
        "language_complexity": _choice(raw.get("language_complexity"), _COMPLEXITY, DEFAULT_SETTINGS["language_complexity"]),
        "speaking_pace": _choice(raw.get("speaking_pace"), _PACES, DEFAULT_SETTINGS["speaking_pace"]),
        "include_transitions": raw.get("include_transitions") is not False,
        "custom_style_prompt": _text(raw.get("custom_style_prompt"), MAX_STYLE_PROMPT, "自定义风格要求"),
    }
    if settings["tone"] == "custom" and not settings["custom_tone"]:
        raise SpeechStyleTemplateError("选择自定义语调时请填写语调描述")
    if settings["target_audience"] == "custom" and not settings["custom_audience"]:
        raise SpeechStyleTemplateError("选择自定义受众时请填写受众描述")
    return settings


def normalize_name(raw: Any) -> str:
    name = _text(raw, MAX_NAME_LENGTH, "模板名称")
    if not name:
        raise SpeechStyleTemplateError("请填写模板名称")
    return name


async def list_templates(user_id: int) -> List[Dict[str, Any]]:
    async with AsyncSessionLocal() as session:
        rows = await session.scalars(
            select(SpeechStyleTemplate)
            .where(SpeechStyleTemplate.user_id == user_id)
            .order_by(SpeechStyleTemplate.updated_at.desc(), SpeechStyleTemplate.id.desc())
        )
        return [row.to_dict() for row in rows]


async def create_template(user_id: int, name: Any, settings: Any) -> Dict[str, Any]:
    clean_name = normalize_name(name)
    clean_settings = normalize_settings(settings)
    async with AsyncSessionLocal() as session:
        count = await session.scalar(
            select(func.count(SpeechStyleTemplate.id)).where(SpeechStyleTemplate.user_id == user_id)
        )
        if (count or 0) >= MAX_TEMPLATES_PER_USER:
            raise SpeechStyleTemplateError(f"最多保存 {MAX_TEMPLATES_PER_USER} 个风格模板，请先删除不用的模板")
        now = time.time()
        row = SpeechStyleTemplate(
            user_id=user_id, name=clean_name, settings=clean_settings, created_at=now, updated_at=now
        )
        session.add(row)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise SpeechStyleTemplateError("已存在同名模板，请换一个名称", status_code=409)
        await session.refresh(row)
        return row.to_dict()


async def update_template(
    user_id: int, template_id: int, name: Any = None, settings: Any = None
) -> Optional[Dict[str, Any]]:
    """Returns None when the template does not exist or belongs to another user."""
    async with AsyncSessionLocal() as session:
        row = await session.scalar(
            select(SpeechStyleTemplate).where(
                SpeechStyleTemplate.id == template_id, SpeechStyleTemplate.user_id == user_id
            )
        )
        if row is None:
            return None
        if name is not None:
            row.name = normalize_name(name)
        if settings is not None:
            row.settings = normalize_settings(settings)
        row.updated_at = time.time()
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise SpeechStyleTemplateError("已存在同名模板，请换一个名称", status_code=409)
        await session.refresh(row)
        return row.to_dict()


async def delete_template(user_id: int, template_id: int) -> bool:
    async with AsyncSessionLocal() as session:
        row = await session.scalar(
            select(SpeechStyleTemplate).where(
                SpeechStyleTemplate.id == template_id, SpeechStyleTemplate.user_id == user_id
            )
        )
        if row is None:
            return False
        await session.delete(row)
        await session.commit()
        return True


async def get_template(user_id: int, template_id: int) -> Optional[Dict[str, Any]]:
    """The user's template, or None when missing or owned by someone else."""
    async with AsyncSessionLocal() as session:
        row = await session.scalar(
            select(SpeechStyleTemplate).where(
                SpeechStyleTemplate.id == template_id, SpeechStyleTemplate.user_id == user_id
            )
        )
        return row.to_dict() if row else None


def customization_fields(settings: Dict[str, Any], extra_style_prompt: Optional[str] = None) -> Dict[str, Any]:
    """Map template settings to SpeechScriptCustomization keyword arguments.

    Mirrors the editor dialog: a custom tone/audience is not an enum value, so it
    falls back to the default enum and is spelled out in the style prompt.
    `language` is left out; the caller decides it.
    """
    from .speech_script_service import LanguageComplexity, SpeechTone, TargetAudience

    try:
        settings = normalize_settings(settings or {})
    except SpeechStyleTemplateError:
        settings = dict(DEFAULT_SETTINGS)
    prompt_parts = [part for part in (settings["custom_style_prompt"], (extra_style_prompt or "").strip()) if part]
    tone = settings["tone"]
    if tone == "custom":
        prompt_parts.append(f"语调风格：{settings['custom_tone']}")
        tone = DEFAULT_SETTINGS["tone"]
    audience = settings["target_audience"]
    if audience == "custom":
        prompt_parts.append(f"目标受众：{settings['custom_audience']}")
        audience = DEFAULT_SETTINGS["target_audience"]
    return {
        "tone": SpeechTone(tone),
        "target_audience": TargetAudience(audience),
        "language_complexity": LanguageComplexity(settings["language_complexity"]),
        "speaking_pace": settings["speaking_pace"],
        "include_transitions": settings["include_transitions"],
        "custom_style_prompt": "。".join(prompt_parts) or None,
    }
