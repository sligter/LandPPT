"""Worker process for queued LandPPT tasks.

Each worker runs ``TASK_WORKER_CONCURRENCY`` task slots (heavy exports, video,
agents) plus ``TASK_WORKER_RENDER_CONCURRENCY`` render slots (short jobs such as
project covers). Total cluster capacity = worker replicas x slots.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import time

from ..core.config import app_config
from ..core.process_role import mark_worker_process
from ..database.database import close_db, init_db
from ..services.background_tasks import TaskStatus, get_task_manager
from ..services.cache_service import close_cache_service
from .queue import TaskQueueUnavailable, dequeue_render_job, dequeue_task
from .registry import get_handler, get_render_job_handler

logger = logging.getLogger(__name__)

# A render job nobody is waiting for any more is still worth doing (it fills the
# cache), but a deep backlog of old jobs is not: drop anything older than this.
RENDER_JOB_MAX_AGE_SECONDS = 120


def _slot_count(value, default: int) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


class Worker:
    def __init__(
        self,
        queue_name: str | None = None,
        *,
        concurrency: int | None = None,
        render_concurrency: int | None = None,
    ):
        self.queue_name = queue_name
        self._stopping = asyncio.Event()
        self.task_manager = get_task_manager()
        self.concurrency = max(
            1,
            _slot_count(
                concurrency if concurrency is not None else app_config.task_worker_concurrency, 1
            ),
        )
        self.render_concurrency = _slot_count(
            render_concurrency
            if render_concurrency is not None
            else app_config.task_worker_render_concurrency,
            2,
        )

    def request_stop(self) -> None:
        self._stopping.set()

    async def run_forever(self) -> None:
        mark_worker_process()
        await init_db(bootstrap_admin=False)
        logger.info(
            "LandPPT worker started queue=%s task_slots=%s render_slots=%s",
            self.queue_name or "default",
            self.concurrency,
            self.render_concurrency,
        )
        loops = [self._task_loop(slot) for slot in range(self.concurrency)]
        loops += [self._render_loop(slot) for slot in range(self.render_concurrency)]
        try:
            # Each loop finishes its current item, then exits once stop is requested.
            await asyncio.gather(*loops)
        finally:
            await close_cache_service()
            await close_db()

    async def _task_loop(self, slot: int) -> None:
        while not self._stopping.is_set():
            try:
                await self._run_next_task()
            except Exception:  # noqa: BLE001 - one bad message must not stop the slot
                logger.exception("Task slot %s failed while handling a message", slot)
                await asyncio.sleep(1)

    async def _run_next_task(self) -> None:
        try:
            message = await dequeue_task(self.queue_name)
        except TaskQueueUnavailable as exc:
            logger.error("Task queue unavailable: %s", exc)
            await asyncio.sleep(5)
            return
        if message is None:
            return

        task = await self.task_manager.get_task_async(message.task_id)
        if not task:
            logger.warning("Queued task metadata not found: %s", message.task_id)
            return
        if task.status not in {TaskStatus.PENDING, TaskStatus.RUNNING}:
            logger.info("Skipping task %s with status %s", task.task_id, task.status)
            return

        try:
            handler = get_handler(message.task_type)
        except KeyError as exc:
            await self.task_manager.update_task_status_async(message.task_id, TaskStatus.FAILED, error=str(exc))
            return
        await self.task_manager.execute_task(message.task_id, handler, task)

    async def _render_loop(self, slot: int) -> None:
        while not self._stopping.is_set():
            try:
                await self._run_next_render_job()
            except Exception:  # noqa: BLE001
                logger.exception("Render slot %s failed while handling a job", slot)
                await asyncio.sleep(1)

    async def _run_next_render_job(self) -> None:
        try:
            job = await dequeue_render_job(self.queue_name)
        except TaskQueueUnavailable as exc:
            logger.error("Task queue unavailable: %s", exc)
            await asyncio.sleep(5)
            return
        if job is None:
            return
        if time.time() - job.enqueued_at > RENDER_JOB_MAX_AGE_SECONDS:
            logger.info("Dropping stale render job %s", job.job_type)
            return
        try:
            handler = get_render_job_handler(job.job_type)
        except KeyError as exc:
            logger.warning("%s", exc)
            return
        await handler(job.payload)


async def run_worker(queue_name: str | None = None) -> None:
    worker = Worker(queue_name=queue_name)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.request_stop)
        except NotImplementedError:
            pass
    await worker.run_forever()
