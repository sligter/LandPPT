"""Worker handlers for short render-lane jobs."""

from __future__ import annotations

import logging

from ...database.database import AsyncSessionLocal
from ...services.project_cover_service import project_cover_service
from ...services.project_cover_source import load_cover_source
from ..registry import render_job_handler

logger = logging.getLogger(__name__)


@render_job_handler("project_cover_render")
async def render_project_cover(payload: dict) -> None:
    project_id = str(payload.get("project_id") or "")
    try:
        user_id = int(payload.get("user_id"))
    except (TypeError, ValueError):
        return
    if not project_id:
        return

    # Re-check ownership and content from the database; the message is only a hint.
    async with AsyncSessionLocal() as session:
        source = await load_cover_source(session, project_id, user_id)
    if source is None or not source.html:
        return
    if source.version != payload.get("version"):
        logger.debug("Skipping outdated cover render for project %s", project_id)
        return

    await project_cover_service.render_for_worker(source, str(payload.get("base_url") or ""))
