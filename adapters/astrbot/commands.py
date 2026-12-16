"""AstrBot command translation; no AstrBot SDK imports or domain rules."""

import json
from hashlib import sha256
from typing import Any, Callable

from ...app.consent_service import ConsentService, PersonalConsentType
from ...app.export import to_json, to_markdown
from ...app.import_service import (
    IMPORT_MAX_FILE_BYTES,
    ImportService,
    payload_sha256,
)
from ...app.lifecycle_service import LifecycleService
from ...app.memory_service import MemoryApplicationService
from ...app.recall_service import RecallService, estimate_tokens
from ...app.scope_service import PersonalScopeService
from ...core.errors import (
    AuthorizationDenied,
    InvalidTransition,
    NotFound,
    ValidationError,
)
from ...core.model import MemoryType, OperatorType
from ...core.normalization import normalize_content
from ...core.ports import Clock, IdGenerator
from .attachments import read_json_attachment
from .command_text import tail_after_command
from .identity import AstrBotIdentityAdapter
from .import_result import format_import_result, format_rollback_result
from .notices import AUTO_ENROLL_NOTICE

_AUTO_ENROLL_FLAG = "_weave_auto_enroll_notice"


class AstrBotMemoryCommands:
    def __init__(self, scopes: PersonalScopeService, consent: ConsentService,
                 memories: MemoryApplicationService, recall: RecallService,
                 lifecycle: LifecycleService, clock: Clock,
                 ids: IdGenerator, import_service: ImportService, *,
                 auto_enroll: bool = True,
                 maintenance: Callable[[], bool] | None = None) -> None:
        self._scopes = scopes
        self._consent = consent
        self._memories = memories
        self._recall = recall
        self._lifecycle = lifecycle
        self._clock = clock
        self._ids = ids
        self._imports = import_service
        self._auto_enroll = auto_enroll
        self._maintenance = maintenance
        self._identity = AstrBotIdentityAdapter()

    def _maintenance_notice(self) -> str:
        if self._maintenance is not None and self._maintenance():
            return "数据库维护中（备份/恢复/回滚），请稍后重试。"
        return ""

    def _scope(self, event: Any, *, create: bool = False, enroll: bool = True):
        identity = self._identity.resolve_identity(event)
        scope = self._scopes.resolve(identity) if create else self._scopes.find(identity)
        if scope is None:
            if not (create or (enroll and self._auto_enroll)):
                raise NotFound("尚未建立个人记忆空间，请先使用 /织忆 授权")
            scope = self._scopes.resolve(identity)
        if enroll and self._auto_enroll and not self._consent.is_granted(
            scope, PersonalConsentType.PERSONAL_MEMORY,
        ):
            if not self._scopes.is_enabled(scope):
                raise AuthorizationDenied("personal memory scope is disabled")
            if not self._consent.ensure_auto_enrolled(
                scope, PersonalConsentType.PERSONAL_MEMORY,
                operator_id=identity.subject_id,
            ):
                raise AuthorizationDenied("personal memory consent is revoked")
            set_extra = getattr(event, "set_extra", None)
            if callable(set_extra):
                set_extra(_AUTO_ENROLL_FLAG, True)
        return scope

    @staticmethod
    def _notice_pending(event: Any) -> bool:
        get_extra = getattr(event, "get_extra", None)
        return bool(callable(get_extra) and get_extra(_AUTO_ENROLL_FLAG, False))

    @staticmethod
    def _clear_notice(event: Any) -> None:
        set_extra = getattr(event, "set_extra", None)
        if callable(set_extra):
            set_extra(_AUTO_ENROLL_FLAG, False)

    def _take_notice(self, event: Any) -> str:
        if not self._notice_pending(event):
            return ""
        self._clear_notice(event)
        return "\n\n" + AUTO_ENROLL_NOTICE

    async def _send_pending_notice(self, event: Any) -> None:
        if not self._notice_pending(event):
            return
        self._clear_notice(event)
        try:
            await event.send(event.plain_result(AUTO_ENROLL_NOTICE))
        except Exception:
            # A notice failure must not break the tool call.
            pass

    @staticmethod
    def _agent_evidence(
        event: Any, tool_name: str, content: str,
    ) -> tuple[str, dict[str, object]]:
        message_obj = getattr(event, "message_obj", None)
        message_id = str(getattr(message_obj, "message_id", "") or "").strip()
        session_id = str(getattr(event, "unified_msg_origin", "") or "").strip()
        if not message_id and not session_id:
            raise ValidationError("agent tool event has no message_id or session id")
        anchor = f"message:{message_id}" if message_id else f"session:{session_id}"
        content_hash = sha256(normalize_content(content).encode("utf-8")).hexdigest()
        evidence_ref = f"tool:{tool_name}#{anchor}#sha256:{content_hash[:16]}"
        metadata: dict[str, object] = {
            "origin": "agent_tool",
            "tool_name": tool_name,
            "session_id": session_id,
            "message_id": message_id,
            "content_sha256": content_hash,
        }
        return evidence_ref, metadata

    def help(self) -> str:
        return (
            "织忆命令：\n"
            "默认已开启；首次私聊会自动登记并发送一次告知（auto_enroll=false 时需 /织忆 授权）。\n"
            "/织忆 授权 —— 显式开启或恢复个人记忆\n"
            "/织忆 撤销授权 —— 可逆地停止保存、检索和注入（不删除已有数据，不会被自动登记复活）\n"
            "/织忆 保存 <内容> —— 显式保存一条事实\n"
            "/织忆 更新 <记忆ID> <当前revision> <新内容> —— 显式修订指定记忆\n"
            "/织忆 列表 —— 查看已保存记忆\n"
            "/织忆 查询 <问题> —— 主动检索记忆\n"
            "/织忆 检索调试 <问题> —— 查看通道/重排/预算明细\n"
            "/织忆 状态 —— 查看个人空间、授权和索引状态\n"
            "/织忆 统计 —— 查看记忆数量分布\n"
            "/织忆 操作记录 —— 查看不含正文的操作审计\n"
            "/织忆 导出 [json|md] [all] —— 导出当前个人空间的 ACTIVE 记忆（all 含其他状态元数据；导出不是备份）\n"
            "/织忆 导入 [dry-run] —— 附上 JSON 导出文件导入；dry-run 只预演\n"
            "/织忆 导入 回滚 <任务ID> —— 删除该任务本次新建的记忆（不走完整备份）\n"
            "/织忆 删除 <记忆ID> 确认 —— 二次确认后不可恢复地删除一条记忆\n"
            "/织忆 归档 <记忆ID> 确认 —— 软删除：从检索/注入隐藏，保留期内可恢复\n"
            "/织忆 恢复 <记忆ID> —— 恢复你主动归档的记忆（候选过期/生命周期归档不可恢复）\n"
            "/织忆 彻底删除 <记忆ID> 确认 —— 二次确认后物理清除正文、索引与关联数据\n"
            "/织忆 清空 确认 —— 不可恢复地清空个人记忆\n"
            "/织忆 关闭 确认 —— 永久关闭个人记忆空间（不提供重新开启；只想停止功能请用 /织忆 撤销授权，可逆）\n"
            "/织忆 提取 开启 <capture|auto_extract|external_model|store_candidate|全部> —— 分层授权私聊自动提取（V1.9 起未记录时默认开启，可按项关闭）\n"
            "/织忆 提取 关闭 <能力> / 提取 状态 —— 关闭单项能力；查看有效授权、缺失条件与任务\n"
            "/织忆 候选 列表 / 确认 <ID> / 拒绝 <ID> [原因] —— 管理提取候选\n"
            "/织忆 备份 [列表] —— 创建/查看实例级主库快照（不含账本）\n"
            "/织忆 备份恢复 <备份ID> [merge|revert|disaster-rebuild] 确认 —— 按账本重放恢复\n"
            "模型工具写入仅应在用户明确要求时发生；写入来源记录插件侧 evidence_ref（message/session + 内容哈希），不冒充宿主 tool_call_id。"
        )

    def grant(self, event: Any) -> str:
        scope = self._scope(event, create=True, enroll=False)
        operator_id = self._identity.resolve_operator_id(event)
        self._consent.grant(scope, PersonalConsentType.PERSONAL_MEMORY,
                            operator_id=operator_id)
        return "已授权个人记忆。你可以使用 /织忆 保存 <内容> 保存记忆；自动注入也已开启。"

    def revoke(self, event: Any) -> str:
        scope = self._scope(event, create=True, enroll=False)
        operator_id = self._identity.resolve_operator_id(event)
        self._consent.revoke(scope, PersonalConsentType.PERSONAL_MEMORY,
                             operator_id=operator_id)
        return "已撤销个人记忆授权。后续保存、检索和自动注入均停止；已有数据不会自动删除。"

    async def save(self, event: Any) -> str:
        content = tail_after_command(event, "保存")
        if not content:
            return "用法：/织忆 保存 <你希望记住的内容>"
        scope = self._scope(event)
        operator_id = self._identity.resolve_operator_id(event)
        memory, receipt = await self._memories.save_explicit(
            scope, content, operator_id=operator_id,
            memory_type=MemoryType.FACT,
        )
        state = "索引已同步" if receipt.index_state.value == "HEALTHY" else "正文已保存，索引待恢复"
        return f"已保存记忆：{memory.id}\n{state}" + self._take_notice(event)

    async def remember(self, event: Any, content: str,
                       memory_type: str = "FACT", *,
                       requested_persistence: bool = True,
                       reason: str = "") -> str:
        """Agent tool entry: save only after an explicit user request."""
        content = (content or "").strip()
        if not content:
            return "未保存：内容为空。"
        if isinstance(requested_persistence, str):
            requested_persistence = requested_persistence.strip().lower() in {
                "1", "true", "yes", "on",
            }
        if not requested_persistence:
            return "未保存：本次未请求持久化。"
        try:
            parsed_type = MemoryType((memory_type or "FACT").upper())
        except ValueError:
            return "未保存：memory_type 只能是 PREFERENCE、FACT 或 EVENT。"
        scope = self._scope(event, create=True, enroll=False)
        if not self._scopes.is_enabled(scope):
            return "未保存：个人记忆空间已关闭。"
        operator_id = self._identity.resolve_operator_id(event)
        if not self._consent.is_granted(scope, PersonalConsentType.PERSONAL_MEMORY):
            if not self._auto_enroll:
                return "未保存：尚未授权，请先发送 /织忆 授权。"
            if not self._consent.ensure_auto_enrolled(
                scope, PersonalConsentType.PERSONAL_MEMORY,
                operator_id=operator_id,
            ):
                return "未保存：个人记忆已撤销，发送 /织忆 授权 可重新开启。"
            set_extra = getattr(event, "set_extra", None)
            if callable(set_extra):
                set_extra(_AUTO_ENROLL_FLAG, True)
        evidence_ref, source_metadata = self._agent_evidence(
            event, "weave_memory_remember", content,
        )
        source_metadata["requested_persistence"] = True
        cleaned_reason = str(reason or "").strip()
        if cleaned_reason:
            source_metadata["reason"] = cleaned_reason[:300]
        memory, receipt = await self._memories.save_agent(
            scope, content, operator_id=operator_id,
            evidence_ref=evidence_ref, memory_type=parsed_type,
            source_metadata=source_metadata,
        )
        state = "索引已同步" if receipt.index_state.value == "HEALTHY" else "正文已保存，索引待恢复"
        notice = ""
        if self._notice_pending(event):
            self._clear_notice(event)
            try:
                await event.send(event.plain_result(AUTO_ENROLL_NOTICE))
            except Exception:
                notice = "\n\n" + AUTO_ENROLL_NOTICE
        return f"已保存记忆：{memory.id}\n{state}" + notice

    async def agent_search(self, event: Any, query: str, *, limit: int = 8) -> str:
        query = query.strip()
        if not query:
            return "检索失败：query 不能为空。"
        if type(limit) is not int or limit < 1 or limit > 20:
            return "检索失败：limit 必须在 1～20 之间。"
        scope = self._scope(event)
        await self._send_pending_notice(event)
        memories, trace = self._recall.recall_with_trace(query, scope, limit=limit)
        if not memories:
            self._recall.record_diagnostics(trace)
            return "没有找到相关记忆。"
        # Tool results are returned to the Agent, so record the IDs actually
        # exposed after the scoped access check rather than logging an empty
        # final-result set before the read is committed.
        await self._recall.record_access(tuple(item.id for item in memories), scope)
        result = json.dumps(
            [
                {
                    "id": item.id,
                    "memory_type": item.memory_type.value,
                    "content": item.content,
                    "revision": item.current_revision,
                }
                for item in memories
            ],
            ensure_ascii=False,
        )
        self._recall.record_diagnostics(
            trace, injected_ids=tuple(item.id for item in memories),
            estimated_tokens=estimate_tokens(result),
        )
        return result

    async def agent_get(self, event: Any, memory_id: str) -> str:
        scope = self._scope(event)
        await self._send_pending_notice(event)
        memory = self._memories.get_memory(scope, memory_id)
        await self._recall.record_access((memory.id,), scope)
        return json.dumps(
            {
                "id": memory.id,
                "memory_type": memory.memory_type.value,
                "content": memory.content,
                "status": memory.status.value,
                "source_type": memory.source_type.value,
                "revision": memory.current_revision,
                "created_at": memory.created_at.isoformat(),
                "updated_at": memory.updated_at.isoformat(),
            },
            ensure_ascii=False,
        )

    async def agent_save(
        self, event: Any, content: str, memory_type: str, *,
        requested_persistence: bool = True, reason: str = "",
    ) -> str:
        """Compatibility alias for the Agent write entry."""
        return await self.remember(
            event, content, memory_type,
            requested_persistence=requested_persistence, reason=reason,
        )

    async def agent_update(
        self, event: Any, memory_id: str, expected_revision: int, content: str,
        *, reason: str = "",
    ) -> str:
        if type(expected_revision) is not int or expected_revision < 1:
            return "未更新：expected_revision 必须是正整数。"
        if not content.strip():
            return "未更新：content 不能为空。"
        scope = self._scope(event)
        operator_id = self._identity.resolve_operator_id(event)
        evidence_ref, source_metadata = self._agent_evidence(
            event, "weave_memory_update", content,
        )
        cleaned_reason = str(reason or "").strip()
        if cleaned_reason:
            source_metadata["reason"] = cleaned_reason[:300]
        memory, receipt = await self._memories.update_agent(
            scope, memory_id, content, expected_revision=expected_revision,
            operator_id=operator_id, evidence_ref=evidence_ref,
            source_metadata=source_metadata,
        )
        state = "索引已同步" if receipt.index_state.value == "HEALTHY" else "正文已更新，索引待恢复"
        return f"已更新记忆：{memory.id}（revision {memory.current_revision}）\n{state}"

    async def agent_list(
        self, event: Any, *, offset: int = 0, limit: int = 20,
        memory_type: str = "",
    ) -> str:
        parsed_type = None
        if memory_type:
            try:
                parsed_type = MemoryType(memory_type.upper())
            except ValueError:
                return "读取失败：memory_type 只能是 PREFERENCE、FACT 或 EVENT。"
        scope = self._scope(event)
        await self._send_pending_notice(event)
        memories, total = self._memories.list_active_page(
            scope, limit=limit, offset=offset, memory_type=parsed_type,
        )
        return json.dumps(
            {
                "total": total,
                "offset": offset,
                "limit": limit,
                "items": [
                    {
                        "id": item.id,
                        "memory_type": item.memory_type.value,
                        "content": item.content,
                        "revision": item.current_revision,
                        "source_type": item.source_type.value,
                    }
                    for item in memories
                ],
            },
            ensure_ascii=False,
        )

    async def agent_history(self, event: Any, memory_id: str) -> str:
        scope = self._scope(event)
        await self._send_pending_notice(event)
        revisions, sources = self._memories.history(scope, memory_id)
        return json.dumps(
            {
                "memory_id": memory_id,
                "revisions": [
                    {
                        "revision": item.revision,
                        "content": item.content,
                        "status": item.status.value,
                        "changed_at": item.changed_at.isoformat(),
                        "change_reason": item.change_reason,
                    }
                    for item in revisions
                ],
                "sources": [
                    {
                        "source_type": item.source_type.value,
                        "operator_type": item.operator_type.value,
                        "operator_id": item.operator_id,
                        "captured_at": item.captured_at.isoformat(),
                        "evidence_ref": item.evidence_ref,
                    }
                    for item in sources
                ],
            },
            ensure_ascii=False,
        )

    def status(self, event: Any) -> str:
        notice = self._maintenance_notice()
        if notice:
            return notice
        scope = self._scope(event, enroll=False)
        stats = self._memories.statistics(scope, require_consent=False)
        index = self._recall.index_status(scope)
        consent_event = self._consent.current(scope, PersonalConsentType.PERSONAL_MEMORY)
        result = {
            "scope": "PERSONAL",
            "enabled": self._scopes.is_enabled(scope),
            "consent": "GRANTED" if self._consent.is_granted(
                scope, PersonalConsentType.PERSONAL_MEMORY,
            ) else "NOT_GRANTED",
            "consent_source": consent_event.source if consent_event is not None else "none",
            "memory": stats,
            "index": index,
        }
        return json.dumps(result, ensure_ascii=False) + self._take_notice(event)

    def stats(self, event: Any) -> str:
        notice = self._maintenance_notice()
        if notice:
            return notice
        scope = self._scope(event, enroll=False)
        stats = dict(self._memories.statistics(scope, require_consent=False))
        recent, _ = self._memories.operations(
            scope, limit=5, offset=0, require_consent=False,
        )
        stats["scope_type"] = "PERSONAL"
        stats["recent_operations"] = list(recent)
        return json.dumps(stats, ensure_ascii=False) + self._take_notice(event)

    def operations(self, event: Any, *, limit: int = 20, offset: int = 0) -> str:
        notice = self._maintenance_notice()
        if notice:
            return notice
        scope = self._scope(event, enroll=False)
        operations, total = self._memories.operations(
            scope, limit=limit, offset=offset, require_consent=False,
        )
        return json.dumps(
            {"total": total, "offset": offset, "limit": limit, "items": operations},
            ensure_ascii=False,
        ) + self._take_notice(event)

    def export(self, event: Any, format_name: str = "json") -> str:
        notice = self._maintenance_notice()
        if notice:
            return notice
        tokens = format_name.split()
        include_all = any(token.lower() == "all" for token in tokens)
        normalized_format = next(
            (token.lower() for token in tokens if token.lower() != "all"), "json",
        )
        scope = self._scope(event)
        payload = self._memories.export_personal(scope, include_all=include_all)
        if normalized_format == "json":
            return to_json(payload) + self._take_notice(event)
        if normalized_format in {"md", "markdown"}:
            return to_markdown(payload) + self._take_notice(event)
        return "导出失败：格式只支持 json 或 md（可加 all 附带其他状态元数据）。"

    def export_command(self, event: Any) -> str:
        return self.export(event, tail_after_command(event, "导出") or "json")

    async def import_command(self, event: Any) -> str:
        tail = tail_after_command(event, "导入")
        if tail.startswith("回滚"):
            job_id = tail[len("回滚"):].strip()
            if not job_id:
                return "用法：/织忆 导入 回滚 <任务ID>"
            scope = self._scope(event, enroll=False)
            operator_id = self._identity.resolve_operator_id(event)
            result = await self._imports.rollback(
                scope, job_id, operator_id=operator_id,
            )
            return format_rollback_result(result, scope_label="个人空间")
        dry_run = tail.strip().lower() in {"dry-run", "dryrun", "试运行"}
        if tail.strip() and not dry_run:
            return "用法：/织忆 导入 [dry-run]（请在同一条消息附上 JSON 导出文件）"
        payload, _name = await read_json_attachment(
            event, max_bytes=IMPORT_MAX_FILE_BYTES, purpose="导入",
        )
        scope = self._scope(event)
        operator_id = self._identity.resolve_operator_id(event)
        result = await self._imports.import_payload(
            scope, payload, operator_id=operator_id,
            file_sha256=payload_sha256(payload),
            guard=lambda: self._consent.require(
                scope, PersonalConsentType.PERSONAL_MEMORY,
            ),
            dry_run=dry_run,
        )
        return format_import_result(result, scope_label="个人空间") + self._take_notice(event)

    async def update(self, event: Any) -> str:
        payload = tail_after_command(event, "更新")
        parts = payload.split(maxsplit=2)
        if len(parts) != 3:
            return "用法：/织忆 更新 <记忆ID> <当前revision> <新内容>"
        memory_id, revision_text, content = parts
        try:
            expected_revision = int(revision_text)
        except ValueError as exc:
            raise ValidationError("revision 必须是正整数") from exc
        if expected_revision < 1:
            raise ValidationError("revision 必须是正整数")
        scope = self._scope(event)
        operator_id = self._identity.resolve_operator_id(event)
        memory, receipt = await self._memories.update_explicit(
            scope, memory_id, content, expected_revision=expected_revision,
            operator_id=operator_id,
        )
        state = "索引已同步" if receipt.index_state.value == "HEALTHY" else "正文已更新，索引待恢复"
        return f"记忆已更新：{memory.id}（revision {memory.current_revision}）\n{state}" + self._take_notice(event)

    def list(self, event: Any) -> str:
        notice = self._maintenance_notice()
        if notice:
            return notice
        scope = self._scope(event)
        memories = self._memories.list_active(scope)
        if not memories:
            return "当前没有可用的个人记忆。" + self._take_notice(event)
        lines = [f"{item.id} [{item.memory_type.value}] [revision {item.current_revision}] {item.content}" for item in memories[:30]]
        suffix = f"\n另有 {len(memories) - 30} 条未显示" if len(memories) > 30 else ""
        return "个人记忆：\n" + "\n".join(lines) + suffix + self._take_notice(event)

    async def query(self, event: Any) -> str:
        notice = self._maintenance_notice()
        if notice:
            return notice
        query = tail_after_command(event, "查询")
        if not query:
            return "用法：/织忆 查询 <问题>"
        scope = self._scope(event)
        memories, trace = self._recall.recall_with_trace(query, scope)
        if not memories:
            self._recall.record_diagnostics(trace)
            return "没有找到相关记忆。" + self._take_notice(event)
        await self._recall.record_access(tuple(item.id for item in memories), scope)
        lines = [f"[{item.memory_type.value}] {item.content}（{item.id}）" for item in memories]
        result = "检索到的个人记忆：\n" + "\n".join(lines) + self._take_notice(event)
        self._recall.record_diagnostics(
            trace, injected_ids=tuple(item.id for item in memories),
            estimated_tokens=estimate_tokens(result),
        )
        return result

    async def retrieval_debug(self, event: Any) -> str:
        notice = self._maintenance_notice()
        if notice:
            return notice
        query = tail_after_command(event, "检索调试")
        if not query:
            return "用法：/织忆 检索调试 <问题>"
        scope = self._scope(event)
        memories, trace = self._recall.recall_with_trace(query, scope)
        lines: list[str] = []
        channels = getattr(trace, "channels", None)
        if channels is not None:
            for channel in channels:
                line = (
                    f"- {channel.name}: enabled={channel.enabled} ok={channel.ok} "
                    f"candidates={len(channel.candidates)} ms={channel.latency_ms}"
                )
                if channel.degraded:
                    line += f" degraded=true error={channel.error_code}"
                lines.append(line)
            rerank = trace.rerank or {}
            line = (
                f"- rerank: enabled={rerank.get('enabled')} "
                f"provider={rerank.get('provider')} model={rerank.get('model')} "
                f"candidates={len(rerank.get('candidates') or [])}"
            )
            if rerank.get("skipped"):
                line += f" skipped={rerank['skipped']}"
            if rerank.get("degraded"):
                line += " degraded=true"
            lines.append(line)
            final = trace.final or {}
            lines.append(
                f"- final: selected={len(final.get('selected_ids') or [])} "
                f"tokens={final.get('estimated_tokens')} "
                f"latency_total={trace.latency_ms.get('total')}ms",
            )
        else:
            candidates = getattr(trace, "candidates", ()) or ()
            reasons: dict[str, int] = {}
            for item in candidates:
                reason = str(
                    item.get("filter_reason") or item.get("reason") or "eligible",
                )
                reasons[reason] = reasons.get(reason, 0) + 1
            lines.append(
                f"- FTS: candidates={len(candidates)} "
                f"result={len(getattr(trace, 'result_ids', ()) or ())}",
            )
            if reasons:
                lines.append(
                    "- filters: "
                    + ", ".join(f"{key}={value}" for key, value in sorted(reasons.items())),
                )
            lines.append("- rerank: enabled=false")
            lines.append("- final: selected=0 tokens=0")
        lines.append("结果：")
        lines.extend(
            f"  [{item.memory_type.value}] {item.content}（{item.id}）"
            for item in memories
        )
        if not memories:
            lines.append("  （无）")
        result = "检索调试：\n" + "\n".join(lines)
        self._recall.record_diagnostics(
            trace, injected_ids=tuple(item.id for item in memories),
            estimated_tokens=estimate_tokens(result),
        )
        return result

    async def delete(self, event: Any) -> str:
        tail = tail_after_command(event, "删除")
        parts = tail.split(maxsplit=1)
        if not parts:
            return "用法：/织忆 删除 <记忆ID>"
        memory_id = parts[0]
        if len(parts) != 2 or parts[1] != "确认":
            return f"删除记忆不可恢复。确认执行请发送：/织忆 删除 {memory_id} 确认"
        scope = self._scope(event, enroll=False)
        operator_id = self._identity.resolve_operator_id(event)
        receipt = await self._lifecycle.delete_memory(
            memory_id, scope_id=scope.id, subject_id=scope.identity.subject_id,
            operation_id=self._ids.new_id("operation"),
            operator_type=OperatorType.USER, operator_id=operator_id,
            at=self._clock.now(),
        )
        state = "索引已同步" if receipt.index_state.value == "HEALTHY" else "删除已提交，索引待恢复"
        purge = "" if receipt.purged is not False else "\n物理擦除未完成，将在下次插件启动时自动重试。"
        return f"记忆已删除。{state}{purge}"

    async def archive(self, event: Any) -> str:
        tail = tail_after_command(event, "归档")
        parts = tail.split(maxsplit=1)
        if not parts:
            return "用法：/织忆 归档 <记忆ID> 确认"
        memory_id = parts[0]
        if len(parts) != 2 or parts[1] != "确认":
            return (
                f"归档后该记忆不再参与检索和注入，可用 /织忆 恢复 {memory_id} 撤销。"
                f"确认执行请发送：/织忆 归档 {memory_id} 确认"
            )
        scope = self._scope(event, enroll=False)
        operator_id = self._identity.resolve_operator_id(event)
        receipt = await self._memories.archive_memory(
            scope, memory_id, operator_id=operator_id,
        )
        state = "索引已同步" if receipt.index_state.value == "HEALTHY" else "归档已提交，索引待恢复"
        return f"记忆已归档，可用 /织忆 恢复 {memory_id} 撤销。{state}"

    async def restore_memory(self, event: Any) -> str:
        tail = tail_after_command(event, "恢复")
        if not tail:
            return "用法：/织忆 恢复 <记忆ID>"
        memory_id = tail.split()[0]
        scope = self._scope(event, enroll=False)
        operator_id = self._identity.resolve_operator_id(event)
        try:
            receipt = await self._memories.restore_memory(
                scope, memory_id, operator_id=operator_id,
            )
        except InvalidTransition:
            return "恢复失败：只有你主动归档的记忆可以恢复；候选过期或生命周期归档不可恢复。"
        state = "索引已同步" if receipt.index_state.value == "HEALTHY" else "恢复已提交，索引待恢复"
        return f"记忆已恢复。{state}"

    async def purge(self, event: Any) -> str:
        tail = tail_after_command(event, "彻底删除")
        parts = tail.split(maxsplit=1)
        if not parts:
            return "用法：/织忆 彻底删除 <记忆ID> 确认"
        memory_id = parts[0]
        if len(parts) != 2 or parts[1] != "确认":
            return (
                f"彻底删除不可恢复，且会级联清除正文、索引与关联数据。"
                f"确认执行请发送：/织忆 彻底删除 {memory_id} 确认"
            )
        scope = self._scope(event, enroll=False)
        operator_id = self._identity.resolve_operator_id(event)
        receipt = await self._memories.purge_memory(
            scope, memory_id, operator_id=operator_id,
        )
        state = "索引已同步" if receipt.index_state.value == "HEALTHY" else "删除已提交，索引待恢复"
        purge = "" if receipt.purged is not False else "\n物理擦除未完成，将在下次插件启动时自动重试。"
        return f"记忆已彻底删除。{state}{purge}"

    async def clear(self, event: Any) -> str:
        if tail_after_command(event, "清空") != "确认":
            return "清空不可恢复。确认执行请发送：/织忆 清空 确认"
        scope = self._scope(event, enroll=False)
        operator_id = self._identity.resolve_operator_id(event)
        receipt = await self._lifecycle.clear_scope(
            scope.id, operation_id=self._ids.new_id("operation"),
            operator_type=OperatorType.USER, operator_id=operator_id,
            at=self._clock.now(),
        )
        state = "索引已重建" if receipt.index_state.value == "HEALTHY" else "清空已提交，索引待恢复"
        purge = "" if receipt.purged is not False else "\n物理擦除未完成，将在下次插件启动时自动重试。"
        return f"已清空 {receipt.affected_count} 条记忆。{state}{purge}"

    async def disable(self, event: Any) -> str:
        if tail_after_command(event, "关闭") != "确认":
            return "关闭会永久停止读写和注入（V0 不支持重新开启），但保留数据。确认执行请发送：/织忆 关闭 确认"
        scope = self._scope(event, enroll=False)
        operator_id = self._identity.resolve_operator_id(event)
        await self._lifecycle.disable_scope(
            scope.id, operation_id=self._ids.new_id("operation"),
            operator_type=OperatorType.USER, operator_id=operator_id,
            at=self._clock.now(),
        )
        return "个人记忆空间已永久关闭（V0 不支持重新开启）。数据仍保留，但普通读写和自动注入已停止。"
