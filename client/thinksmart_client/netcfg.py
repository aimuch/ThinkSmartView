"""设置 → 网络 → DNS 和代理（来自 fubin0478/thinksmart-view：系统层的 /usr/local/sbin/thinksmart-net-ctl 以 root 改
NetworkManager 里当前 Wi‑Fi 的 DNS、代理，先试一下，改坏了自己退回）。这里只是把页面的请求转给它（sudo -n，标准输入给 JSON）。"""
import asyncio
import json
import os
import subprocess

SCRIPT = os.environ.get('TS_NET_CTL_BIN', '/usr/local/sbin/thinksmart-net-ctl')
ACTIONS = {'status': 10, 'set-dns': 70, 'test-dns': 12, 'set-proxy': 70, 'test-proxy': 20,
           'get-timezone': 10, 'set-timezone': 20}   # 时区（上游 issue #15）：系统层 0.2.29 起有
TZ_MODULE = os.environ.get('TS_TZ_MODULE', '/usr/local/bin/thinksmart_tz.py')


def tz_search(query: str, limit: int = 20) -> list:
    """按城市、国家、中英文名或「UTC+9」「东八区」找时区（系统层的 thinksmart_tz，来自 fubin0478/thinksmart-view）。"""
    if not os.path.exists(TZ_MODULE):
        return []
    import importlib.util
    mod = tz_search.mod
    if mod is None:
        spec = importlib.util.spec_from_file_location('thinksmart_tz', TZ_MODULE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tz_search.mod = mod
    return mod.search_timezones(query or '', limit)


tz_search.mod = None


def _call(action: str, payload: dict) -> dict:
    if action not in ACTIONS:
        return {'ok': False, 'error': '未知网络操作'}
    if not os.path.exists(SCRIPT):
        return {'ok': False, 'error': '系统层太旧，还没有网络助手：先在「设置 → 系统」更新'}
    cmd = [SCRIPT, action] if os.geteuid() == 0 else ['sudo', '-n', SCRIPT, action]
    try:
        r = subprocess.run(cmd, input=json.dumps(payload or {}, ensure_ascii=False), capture_output=True, text=True,
                           timeout=ACTIONS[action])
    except (OSError, subprocess.SubprocessError) as e:
        return {'ok': False, 'error': f'网络助手调用失败：{str(e)[:80]}'}
    out = (r.stdout or '').strip()
    if out:
        try:
            data = json.loads(out.splitlines()[-1])
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    err = (r.stderr or out or '网络助手没有响应').strip()
    return {'ok': False, 'error': err.splitlines()[-1][:120]}


async def call(action: str, payload: dict = None) -> dict:
    return await asyncio.get_running_loop().run_in_executor(None, _call, action, payload or {})
