import json
from pathlib import Path

SCHEMA_PATH = Path(__file__).parents[2] / "_conf_schema.json"
SUPPORTED_TYPES = {
    "int", "float", "bool", "string", "text", "list", "file",
    "object", "template_list", "dict",
}


def test_config_schema_uses_astrbot_supported_types():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    for key, spec in schema.items():
        assert spec["type"] in SUPPORTED_TYPES, key
        if spec["type"] == "object":
            assert "items" in spec, f"{key}: AstrBot object schema requires items"


def test_v2_defaults_are_safe_and_frozen():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    expected = {
        "hybrid_retrieval_enabled": True,
        "vector_index_enabled": True,
        "rerank_enabled": True,
        "auto_enroll": True,
        "personal_max_tokens": 384,
        "personal_max_memories": 4,
        "personal_candidate_limit": 12,
        "backup_interval_hours": 0,
        "group_personal_member_opt_in_required": False,
        "query_classifier_mode": "rules",
        "vector_candidate_limit": 20,
        "hybrid_candidate_limit": 24,
        "tag_candidate_limit": 10,
        "time_candidate_limit": 10,
        "vector_relevance_threshold": 0.35,
        "fts_relevance_ratio": 0.3,
        "vector_snapshot_cache_mb": 64,
        "embedding_provider_id": "",
        "embedding_batch_size": 50,
        "embedding_cache_mb": 100,
        "embedding_cache_ttl_minutes": 30,
        "embedding_timeout_seconds": 5,
        "embedding_max_text_chars": 1200,
        "rerank_max_docs": 16,
        "rerank_max_text_chars": 1200,
        "provider_call_audit_retention_days": 90,
        "index_job_max_attempts": 5,
        "index_worker_interval_seconds": 15,
        "archive_retention_days": 30,
        "purge_batch_size": 100,
        "purge_interval_seconds": 3600,
    }
    for key, default in expected.items():
        assert key in schema, key
        assert schema[key]["default"] == default, key



def test_model_selector_schema_and_removed_provider_gates():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert schema["embedding_provider_id"]["_special"] == "select_provider_embedding"
    assert schema["rerank_provider_id"]["_special"] == "select_provider_rerank"
    assert schema["api_admin_view_member_memories"]["default"] is False
    assert schema["api_admin_view_member_memories"]["type"] == "bool"
    for removed in (
        "external_provider_opt_in",
        "external_provider_allowlist",
        "embedding_model",
        "rerank_model",
    ):
        assert removed not in schema
