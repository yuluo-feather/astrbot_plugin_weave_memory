import asyncio

import pytest
from data.plugins.astrbot_plugin_weave_memory.adapters.astrbot.attachments import (
    read_json_attachment,
)
from data.plugins.astrbot_plugin_weave_memory.core.errors import ValidationError


class _Component:
    type = "File"

    def __init__(self, path):
        self.file = str(path)


def _event(path):
    return type("Event", (), {
        "message_obj": type("Obj", (), {"message": [_Component(path)]})(),
    })()


def test_attachment_rejects_file_over_limit(tmp_path):
    path = tmp_path / "big.json"
    path.write_bytes(b"{" + b"a" * 64 + b"}")
    with pytest.raises(ValidationError, match="超过上限"):
        asyncio.run(read_json_attachment(_event(path), max_bytes=16, purpose="导入"))


def test_attachment_reads_valid_json_within_limit(tmp_path):
    path = tmp_path / "ok.json"
    path.write_text('{"ok": true}', encoding="utf-8")
    payload, name = asyncio.run(
        read_json_attachment(_event(path), max_bytes=64, purpose="导入"),
    )
    assert payload == {"ok": True}
    assert name == "ok.json"
