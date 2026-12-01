"""Task handler registry for worker processes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

TaskHandler = Callable[[Any], Awaitable[dict]]

_HANDLERS: dict[str, TaskHandler] = {}


def task_handler(task_type: str):
    def decorator(func: TaskHandler) -> TaskHandler:
        _HANDLERS[task_type] = func
        return func

    return decorator


def get_handler(task_type: str) -> TaskHandler:
    if task_type not in _HANDLERS:
        import landppt.tasks.handlers.export_tasks  # noqa: F401
        import landppt.tasks.handlers.unattended_tasks  # noqa: F401
        import landppt.tasks.handlers.project_agent_tasks  # noqa: F401
    try:
        return _HANDLERS[task_type]
    except KeyError as exc:
        raise KeyError(f"No worker handler registered for task type: {task_type}") from exc



RenderJobHandler = Callable[[dict], Awaitable[None]]

_RENDER_JOB_HANDLERS: dict[str, RenderJobHandler] = {}


def render_job_handler(job_type: str):
    def decorator(func: RenderJobHandler) -> RenderJobHandler:
        _RENDER_JOB_HANDLERS[job_type] = func
        return func

    return decorator


def get_render_job_handler(job_type: str) -> RenderJobHandler:
    if job_type not in _RENDER_JOB_HANDLERS:
        import landppt.tasks.handlers.render_jobs  # noqa: F401
    try:
        return _RENDER_JOB_HANDLERS[job_type]
    except KeyError as exc:
        raise KeyError(f"No worker handler registered for render job type: {job_type}") from exc
