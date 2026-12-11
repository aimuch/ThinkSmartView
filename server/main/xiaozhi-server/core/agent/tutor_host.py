"""[xiaozhi-hub] AI 讲题（tutor/thinksmart-tutor.py，来自 fubin0478/thinksmart-view）在网关上按需跑：设备第一次打开讲题页时启动，
20 分钟没人用就停（上游在设备上也是这样省内存）。它读网关的 data/.config.yaml 用选好的大模型讲题，语音识别和合成走网关的
/kiosk/asr、/kiosk/tts，看图走 /kiosk/vision（后台「大模型 → 看图模型」）；记录（错题本、听写、历史）存在 data/tutor/。"""
import asyncio
import os
import socket
import sys
import time

from config.config_loader import get_project_dir

PORT = int(os.environ.get("XIAOMAI_TUTOR_PORT", "18096"))
IDLE = 20 * 60
_state = {"proc": None, "used": 0.0, "reaper": None}


def url() -> str:
    return f"http://127.0.0.1:{PORT}"


def _up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.3):
            return True
    except OSError:
        return False


async def ensure(mobile_url: str = "") -> bool:
    """讲题服务在跑就记一下「用过」；没跑就启动，等它能连上（最多 25 秒）。"""
    _state["used"] = time.monotonic()
    p = _state["proc"]
    if p is not None and p.returncode is None and _up():
        return True
    if p is None or p.returncode is not None:
        root = get_project_dir()
        here = os.path.join(root, "tutor")
        state = os.path.join(root, "data", "tutor")
        os.makedirs(state, mode=0o700, exist_ok=True)
        env = dict(os.environ, TUTOR_PORT=str(PORT), TUTOR_SHARE=os.path.join(here, "web"), TUTOR_STATE=state,
                   TUTOR_HUB_CFG=os.path.join(root, "data", ".config.yaml"), TUTOR_MOBILE_URL=mobile_url,
                   TUTOR_STUDY_CONFIG=os.path.join(state, "study-none.json"), TUTOR_STUDY_SECRET=os.path.join(state, "study-none.secret"),
                   PYTHONPATH=here + os.pathsep + os.environ.get("PYTHONPATH", ""))
        _state["proc"] = await asyncio.create_subprocess_exec(sys.executable, "-B", os.path.join(here, "thinksmart-tutor.py"),
                                                              cwd=here, env=env, stdout=asyncio.subprocess.DEVNULL,
                                                              stderr=open(os.path.join(state, "tutor.log"), "ab"))
        if _state["reaper"] is None:
            _state["reaper"] = asyncio.get_running_loop().create_task(_reap())
    for _ in range(100):
        if _up():
            return True
        if _state["proc"].returncode is not None:
            return False
        await asyncio.sleep(0.25)
    return False


async def _reap():
    while True:
        await asyncio.sleep(60)
        p = _state["proc"]
        if p is not None and p.returncode is None and time.monotonic() - _state["used"] > IDLE:
            p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 10)
            except asyncio.TimeoutError:
                p.kill()


def touch():
    _state["used"] = time.monotonic()
