from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from data.plugins.astrbot_plugin_weave_memory.adapters.astrbot import (
    web_api as web_api_module,
)
from data.plugins.astrbot_plugin_weave_memory.adapters.astrbot.web_api import (
    AstrBotManagementApi,
)
from data.plugins.astrbot_plugin_weave_memory.app.settings_service import (
    SettingsWriteService,
)
from data.plugins.astrbot_plugin_weave_memory.app.webui_security import WebUiSecurity
from data.plugins.astrbot_plugin_weave_memory.core.errors import (
    NotFound,
    StorageError,
    ValidationError,
)


class FakeClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


class FakeRequest:
    def __init__(self, *, username=None, query=None, body=None) -> None:
        self.username = username
        self.query = dict(query or {})
        self._body = body if body is not None else {}

    async def json(self, default=None):
        return self._body


class FakeContext:
    def __init__(self) -> None:
        self.routes: list[tuple[str, object, list[str], str]] = []

    def register_web_api(self, route, handler, methods, desc) -> None:
        self.routes.append((route, handler, methods, desc))


class FakeService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def overview(self):
        self.calls.append(("overview", {}))
        return {"memories": {"total": 0}}

    def list_memories(self, **kwargs):
        self.calls.append(("list_memories", kwargs))
        if kwargs.get("limit") == "bad":
            raise ValidationError("limit must be an integer")
        return {"items": [], "total": 0, "next_cursor": None}

    def list_candidates(self, **kwargs):
        self.calls.append(("list_candidates", kwargs))
        return {"items": [], "total": 0, "next_cursor": None}

    def get_memory(self, **kwargs):
        self.calls.append(("get_memory", kwargs))
        if kwargs["memory_id"] == "missing":
            raise NotFound("memory not found")
        return {"id": kwargs["memory_id"]}

    def memory_history(self, **kwargs):
        self.calls.append(("memory_history", kwargs))
        return {"memory": {}, "revisions": [], "sources": []}

    def list_groups(self):
        self.calls.append(("list_groups", {}))
        return {"items": []}

    def retrieval_debug(self, **kwargs):
        self.calls.append(("retrieval_debug", kwargs))
        if kwargs.get("query") == "boom":
            raise StorageError("disk failed")
        return {"candidates": [], "injected_ids": []}

    def settings(self):
        self.calls.append(("settings", {}))
        return {"candidate_ttl_days": 7}

    def maintenance_status(self):
        self.calls.append(("maintenance_status", {}))
        return {"schema_version": 10}

    def export_group_payload(self, **kwargs):
        self.calls.append(("export_group_payload", kwargs))
        return {"schema_version": "weave-memory-export-v2", "memories": []}

    async def import_group_payload(self, **kwargs):
        self.calls.append(("import_group_payload", kwargs))
        return {"imported": 0, "total": 0}

    def list_backups(self):
        self.calls.append(("list_backups", {}))
        return {"items": [{"backup_id": "b1"}]}

    def create_backup(self):
        self.calls.append(("create_backup", {}))
        return {"backup_id": "b1"}

    def restore_backup(self, **kwargs):
        self.calls.append(("restore_backup", kwargs))
        return {"backup_id": kwargs.get("backup_id"), "dry_run": kwargs.get("dry_run")}

    def reindex(self):
        self.calls.append(("reindex", {}))
        return {"rebuilt": True, "documents": 1}

    def list_personal_members(self):
        self.calls.append(("list_personal_members", {}))
        return {"items": [{"scope_id": "p1", "subject_id": "u1"}]}

    def personal_member_memories(self, **kwargs):
        self.calls.append(("personal_member_memories", kwargs))
        return {"items": [{"id": "m1", "content": "secret"}], "total": 1, "next_cursor": None}

    def revoke_personal_member(self, **kwargs):
        self.calls.append(("revoke_personal_member", kwargs))
        return {"scope_id": kwargs["scope_id"], "revoked": True, "consent_state": "REVOKED"}

    async def clear_personal_member(self, **kwargs):
        self.calls.append(("clear_personal_member", kwargs))
        return {"scope_id": kwargs["scope_id"], "cleared": True, "deleted_count": 1}

    def list_admin_groups(self):
        self.calls.append(("list_admin_groups", {}))
        return {"items": [{"scope_id": "g1", "group_id": "123"}]}

    async def clear_admin_group(self, **kwargs):
        self.calls.append(("clear_admin_group", kwargs))
        return {"scope_id": kwargs["scope_id"], "cleared": True, "deleted_count": 2}


class FakeGroupPersonal:
    member_opt_in_required = False

    def group_enabled(self, identity):
        return identity.scope_external_id == "g-enabled"


def make_api(*, username="admin", query=None, body=None,
             admin_usernames=(), group_personal_service=None,
             nonce_for=None, csrf=True, view_member_memories=False):
    request_body = dict(body or {})
    security = WebUiSecurity(FakeClock())
    if csrf:
        token = security.issue_token(username or "")["csrf_token"]
        request_body.setdefault("csrf_token", token)
    if nonce_for is not None:
        action, target = nonce_for
        request_body["nonce"] = security.issue_nonce(
            username or "", action=action, target=target,
        )["nonce"]
    request = FakeRequest(username=username, query=query, body=request_body)
    service = FakeService()
    api = AstrBotManagementApi(
        service, admin_usernames=admin_usernames,
        group_personal_service=group_personal_service,
        security=security,
        request_provider=lambda: request,
        view_member_memories=lambda: view_member_memories,
    )
    return api, service


def test_register_all_management_routes():
    api, _ = make_api()
    context = FakeContext()
    assert api.register(context) is True
    assert len(context.routes) == 47
    routes = {route: methods for route, _, methods, _ in context.routes}
    assert routes["/astrbot_plugin_weave_memory/v1/overview"] == ["GET"]
    assert routes["/astrbot_plugin_weave_memory/v1/retrieval/debug"] == ["POST"]
    assert routes["/astrbot_plugin_weave_memory/v1/export"] == ["GET"]
    assert routes["/astrbot_plugin_weave_memory/v1/import"] == ["POST"]
    assert "/astrbot_plugin_weave_memory/v1/memories/<id>" in routes
    assert "/astrbot_plugin_weave_memory/v1/memories/<id>/history" in routes
    assert api.register(object()) is False


def test_personal_export_endpoint_uses_binding_and_all_flag():
    class PersonalExportStub:
        def export_personal(self, scope, *, include_all=False):
            return {"schema_version": "weave-memory-export-v2", "scope": scope,
                    "include_all": include_all}

    class BindingStub:
        def require(self, username):
            return {"username": username}

    class ScopesStub:
        def find(self, identity):
            return "personal-scope-1"

        def is_enabled(self, scope):
            return True

    request = FakeRequest(username="admin", query={"all": "1"})
    security = WebUiSecurity(FakeClock())
    api = AstrBotManagementApi(
        FakeService(),
        personal_service=PersonalExportStub(),
        identity_binding=BindingStub(),
        personal_scopes=ScopesStub(),
        security=security,
        request_provider=lambda: request,
    )
    result = asyncio.run(api.h_personal_export())
    assert result["status"] == "ok"
    assert result["data"]["scope"] == "personal-scope-1"
    assert result["data"]["include_all"] is True


def test_admin_member_governance_routes_and_view_gate():
    api, service = make_api(username="admin")
    payload, status = asyncio.run(api.h_admin_members())
    assert status == 403
    assert payload["error"] == "AuthorizationDenied"

    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        view_member_memories=False,
    )
    result = asyncio.run(api.h_admin_members())
    assert result["status"] == "ok"
    assert result["data"]["items"][0]["scope_id"] == "p1"
    denied, status = asyncio.run(api.h_admin_member_memories("p1"))
    assert status == 403
    assert denied["error"] == "AuthorizationDenied"
    caps = asyncio.run(api.h_capabilities())
    assert caps["data"]["view_member_memories"] is False
    assert "admin.member.clear" in caps["data"]["nonce_required"]

    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        view_member_memories=True,
    )
    result = asyncio.run(api.h_admin_member_memories("p1"))
    assert result["status"] == "ok"
    assert result["data"]["items"][0]["content"] == "secret"
    caps = asyncio.run(api.h_capabilities())
    assert caps["data"]["view_member_memories"] is True


def test_admin_member_revoke_and_clear_require_nonce_and_csrf():
    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        body={}, csrf=False,
    )
    payload, status = asyncio.run(api.h_admin_member_revoke("p1"))
    assert status == 403
    assert service.calls == []

    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        body={}, nonce_for=("admin.member.revoke", "p1"),
    )
    result = asyncio.run(api.h_admin_member_revoke("p1"))
    assert result["status"] == "ok"
    assert result["data"]["revoked"] is True
    assert service.calls[-1][0] == "revoke_personal_member"

    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        body={}, nonce_for=("admin.member.clear", "p1"),
    )
    result = asyncio.run(api.h_admin_member_clear("p1"))
    assert result["status"] == "ok"
    assert result["data"]["cleared"] is True
    assert service.calls[-1][0] == "clear_personal_member"

    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        body={}, nonce_for=("admin.group.clear", "g1"),
    )
    result = asyncio.run(api.h_admin_group_clear("g1"))
    assert result["status"] == "ok"
    assert result["data"]["cleared"] is True
    assert service.calls[-1][0] == "clear_admin_group"


def test_import_preview_accepts_webui_wrapper():
    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        body={
            "platform": "astrbot", "tenant_id": "t", "group_id": "g",
            "payload": {"schema_version": "weave-memory-export-v2", "memories": []},
        },
        csrf=False,
    )
    result = asyncio.run(api.h_import_preview())
    assert result["status"] == "ok"
    assert service.calls[-1][0] == "import_group_payload"
    assert service.calls[-1][1]["payload"]["schema_version"] == "weave-memory-export-v2"
    assert service.calls[-1][1]["dry_run"] is True


def test_import_preview_forces_dry_run():
    api, service = make_api(
        username="admin",
        query={"platform": "astrbot", "tenant_id": "t", "group_id": "g", "dry_run": "0"},
        admin_usernames=("admin",),
        body={"schema_version": "weave-memory-export-v2", "memories": []},
        csrf=False,
    )
    result = asyncio.run(api.h_import_preview())
    assert result["status"] == "ok"
    assert service.calls[-1] == (
        "import_group_payload",
        {"platform": "astrbot", "tenant_id": "t", "group_id": "g",
         "username": "admin", "payload": {"schema_version": "weave-memory-export-v2", "memories": []},
         "dry_run": True},
    )


def test_import_export_fail_closed_without_admin_whitelist():
    api, service = make_api(username="admin")
    payload, status = asyncio.run(api.h_export())
    assert status == 403
    assert payload["error"] == "AuthorizationDenied"
    assert service.calls == []

    api, service = make_api(username="someone", admin_usernames=("admin",))
    _, status = asyncio.run(api.h_export())
    assert status == 403
    assert service.calls == []

    api, service = make_api(username=None, admin_usernames=("admin",))
    _, status = asyncio.run(api.h_import())
    assert status == 403
    assert service.calls == []


def test_admin_export_and_import_reach_service():
    query = {"platform": "astrbot", "tenant_id": "t", "group_id": "g", "all": "1"}
    api, service = make_api(
        username="admin", query=query, admin_usernames=("admin",),
    )
    payload = asyncio.run(api.h_export())
    assert payload["status"] == "ok"
    name, kwargs = service.calls[-1]
    assert name == "export_group_payload"
    assert kwargs["include_all"] is True
    assert kwargs["username"] == "admin"
    assert kwargs["group_id"] == "g"

    api, service = make_api(
        username="admin", query=query, admin_usernames=("admin",),
        body={"memories": []}, csrf=False,
    )
    result = asyncio.run(api.h_import())
    assert result["status"] == "ok"
    name, kwargs = service.calls[-1]
    assert name == "import_group_payload"
    assert kwargs["payload"] == {"memories": []}
    assert kwargs["username"] == "admin"


def test_missing_username_is_forbidden():
    api, service = make_api(username=None)
    payload, status = asyncio.run(api.h_overview())
    assert status == 403
    assert payload["error"] == "AuthorizationDenied"
    assert service.calls == []


def test_admin_whitelist_denies_other_users():
    api, service = make_api(username="someone", admin_usernames=("admin",))
    payload, status = asyncio.run(api.h_overview())
    assert status == 403
    assert service.calls == []

    api, service = make_api(username="admin", admin_usernames=("admin",))
    payload = asyncio.run(api.h_overview())
    assert payload["status"] == "ok"
    assert service.calls == [("overview", {})]


def test_group_query_params_and_personal_scope_rejection():
    api, service = make_api(query={
        "platform": "astrbot", "tenant_id": "t1", "group_id": "g1",
    })
    result = asyncio.run(api.h_memories())
    assert result["status"] == "ok"
    assert service.calls[-1] == ("list_memories", {
        "platform": "astrbot", "tenant_id": "t1", "group_id": "g1",
        "limit": None, "cursor": None, "memory_type": None, "status": None,
    })

    api, service = make_api(query={"scope": "PERSONAL", "group_id": "g1"})
    payload, status = asyncio.run(api.h_memories())
    assert status == 403
    assert service.calls == []


def test_path_params_and_error_mapping():
    api, service = make_api(query={
        "platform": "astrbot", "tenant_id": "t1", "group_id": "g1",
    })
    assert asyncio.run(api.h_memory(id="m1"))["data"] == {"id": "m1"}
    payload, status = asyncio.run(api.h_memory(id="missing"))
    assert status == 404
    assert payload["message"] == "not found"

    api, _ = make_api(query={
        "platform": "astrbot", "tenant_id": "t1", "group_id": "g1",
        "limit": "bad",
    })
    payload, status = asyncio.run(api.h_memories())
    assert status == 400
    assert payload["error"] == "ValidationError"


def test_retrieval_debug_body_and_personal_rejection():
    api, service = make_api(body={
        "platform": "astrbot", "tenant_id": "t1", "group_id": "g1",
        "query": "复盘", "limit": 5,
    })
    result = asyncio.run(api.h_retrieval_debug())
    assert result["status"] == "ok"
    assert service.calls[-1] == ("retrieval_debug", {
        "platform": "astrbot", "tenant_id": "t1", "group_id": "g1",
        "query": "复盘", "limit": 5,
    })

    api, service = make_api(body={"scope": "PERSONAL", "query": "x"})
    payload, status = asyncio.run(api.h_retrieval_debug())
    assert status == 403
    assert service.calls == []

    api, _ = make_api(body={
        "platform": "astrbot", "tenant_id": "t1", "group_id": "g1",
        "query": "boom",
    })
    payload, status = asyncio.run(api.h_retrieval_debug())
    assert status == 503
    assert payload["message"] == "service unavailable"


def test_settings_and_maintenance_are_read_only():
    api, service = make_api()
    assert asyncio.run(api.h_settings())["data"] == {"candidate_ttl_days": 7}
    assert asyncio.run(api.h_maintenance_status())["data"] == {"schema_version": 10}
    methods = {name for name, _ in service.calls}
    assert methods == {"settings", "maintenance_status"}


def test_maintenance_backup_requires_admin_and_confirm():
    api, service = make_api(username="admin", body={"confirm": True})
    payload, status = asyncio.run(api.h_maintenance_backup())
    assert status == 403
    assert service.calls == []

    api, service = make_api(
        username="admin", admin_usernames=("admin",), body={},
    )
    payload, status = asyncio.run(api.h_maintenance_backup())
    assert status == 400
    assert payload["error"] == "ValidationError"

    api, service = make_api(
        username="admin", admin_usernames=("admin",), body={"confirm": True},
    )
    assert asyncio.run(api.h_maintenance_backup())["status"] == "ok"
    assert service.calls == [("create_backup", {})]


def test_maintenance_restore_dry_run_and_confirm():
    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        body={"backup_id": "b1", "dry_run": True},
    )
    result = asyncio.run(api.h_maintenance_restore())
    assert result["status"] == "ok"
    assert service.calls[-1] == ("restore_backup", {
        "backup_id": "b1", "mode": "merge", "dry_run": True, "confirm": False,
    })

    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        body={"backup_id": "b1"},
    )
    payload, status = asyncio.run(api.h_maintenance_restore())
    assert status == 400

    api, service = make_api(
        username="admin", admin_usernames=("admin",),
        body={"backup_id": "b1", "mode": "revert", "confirm": True},
        nonce_for=("restore", "b1"),
    )
    assert asyncio.run(api.h_maintenance_restore())["status"] == "ok"
    assert service.calls[-1][1]["mode"] == "revert"
    assert service.calls[-1][1]["confirm"] is True


def test_maintenance_reindex_requires_confirm():
    api, service = make_api(username="admin", admin_usernames=("admin",))
    payload, status = asyncio.run(api.h_maintenance_reindex())
    assert status == 400
    assert service.calls == []

    api, service = make_api(
        username="admin", admin_usernames=("admin",), body={"confirm": True},
    )
    assert asyncio.run(api.h_maintenance_reindex())["data"] == {
        "rebuilt": True, "documents": 1,
    }


def test_group_personal_status_only_exposes_group_switch():
    api, service = make_api(
        query={"platform": "astrbot", "tenant_id": "t1", "group_id": "g-enabled"},
        group_personal_service=FakeGroupPersonal(),
    )
    result = asyncio.run(api.h_group_personal_status())
    assert result["status"] == "ok"
    assert result["data"]["group_enabled"] is True
    assert result["data"]["member_opt_in_required"] is False
    assert "user_opted_in" not in result["data"]

    api, _ = make_api(
        query={"scope": "PERSONAL", "platform": "astrbot", "tenant_id": "t1", "group_id": "g-enabled"},
        group_personal_service=FakeGroupPersonal(),
    )
    payload, status = asyncio.run(api.h_group_personal_status())
    assert status == 403
    assert payload["error"] == "AuthorizationDenied"


def test_backup_list_requires_explicit_admin_whitelist():
    api, service = make_api(username="admin")
    payload, status = asyncio.run(api.h_maintenance_backups())
    assert status == 403
    assert service.calls == []

    api, service = make_api(username="admin", admin_usernames=("admin",))
    result = asyncio.run(api.h_maintenance_backups())
    assert result["status"] == "ok"
    assert result["data"]["items"][0]["backup_id"] == "b1"
    assert service.calls == [("list_backups", {})]


def test_import_rejects_oversized_body(monkeypatch):
    monkeypatch.setattr(web_api_module, "IMPORT_MAX_FILE_BYTES", 32)
    api, service = make_api(
        username="admin",
        query={"platform": "astrbot", "tenant_id": "t", "group_id": "g"},
        admin_usernames=("admin",), body={"memories": ["x" * 100]}, csrf=False,
    )
    payload, status = asyncio.run(api.h_import())
    assert status == 400
    assert payload["error"] == "ValidationError"
    assert service.calls == []


def test_settings_mixed_save_uses_important_nonce_target():
    schema = {
        "operation_retention_days": {"type": "int", "default": 365},
        "candidate_ttl_days": {"type": "int", "default": 7},
    }
    written = []
    writer = SettingsWriteService(schema, writer=written.append)
    security = WebUiSecurity(FakeClock())
    token = security.issue_token("admin")["csrf_token"]
    nonce = security.issue_nonce(
        "admin", action="settings", target="operation_retention_days",
    )["nonce"]
    request = FakeRequest(
        username="admin",
        body={
            "csrf_token": token,
            "nonce": nonce,
            "values": {"operation_retention_days": 0, "candidate_ttl_days": 5},
        },
    )
    api = AstrBotManagementApi(
        FakeService(), admin_usernames=("admin",),
        settings_writer=writer,
        settings_provider=lambda: {
            "operation_retention_days": 365, "candidate_ttl_days": 7,
        },
        security=security, request_provider=lambda: request,
    )
    result = asyncio.run(api.h_update_settings())
    assert result["status"] == "ok"
    assert result["data"]["saved"] == [
        "candidate_ttl_days", "operation_retention_days",
    ]
    assert written[-1]["operation_retention_days"] == 0
    assert written[-1]["candidate_ttl_days"] == 5


def test_non_domain_error_returns_generic_500():
    api, service = make_api(username="admin")

    def boom():
        raise RuntimeError("sensitive internal detail")

    service.overview = boom
    payload, status = asyncio.run(api.h_overview())
    assert status == 500
    assert payload == {
        "status": "error", "error": "InternalError", "message": "internal error",
    }
