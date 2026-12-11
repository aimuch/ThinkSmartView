"""[xiaozhi-hub] 设备自己的设置备份和换机（想法来自 fubin0478/thinksmart-view 的「完整迁移备份」）。

设备每天把本机的设置（config.json、闹钟、本机相册、工具箱的生词本 / 课程表 / 吃药提醒 / 倒数日、米家登录）打成 .tar.gz
交上来（/kiosk/device-backup），存在 data/device_backups/<设备>/，每台留最近 KEEP 份；data 文件夹本来就随网关备份进 NAS。
网关后台「备份」页能下载，也能「恢复到」某台设备（换了一台新的、刷机以后）：记一条待恢复，那台设备下次来问
（/kiosk/device-backup/pending，十分钟一次）时取走、换上、重启客户端。
"""
import json
import os
import re
import time

from config.config_loader import get_project_dir

KEEP = 7
MAX_BYTES = 30 * 1024 * 1024
NAME_RE = re.compile(r"\d{8}-\d{6}\.tar\.gz")


class BackupError(Exception):
    pass


def _root() -> str:
    return os.path.join(get_project_dir(), "data", "device_backups")


def _safe_id(device: str) -> str:
    d = re.sub(r"[^0-9A-Za-z:_-]", "", str(device or ""))[:40]
    if not d:
        raise BackupError("设备 ID 不对")
    return d.replace(":", "-")


def _dir(device: str) -> str:
    return os.path.join(_root(), _safe_id(device))


def save(device: str, blob: bytes, now: float = None) -> dict:
    if not blob or len(blob) > MAX_BYTES:
        raise BackupError("备份是空的或太大了")
    if blob[:2] != b"\x1f\x8b":
        raise BackupError("不是 .tar.gz")
    d = _dir(device)
    os.makedirs(d, mode=0o700, exist_ok=True)
    name = time.strftime("%Y%m%d-%H%M%S", time.localtime(now or time.time())) + ".tar.gz"
    tmp = os.path.join(d, "." + name)
    with open(tmp, "wb") as f:
        f.write(blob)
    os.chmod(tmp, 0o600)
    os.replace(tmp, os.path.join(d, name))
    for old in sorted(n for n in os.listdir(d) if NAME_RE.fullmatch(n))[:-KEEP]:
        os.remove(os.path.join(d, old))
    return {"name": name, "size": len(blob)}


def listing(names: dict = None) -> list:
    """[{device, name, backups: [{name, size, at}], pending}]，新的在前。"""
    root, out = _root(), []
    if not os.path.isdir(root):
        return out
    pend = _pending()
    for dd in sorted(os.listdir(root)):
        p = os.path.join(root, dd)
        if not os.path.isdir(p):
            continue
        device = dd.replace("-", ":")
        files = sorted((n for n in os.listdir(p) if NAME_RE.fullmatch(n)), reverse=True)
        out.append({"device": device, "name": (names or {}).get(device, ""),
                    "backups": [{"name": n, "size": os.path.getsize(os.path.join(p, n)), "at": os.path.getmtime(os.path.join(p, n))} for n in files],
                    "pending": pend.get(device)})
    return out


def path(device: str, name: str) -> str:
    if not NAME_RE.fullmatch(str(name or "")):
        raise BackupError("没有这份备份")
    p = os.path.join(_dir(device), name)
    if not os.path.isfile(p):
        raise BackupError("没有这份备份")
    return p


def _pending_path() -> str:
    return os.path.join(_root(), "pending.json")


def _pending() -> dict:
    try:
        with open(_pending_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_pending(d: dict):
    os.makedirs(_root(), mode=0o700, exist_ok=True)
    tmp = _pending_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, _pending_path())


def restore_to(target: str, source: str, name: str) -> dict:
    """把 source 设备的 name 这份记成 target 设备待恢复（换机：source 可以是另一台）。"""
    path(source, name)
    _safe_id(target)
    d = _pending()
    d[target] = {"source": source, "name": name, "at": time.time()}
    _write_pending(d)
    return d[target]


def pending(device: str):
    return _pending().get(device)


def done(device: str):
    d = _pending()
    if d.pop(device, None) is not None:
        _write_pending(d)


def cancel(device: str):
    done(device)
