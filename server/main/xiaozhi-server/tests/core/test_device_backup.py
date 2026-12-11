"""[xiaozhi-hub] 设备设置备份和换机（core/agent/device_backup.py）。"""
import gzip

import pytest

from core.agent import device_backup as db


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_root", lambda: str(tmp_path / "device_backups"))


def test_save_keep_list_and_restore_to_another_device():
    blob = gzip.compress(b"x" * 100)
    for i in range(9):
        db.save("22:1d:e1:e9:2d:43", blob, now=1796900000 + i * 86400)
    lst = db.listing({"22:1d:e1:e9:2d:43": "书房"})
    assert lst[0]["name"] == "书房" and len(lst[0]["backups"]) == db.KEEP
    newest = lst[0]["backups"][0]["name"]
    db.restore_to("aa:bb", "22:1d:e1:e9:2d:43", newest)      # 换机：恢复到另一台
    assert db.pending("aa:bb")["name"] == newest
    assert db.path("22:1d:e1:e9:2d:43", newest).endswith(newest)
    db.done("aa:bb")
    assert db.pending("aa:bb") is None


def test_rejects_bad_input():
    with pytest.raises(db.BackupError):
        db.save("d1", b"not gzip")
    with pytest.raises(db.BackupError):
        db.path("d1", "../../etc/passwd")
    with pytest.raises(db.BackupError):
        db.save("", gzip.compress(b"x"))
