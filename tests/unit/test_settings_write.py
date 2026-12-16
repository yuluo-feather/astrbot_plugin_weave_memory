import json
from pathlib import Path

import pytest
from data.plugins.astrbot_plugin_weave_memory.app.settings_service import (
    SettingsWriteService,
)
from data.plugins.astrbot_plugin_weave_memory.core.errors import (
    AuthorizationDenied,
    ValidationError,
)

SCHEMA = {
    "group_max_tokens": {"type": "int", "default": 192},
    "personal_max_memories": {"type": "int", "default": 4},
    "api_admin_usernames": {"type": "list", "default": []},
    "webui_enabled": {"type": "bool", "default": True},
    "provider_api_key": {"type": "string", "default": ""},
}


def make_service():
    saved: list[dict] = []
    service = SettingsWriteService(SCHEMA, writer=lambda values: saved.append(values))
    return service, saved


def test_unknown_key_is_rejected():
    service, saved = make_service()
    with pytest.raises(ValidationError):
        service.update("admin", {"nope": 1}, current={}, require_nonce=lambda _k: None)
    assert saved == []


def test_secret_key_is_rejected():
    service, saved = make_service()
    with pytest.raises(AuthorizationDenied):
        service.update(
            "admin", {"provider_api_key": "x"}, current={},
            require_nonce=lambda _k: None,
        )
    assert saved == []


def test_type_validation():
    service, _saved = make_service()
    for bad in ({"group_max_tokens": "12"}, {"webui_enabled": "yes"},
                {"api_admin_usernames": "admin"}):
        with pytest.raises(ValidationError):
            service.update("admin", bad, current={}, require_nonce=lambda _k: None)


def test_important_key_requires_nonce_and_reports_reload():
    service, saved = make_service()
    requested: list[str] = []

    result = service.update(
        "admin", {"group_max_tokens": 256, "api_admin_usernames": ["root"]},
        current={"webui_enabled": True},
        require_nonce=requested.append,
    )
    assert requested == ["api_admin_usernames"]
    assert result["saved"] == ["api_admin_usernames", "group_max_tokens"]
    assert result["reload_required"] == ["api_admin_usernames", "group_max_tokens"]
    assert saved[-1]["group_max_tokens"] == 256
    assert saved[-1]["webui_enabled"] is True


def test_hot_apply_key_does_not_require_reload():
    service, _saved = make_service()
    result = service.update(
        "admin", {"webui_enabled": False}, current={},
        require_nonce=lambda _k: None,
    )
    assert result["reload_required"] == []
    assert result["important"] == ["webui_enabled"]


def test_empty_update_is_rejected():
    service, _saved = make_service()
    with pytest.raises(ValidationError):
        service.update("admin", {}, current={}, require_nonce=lambda _k: None)


def test_describe_returns_chinese_metadata_for_full_schema():
    schema = json.loads(
        (Path(__file__).resolve().parents[2] / "_conf_schema.json").read_text(
            encoding="utf-8",
        ),
    )
    service = SettingsWriteService(schema, writer=lambda _values: None)
    payload = service.describe()
    group_ids = [group["id"] for group in payload["groups"]]
    assert group_ids == [
        "personal", "extraction", "group", "retrieval",
        "provider", "storage", "security",
    ]
    items = {item["key"]: item for item in payload["items"]}
    assert set(items) == set(schema)
    for key, item in items.items():
        assert item["label"] and item["label"] != key, key
        assert item["group"] in group_ids, key
        assert isinstance(item["description"], str)
        assert isinstance(item["hint"], str)
        assert isinstance(item["options"], list)
    assert items["candidate_ttl_days"]["label"] == "候选记忆有效期（天）"
    assert {
        "value": 7, "label": "7 天 推荐",
    } in items["candidate_ttl_days"]["options"]
    assert items["query_classifier_mode"]["options"] == [
        {"value": "rules", "label": "规则分类"},
        {"value": "off", "label": "关闭"},
    ]


def test_describe_uses_dynamic_provider_choices():
    schema = {
        "embedding_provider_id": {"type": "string", "default": ""},
        "rerank_provider_id": {"type": "string", "default": ""},
    }

    def choices(key):
        if key == "embedding_provider_id":
            return [
                {"value": "", "label": "自动（使用第一个可用的嵌入模型）"},
                {"value": "emb", "label": "emb（bge-m3）"},
            ]
        return [
            {"value": "", "label": "不使用重排"},
            {"value": "rr", "label": "rr（bge-reranker）"},
        ]

    service = SettingsWriteService(
        schema, writer=lambda _values: None, choice_provider=choices,
    )
    items = {item["key"]: item for item in service.describe()["items"]}
    assert items["embedding_provider_id"]["options"][1] == {
        "value": "emb", "label": "emb（bge-m3）",
    }
    assert items["rerank_provider_id"]["options"][0] == {
        "value": "", "label": "不使用重排",
    }
    assert items["embedding_provider_id"]["group"] == "provider"
    assert items["rerank_provider_id"]["group"] == "retrieval"
