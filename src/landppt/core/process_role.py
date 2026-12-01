"""Which kind of process is running: the web app or a queue worker.

In queue mode the web process must not run heavy rendering (Chromium, ffmpeg) itself;
it hands that work to workers. Code that can run in either place asks
``offload_heavy_work()`` to decide.
"""

from __future__ import annotations

_is_worker = False


def mark_worker_process() -> None:
    global _is_worker
    _is_worker = True


def is_worker_process() -> bool:
    return _is_worker


def queue_mode_enabled() -> bool:
    from .config import app_config

    return str(app_config.task_execution_mode or "inline").lower() == "queue"


def offload_heavy_work() -> bool:
    """True in a queue-mode web process: heavy work must go to a worker."""
    return queue_mode_enabled() and not _is_worker
