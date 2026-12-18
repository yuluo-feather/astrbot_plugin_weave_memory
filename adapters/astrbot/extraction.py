"""AstrBot adapter for extraction: provider port, capture, and response parsing."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Any

from ...app.extraction_service import CandidateNotifier, ExtractionService
from ...app.sensitive_filter import scan_sensitive
from ...core.errors import AuthorizationDenied
from ...core.model import (
    ExtractionCandidate,
    ExtractionWindow,
    MemoryEntity,
    MemoryType,
)
from .identity import AstrBotIdentityAdapter

EventNotifier = Callable[[Any, tuple[MemoryEntity, ...]], Awaitable[None]]

_SYSTEM_PROMPT = (
    "你是织忆的记忆提取器。只输出 JSON 数组，不要解释或 Markdown。"
    "每个元素格式："
    '{"type":"PREFERENCE|FACT|EVENT","content":"...","confidence":0.0,'
    '"source_message_ids":["..."]}。'
    "只提取用户明确陈述、长期有用的信息；不要提取玩笑、临时信息、凭据或敏感个人信息、"
    "助手陈述或工具输出。没有可提取内容时输出 []。"
    "类型定义：FACT=稳定的个人事实、已发生的经历或数字细节（包括生日礼物、旅行、购物金额、"
    "参加过的活动、工作、家庭等，即使带过去日期也归 FACT）；PREFERENCE=喜好、习惯或态度；"
    "EVENT=仅未来计划、临时安排或即将发生的一次性事件。"
    "content 必须与用户消息使用相同语言（中文消息用中文，英文消息用英文），"
    "不要遗漏用户明确说出的活动、经历、日期/时间、金额、数量、约定、计划、边界、称呼、"
    "梦境或故事、物品位置等信息细节。"
)
_SUMMARY_SYSTEM_PROMPT = (
    "你是织忆的会话摘要器。只输出 JSON 对象，不要解释或 Markdown。"
    '格式：{"summary":"...","confidence":0.0}。'
    "只总结用户消息中值得长期记住的话题、偏好、计划或决定；"
    "不要复述完整聊天、不要编造、不要包含凭据或敏感个人信息。没有可总结内容时输出 {}。"
)


def build_extraction_prompt(window: ExtractionWindow) -> str:
    joined = "\n".join(window.messages)
    if len(joined) > 4000:
        joined = joined[-4000:]
    return f"对话窗口（仅用户消息）：\n{joined}\n\n请输出候选记忆 JSON 数组。"


def build_summary_prompt(window: ExtractionWindow) -> str:
    joined = "\n".join(window.messages)
    if len(joined) > 4000:
        joined = joined[-4000:]
    return f"对话窗口（仅用户消息）：\n{joined}\n\n请输出会话摘要 JSON 对象。"


def parse_summary_response(
    text: str, *, sensitive_categories: tuple[str, ...], max_chars: int = 200,
) -> ExtractionCandidate | None:
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lstrip().startswith("json"):
            raw = raw.lstrip()[4:]
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(raw[start:end + 1])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    summary = str(payload.get("summary", "")).strip()
    if not summary:
        return None
    summary = summary[:max_chars]
    if scan_sensitive(summary, sensitive_categories).is_blocked:
        return None
    raw_confidence = payload.get("confidence")
    confidence: float | None = None
    if raw_confidence is not None:
        try:
            parsed = float(raw_confidence)
        except (TypeError, ValueError):
            parsed = -1.0
        if 0.0 <= parsed <= 1.0:
            confidence = parsed
    return ExtractionCandidate(
        memory_type=MemoryType.EVENT, content=summary, confidence=confidence,
    )


def parse_extraction_response(
    text: str, *, allowed_types: tuple[MemoryType, ...],
    sensitive_categories: tuple[str, ...],
) -> tuple[ExtractionCandidate, ...]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lstrip().startswith("json"):
            raw = raw.lstrip()[4:]
    start = raw.find("[")
    end = raw.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("model response does not contain a JSON array")
    try:
        payload = json.loads(raw[start:end + 1])
    except (TypeError, ValueError) as exc:
        raise ValueError("model response is not valid JSON") from exc
    if isinstance(payload, dict):
        payload = payload.get("candidates", [])
    if not isinstance(payload, list):
        raise ValueError("model response is not a JSON array")

    candidates: list[ExtractionCandidate] = []
    for item in payload[:20]:
        if not isinstance(item, dict):
            continue
        try:
            memory_type = MemoryType(str(item.get("type", "")).upper())
        except ValueError:
            continue
        if memory_type not in allowed_types:
            continue
        content = str(item.get("content", "")).strip()
        if not content:
            continue
        raw_confidence = item.get("confidence")
        confidence: float | None = None
        if raw_confidence is not None:
            try:
                parsed = float(raw_confidence)
            except (TypeError, ValueError):
                parsed = -1.0
            if 0.0 <= parsed <= 1.0:
                confidence = parsed
        raw_ids = item.get("source_message_ids")
        source_ids: tuple[str, ...] = ()
        if isinstance(raw_ids, (list, tuple)):
            source_ids = tuple(
                str(value) for value in raw_ids
                if isinstance(value, (str, int)) and str(value).strip()
            )
        if scan_sensitive(content, sensitive_categories).is_blocked:
            continue
        candidates.append(ExtractionCandidate(
            memory_type=memory_type, content=content,
            confidence=confidence, source_message_ids=source_ids,
        ))
    return tuple(candidates)


class AstrBotLlmExtractor:
    """Duck-typed provider adapter; no AstrBot imports leak into core."""

    def __init__(self, context: Any) -> None:
        self._context = context

    async def extract(
        self, window: ExtractionWindow, *,
        allowed_types: tuple[MemoryType, ...],
        sensitive_categories: tuple[str, ...],
    ) -> tuple[ExtractionCandidate, ...]:
        getter = getattr(self._context, "get_using_provider_async", None)
        if getter is None:
            raise RuntimeError("host provider API is unavailable")
        provider = await getter()
        if provider is None:
            raise RuntimeError("no LLM provider is configured")
        response = await provider.text_chat(
            prompt=build_extraction_prompt(window),
            system_prompt=_SYSTEM_PROMPT,
        )
        text = getattr(response, "completion_text", "") or ""
        return parse_extraction_response(
            text, allowed_types=allowed_types,
            sensitive_categories=sensitive_categories,
        )

    async def summarize(
        self, window: ExtractionWindow, *,
        sensitive_categories: tuple[str, ...],
    ) -> ExtractionCandidate | None:
        getter = getattr(self._context, "get_using_provider_async", None)
        if getter is None:
            raise RuntimeError("host provider API is unavailable")
        provider = await getter()
        if provider is None:
            raise RuntimeError("no LLM provider is configured")
        response = await provider.text_chat(
            prompt=build_summary_prompt(window),
            system_prompt=_SUMMARY_SYSTEM_PROMPT,
        )
        text = getattr(response, "completion_text", "") or ""
        return parse_summary_response(
            text, sensitive_categories=sensitive_categories,
        )


class AstrBotExtractionCapture:
    """Private-message capture; group events and commands are ignored."""

    def __init__(
        self, scopes: Any, extraction: ExtractionService, *,
        enabled: bool = True, min_messages: int = 1,
        max_buffer_messages: int = 50,
        summary_interval_rounds: int = 10,
        summary_idle_minutes: int = 30,
        notifier: EventNotifier | None = None,
    ) -> None:
        self._scopes = scopes
        self._extraction = extraction
        self._enabled = enabled
        self._min_messages = max(1, min_messages)
        self._max_buffer = max(self._min_messages, max_buffer_messages)
        self._summary_interval = max(1, summary_interval_rounds)
        self._summary_idle_seconds = max(0, summary_idle_minutes) * 60
        self._notifier = notifier
        self._identity = AstrBotIdentityAdapter()
        self._tasks: set[asyncio.Task[None]] = set()
        self._buffers: dict[str, list[tuple[str, str]]] = {}
        self._watermarks: dict[str, int] = {}
        self._summary_buffers: dict[str, list[str]] = {}
        self._last_activity: dict[str, float] = {}

    async def capture(self, event: Any) -> None:
        if not self._enabled:
            return
        try:
            identity = self._identity.resolve_identity(event)
        except AuthorizationDenied:
            return
        scope = self._scopes.find(identity)
        conversation_id = str(getattr(event, "unified_msg_origin", "") or "").strip()
        if scope is None:
            self._drop_buffers(conversation_id)
            return
        text = str(getattr(event, "message_str", "") or "").strip()
        if not text or text.startswith("/") or text.startswith("织忆"):
            return
        message_obj = getattr(event, "message_obj", None)
        message_id = str(getattr(message_obj, "message_id", "") or "").strip()
        key = conversation_id or scope.id
        # Never retain text captured before the layered consent is complete:
        # otherwise messages sent before opt-in could reach the model after it.
        if not self._extraction.gates(scope).can_store:
            self._drop_buffers(key)
            return
        watermark = self._watermarks.get(key, 0) + 1
        self._watermarks[key] = watermark
        self._track_summary(scope, key, text, watermark, event)
        buffer = self._buffers.setdefault(key, [])
        buffer.append((message_id, text))
        del buffer[:max(0, len(buffer) - self._max_buffer)]
        if text.startswith("记住") or len(buffer) >= self._min_messages:
            self._schedule(scope, key, watermark, event)

    async def flush(self, event: Any) -> None:
        """Submit the current buffer when the host ends the turn."""
        if not self._enabled:
            return
        try:
            identity = self._identity.resolve_identity(event)
        except AuthorizationDenied:
            return
        scope = self._scopes.find(identity)
        conversation_id = str(getattr(event, "unified_msg_origin", "") or "").strip()
        if scope is None:
            self._drop_buffers(conversation_id)
            return
        key = conversation_id or scope.id
        if not self._buffers.get(key):
            return
        if not self._extraction.gates(scope).can_store:
            self._drop_buffers(key)
            return
        self._schedule(scope, key, self._watermarks.get(key, 0), event)

    def _drop_buffers(self, key: str) -> None:
        if not key:
            return
        self._buffers.pop(key, None)
        self._watermarks.pop(key, None)
        self._summary_buffers.pop(key, None)
        self._last_activity.pop(key, None)

    def _candidate_notifier(self, event: Any) -> CandidateNotifier | None:
        notifier = self._notifier
        if notifier is None:
            return None

        async def notify(candidates: tuple[MemoryEntity, ...]) -> None:
            await notifier(event, candidates)

        return notify

    def _track_summary(self, scope: Any, key: str, text: str, watermark: int,
                       event: Any) -> None:
        now = monotonic()
        buffer = self._summary_buffers.setdefault(key, [])
        last = self._last_activity.get(key)
        idle_due = (
            self._summary_idle_seconds > 0
            and last is not None
            and now - last >= self._summary_idle_seconds
            and bool(buffer)
        )
        buffer.append(text)
        del buffer[:max(0, len(buffer) - 200)]
        self._last_activity[key] = now
        if idle_due or len(buffer) >= self._summary_interval:
            self._schedule_summary(scope, key, watermark, event)

    def _schedule_summary(self, scope: Any, key: str, watermark: int,
                          event: Any) -> None:
        messages = tuple(self._summary_buffers.pop(key, ()))
        if not messages:
            return
        task = asyncio.create_task(self._extraction.submit_summary(
            scope, conversation_id=key, messages=messages, watermark=watermark,
            on_candidates=self._candidate_notifier(event),
        ))
        self._tasks.add(task)
        task.add_done_callback(self._reap)

    def _schedule(self, scope: Any, key: str, watermark: int, event: Any) -> None:
        messages = tuple(self._buffers.pop(key, ()))
        if not messages:
            return
        task = asyncio.create_task(self._extraction.submit_messages(
            scope, conversation_id=key, messages=messages, watermark=watermark,
            on_candidates=self._candidate_notifier(event),
        ))
        self._tasks.add(task)
        task.add_done_callback(self._reap)

    def _reap(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        try:
            task.exception()
        except (asyncio.CancelledError, Exception):
            pass

    async def close(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._buffers.clear()
        self._watermarks.clear()
        self._summary_buffers.clear()
        self._last_activity.clear()
