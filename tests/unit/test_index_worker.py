import asyncio
import logging
from datetime import UTC, datetime

from data.plugins.astrbot_plugin_weave_memory.app import index_worker as worker_module
from data.plugins.astrbot_plugin_weave_memory.app.index_worker import IndexWorker
from data.plugins.astrbot_plugin_weave_memory.core.errors import IndexNotConfigured


class FixedClock:
    def now(self):
        return datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


class FakeJobs:
    def reset_running_to_pending(self, *, at):
        return 0


class FakeService:
    def __init__(self, *, available=True):
        self.provider_available = available
        self.enabled = available
        self.drain_calls = 0

    async def drain_once(self):
        self.drain_calls += 1
        return 0


class FakeRebuild:
    def __init__(self, *, healthy=False, error=None):
        self.healthy = healthy
        self.error = error
        self.verify_calls = 0
        self.rebuild_calls = 0

    def verify_config(self):
        self.verify_calls += 1
        return self.healthy

    async def rebuild_all(self):
        self.rebuild_calls += 1
        if self.error is not None:
            raise self.error
        self.healthy = True
        return 0


def _worker(service, rebuild):
    return IndexWorker(
        service, FakeJobs(), rebuild, FixedClock(),
        interval_seconds=15, enabled=True,
    )


def test_worker_waits_silently_when_provider_unavailable(caplog):
    service = FakeService(available=False)
    rebuild = FakeRebuild()
    worker = _worker(service, rebuild)
    with caplog.at_level(logging.INFO):
        asyncio.run(worker.tick())
        asyncio.run(worker.tick())
    assert service.drain_calls == 0
    assert rebuild.rebuild_calls == 0
    waits = [
        record for record in caplog.records
        if "未检测到可用的嵌入模型" in record.getMessage()
    ]
    assert len(waits) == 1


def test_worker_backs_off_and_pauses_after_repeated_rebuild_failures(
    monkeypatch, caplog,
):
    now = [1000.0]
    monkeypatch.setattr(worker_module.time, "monotonic", lambda: now[0])
    service = FakeService()
    rebuild = FakeRebuild(
        healthy=False, error=IndexNotConfigured("embedding provider is not configured"),
    )
    worker = _worker(service, rebuild)
    with caplog.at_level(logging.INFO):
        asyncio.run(worker.tick())
        assert rebuild.rebuild_calls == 1
        now[0] += 1
        asyncio.run(worker.tick())
        assert rebuild.rebuild_calls == 1  # inside backoff window
        for _ in range(4):
            now[0] += 10000
            asyncio.run(worker.tick())
        now[0] += 10000
        asyncio.run(worker.tick())
    assert rebuild.rebuild_calls == IndexWorker.MAX_REBUILD_FAILURES
    messages = [record.getMessage() for record in caplog.records]
    assert sum("重建失败" in message for message in messages) == 1
    assert sum("自动重建已暂停" in message for message in messages) == 1
    assert all(record.exc_info is None for record in caplog.records)


def test_worker_logs_recovery_once_after_successful_rebuild(monkeypatch, caplog):
    now = [1000.0]
    monkeypatch.setattr(worker_module.time, "monotonic", lambda: now[0])
    service = FakeService()
    rebuild = FakeRebuild(
        healthy=False, error=IndexNotConfigured("temporary provider failure"),
    )
    worker = _worker(service, rebuild)
    with caplog.at_level(logging.INFO):
        asyncio.run(worker.tick())
        rebuild.error = None
        now[0] += 10000
        asyncio.run(worker.tick())
        asyncio.run(worker.tick())
    assert rebuild.rebuild_calls == 2
    recovered = [
        record for record in caplog.records
        if "向量索引重建已恢复" in record.getMessage()
    ]
    assert len(recovered) == 1


def test_worker_resumes_after_provider_becomes_available(caplog):
    service = FakeService(available=False)
    rebuild = FakeRebuild()
    worker = _worker(service, rebuild)
    with caplog.at_level(logging.INFO):
        asyncio.run(worker.tick())
        service.provider_available = True
        service.enabled = True
        asyncio.run(worker.tick())
    assert service.drain_calls == 1
    messages = [record.getMessage() for record in caplog.records]
    assert sum("未检测到可用的嵌入模型" in message for message in messages) == 1
    assert sum("嵌入模型已恢复" in message for message in messages) == 1
