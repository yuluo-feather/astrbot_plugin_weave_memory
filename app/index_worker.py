"""Async lifecycle for the VECTOR outbox worker."""

from __future__ import annotations

import asyncio
import logging
import time

from ..core.ports import Clock, IndexJobStore
from .index_job_service import IndexJobService
from .index_rebuild_service import IndexRebuildService

logger = logging.getLogger(__name__)


class IndexWorker:
    MAX_REBUILD_FAILURES = 5
    MAX_REBUILD_BACKOFF_SECONDS = 1800

    def __init__(self, service: IndexJobService, jobs: IndexJobStore,
                 rebuild: IndexRebuildService, clock: Clock, *,
                 interval_seconds: int = 15, enabled: bool = False) -> None:
        self._service = service
        self._jobs = jobs
        self._rebuild = rebuild
        self._clock = clock
        self._interval_seconds = max(1, int(interval_seconds))
        self._enabled = enabled
        self._task: asyncio.Task[None] | None = None
        self._stopped = False
        self._rebuild_failures = 0
        self._rebuild_paused = False
        self._next_rebuild_at = 0.0
        self._provider_wait_logged = False
        self._loop_failures = 0

    def reset(self) -> None:
        reset = self._jobs.reset_running_to_pending(at=self._clock.now())
        if reset:
            logger.info("index worker reset %s RUNNING job(s) to PENDING", reset)
        self._reset_rebuild_state()
        self._provider_wait_logged = False
        self._loop_failures = 0
        self._rebuild.verify_config()

    def _reset_rebuild_state(self) -> None:
        self._rebuild_failures = 0
        self._rebuild_paused = False
        self._next_rebuild_at = 0.0

    def _provider_is_available(self) -> bool:
        available = getattr(self._service, "provider_available", None)
        if isinstance(available, bool):
            return available
        return bool(getattr(self._service, "enabled", True))

    def start(self) -> None:
        self.reset()
        if not self._enabled or not self._service.enabled:
            return
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._stopped = False
        self._task = loop.create_task(self._loop())

    async def tick(self) -> None:
        if not self._provider_is_available():
            if not self._provider_wait_logged:
                logger.warning(
                    "织忆向量索引暂停：未检测到可用的嵌入模型，等待 Provider 就绪。",
                )
                self._provider_wait_logged = True
            return
        if self._provider_wait_logged:
            logger.info("织忆嵌入模型已恢复，向量索引继续运行。")
            self._provider_wait_logged = False
            self._reset_rebuild_state()
        await self._service.drain_once()
        if not self._rebuild.verify_config():
            if self._rebuild_paused:
                return
            if time.monotonic() < self._next_rebuild_at:
                return
            try:
                await self._rebuild.rebuild_all()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - provider may be unavailable
                self._record_rebuild_failure(exc)
            else:
                if self._rebuild_failures:
                    logger.info("织忆向量索引重建已恢复。")
                self._reset_rebuild_state()
        elif self._rebuild_failures or self._rebuild_paused:
            self._reset_rebuild_state()

    def _record_rebuild_failure(self, exc: Exception) -> None:
        self._rebuild_failures += 1
        reason = type(exc).__name__
        if self._rebuild_failures >= self.MAX_REBUILD_FAILURES:
            self._rebuild_paused = True
            logger.warning(
                "织忆向量索引自动重建已暂停（连续失败 %s 次，最近错误：%s）；"
                "修复嵌入模型后可在控制台执行「重建索引」或重启插件。",
                self._rebuild_failures, reason,
            )
            return
        delay = min(
            self._interval_seconds * (2 ** (self._rebuild_failures - 1)),
            self.MAX_REBUILD_BACKOFF_SECONDS,
        )
        self._next_rebuild_at = time.monotonic() + delay
        if self._rebuild_failures == 1:
            logger.warning(
                "织忆向量索引重建失败：%s；将在 %s 秒后重试（最多 %s 次）。",
                reason, delay, self.MAX_REBUILD_FAILURES,
            )
        else:
            logger.debug(
                "织忆向量索引重建再次失败（第 %s 次）：%s",
                self._rebuild_failures, reason,
            )

    async def _loop(self) -> None:
        while not self._stopped:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - worker must not die
                self._loop_failures += 1
                if self._loop_failures == 1:
                    logger.exception("index worker loop failed; will retry")
            else:
                if self._loop_failures:
                    logger.info("index worker loop recovered")
                    self._loop_failures = 0
            await asyncio.sleep(self._interval_seconds)

    async def stop(self) -> None:
        self._stopped = True
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
