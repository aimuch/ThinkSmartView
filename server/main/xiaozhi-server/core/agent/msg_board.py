"""[xiaozhi-hub] 手机给屏幕留言（想法来自 fubin0478/thinksmart-view 的留言板）。

家人手机打开 /msg/<密钥>（和这台设备清单「手机看」的密钥一样），写字或录一段话发给这台小麦；设备二十秒内取走，
首页出一张便签、「叮」一声，点一下念出来（语音的就放原声）。设备上点「知道了」后，手机页那条标「看过了」。
语音转成 24 kHz 单声道 WAV 存在 data/msg_board/（设备直接放），能识别的话顺便转成文字放在便签上。
每台留最近 MAX_ITEMS 条。
"""
import json
import os
import re
import secrets
import subprocess
import threading
import time

from config.config_loader import get_project_dir

MAX_ITEMS = 50
MAX_TEXT = 300
MAX_AUDIO_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 60
_lock = threading.Lock()


class BoardError(Exception):
    pass


def _root() -> str:
    return os.path.join(get_project_dir(), "data")


def _path() -> str:
    return os.path.join(_root(), "msg_board.json")


def _audio_dir() -> str:
    return os.path.join(_root(), "msg_board")


def _load() -> dict:
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, _path())


def audio_path(item_id: str) -> str:
    if not re.fullmatch(r"m[0-9a-f]{12}", str(item_id or "")):
        raise BoardError("没有这条")
    return os.path.join(_audio_dir(), item_id + ".wav")


def to_wav(blob: bytes, rate: int = 24000) -> bytes:
    """手机录的（webm/opus、mp4/aac…）转成单声道 16 位 WAV；最多 MAX_SECONDS 秒。"""
    try:
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-t", str(MAX_SECONDS), "-ac", "1", "-ar", str(rate),
                            "-f", "wav", "pipe:1"], input=blob, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise BoardError(f"语音转不了（{type(e).__name__}）") from None
    if p.returncode != 0 or len(p.stdout) < 1000:
        raise BoardError("这段语音读不出来，再录一次试试")
    return p.stdout


def add(device: str, sender: str, text: str = "", wav: bytes = None, transcript: str = "") -> dict:
    text = str(text or "").strip()[:MAX_TEXT]
    if not text and not wav:
        raise BoardError("写点什么，或者按住录一段")
    item = {"id": "m" + secrets.token_hex(6), "from": str(sender or "").strip()[:12] or "家里人", "text": text,
            "transcript": str(transcript or "").strip()[:MAX_TEXT], "audio": bool(wav),
            "seconds": round((len(wav) - 44) / 48000, 1) if wav else 0, "at": time.time(), "delivered": False, "seen": False}
    if wav:
        os.makedirs(_audio_dir(), mode=0o700, exist_ok=True)
        with open(audio_path(item["id"]), "wb") as f:
            f.write(wav)
    with _lock:
        d = _load()
        dev = d.setdefault("devices", {}).setdefault(device, {"items": []})
        dev["items"] = (dev["items"] + [item])[-MAX_ITEMS:]
        kept = {x["id"] for v in d["devices"].values() for x in v.get("items", [])}
        _save(d)
    if os.path.isdir(_audio_dir()):          # 挤出去的那几条的语音一起删
        for n in os.listdir(_audio_dir()):
            if n.split(".")[0] not in kept:
                try:
                    os.remove(os.path.join(_audio_dir(), n))
                except OSError:
                    pass
    return item


def items(device: str) -> list:
    return list(((_load().get("devices") or {}).get(device) or {}).get("items") or [])[::-1]


def take_new(device: str) -> list:
    """设备来取：还没给过它的那几条（取一次就算给过了）。"""
    with _lock:
        d = _load()
        dev = (d.get("devices") or {}).get(device)
        if not dev:
            return []
        new = [x for x in dev["items"] if not x.get("delivered")]
        if new:
            for x in new:
                x["delivered"] = True
            _save(d)
        return new


def seen(device: str, item_id: str) -> bool:
    with _lock:
        d = _load()
        for x in ((d.get("devices") or {}).get(device) or {}).get("items") or []:
            if x["id"] == item_id:
                x["seen"], x["seen_at"] = True, time.time()
                _save(d)
                return True
    return False
