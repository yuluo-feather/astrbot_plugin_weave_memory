from types import SimpleNamespace

from data.plugins.astrbot_plugin_weave_memory.adapters.astrbot.command_text import (
    tail_after_command,
)


def _event(message: str):
    return SimpleNamespace(message_str=message)


def test_tail_after_command_requires_word_boundary():
    assert tail_after_command(_event("/织忆 备份恢复 b1 确认"), "备份") == "备份恢复 b1 确认"
    assert tail_after_command(_event("/织忆 备份 列表"), "备份") == "列表"
    assert tail_after_command(_event("/织忆 备份"), "备份") == ""
    assert tail_after_command(_event("织忆 备份恢复 b1"), "备份恢复") == "b1"
    assert tail_after_command(_event("/织忆 备份\t列表"), "备份") == "列表"
