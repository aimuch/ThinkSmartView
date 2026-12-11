"""[xiaozhi-hub] 手机给屏幕留言（core/agent/msg_board.py）。"""
import pytest

from core.agent import msg_board as mb


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(mb, "_root", lambda: str(tmp_path))


def test_text_message_delivered_once_then_seen():
    item = mb.add("d1", "妈妈", "晚饭在锅里")
    assert [x["text"] for x in mb.take_new("d1")] == ["晚饭在锅里"]
    assert mb.take_new("d1") == []                     # 取一次就算给过了
    assert mb.seen("d1", item["id"]) and mb.items("d1")[0]["seen"]
    assert mb.take_new("d2") == []


def test_voice_kept_and_trimmed(tmp_path):
    wav = b"RIFF" + b"\0" * 48100
    item = mb.add("d1", "爸爸", "", wav, "记得取快递")
    assert item["audio"] and item["transcript"] == "记得取快递" and abs(item["seconds"] - 1.0) < 0.05
    assert open(mb.audio_path(item["id"]), "rb").read() == wav
    for i in range(mb.MAX_ITEMS):
        mb.add("d1", "妈妈", f"第{i}条")
    import os
    assert not os.path.exists(mb.audio_path(item["id"]))   # 挤出去的语音一起删
    with pytest.raises(mb.BoardError):
        mb.add("d1", "妈妈", "")
    with pytest.raises(mb.BoardError):
        mb.audio_path("../x")
