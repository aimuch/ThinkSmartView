"""设置 → 系统 → 后台服务（想法来自 fubin0478/thinksmart-view 的插件中心）：这台设备上每个后台服务开没开、占多少内存。
屏幕那一项加上浏览器页面进程（它们在用户会话里，不算在 thinksmart-kiosk 服务头上）。只读：开关在各自的设置里。"""
import os
import subprocess

UNITS = (   # (服务, system/user, 名字, 说明)
    ('thinksmart-client', 'system', '语音客户端', '唤醒、对话、页面、闹钟、工具箱'),
    ('thinksmart-kiosk', 'system', '屏幕', 'Weston 和浏览器（含页面进程）'),
    ('pipewire', 'user', '声音', 'PipeWire'),
    ('wireplumber', 'user', '声音设备管理', 'WirePlumber'),
    ('thinksmart-mic', 'user', '麦克风', '数字麦克风到 PipeWire'),
    ('filter-chain', 'user', '回声消除', 'PipeWire 滤波链'),
    ('idle-blanker', 'user', '熄屏', '没人用时调暗、关背光'),
    ('vcnl4200-proximity-daemon', 'user', '走近亮屏', '接近和光线传感器'),
    ('screen-wake', 'system', '碰一下亮屏', '触摸和晃动'),
    ('thinksmart-camera', 'system', '摄像头', '拍照问、学习陪伴、视频对讲'),
    ('bluetooth', 'system', '蓝牙', '蓝牙音箱、智能中枢节点'),
    ('shairport-sync', 'system', 'AirPlay', '隔空播放'),
    ('xiaozhi-hub-tunnel', 'system', '到网关的隧道', 'SSH 端口转发'),
    ('thinksmart-usb-net', 'system', 'USB 网络', 'USB 线直连电脑'),
    ('thinksmart-gpu-watchdog', 'system', '屏幕守护', 'GPU 出错时重开浏览器'),
)


def _show(kind, unit):
    cmd = ['systemctl'] + (['--user'] if kind == 'user' else []) + ['show', '-p', 'ActiveState', '-p', 'MemoryCurrent',
                                                                    '-p', 'LoadState', unit + '.service']
    env = dict(os.environ, XDG_RUNTIME_DIR=os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=4, env=env).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict(line.split('=', 1) for line in out.splitlines() if '=' in line)


def _rss(names):
    """这些名字的进程加起来的 RSS（字节）。"""
    total = 0
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            with open(f'/proc/{pid}/comm') as f:
                comm = f.read().strip()
            if comm not in names:
                continue
            with open(f'/proc/{pid}/status') as f:
                for line in f:
                    if line.startswith('VmRSS:'):
                        total += int(line.split()[1]) * 1024
                        break
        except (OSError, ValueError):
            continue
    return total


def view():
    items, total = [], 0
    for unit, kind, name, desc in UNITS:
        p = _show(kind, unit)
        if p.get('LoadState') in (None, 'not-found') and unit != 'shairport-sync':
            continue
        if p.get('LoadState') in (None, 'not-found'):
            p = {'ActiveState': 'inactive'}
        mem = int(p['MemoryCurrent']) if (p.get('MemoryCurrent') or '').isdigit() else 0
        if unit == 'thinksmart-kiosk':
            mem += _rss({'WebKitWebProces', 'WebKitNetworkPr', 'weston'})
        on = p.get('ActiveState') == 'active'
        total += mem if on else 0
        item = {'unit': unit, 'name': name, 'desc': desc, 'on': on, 'mem': mem if on else 0}
        if unit == 'thinksmart-camera':
            item['note'] = '用时才开'           # 客户端要画面时开、用完一分钟关（camera.py）
        if unit == 'shairport-sync':
            item['ctl'] = 'airplay'             # 这一页直接开关（同「网络 → AirPlay」）
        items.append(item)
    try:
        with open('/proc/meminfo') as f:
            info = {line.split(':')[0]: int(line.split()[1]) * 1024 for line in f}
        ram = {'total': info.get('MemTotal', 0), 'available': info.get('MemAvailable', 0)}
    except OSError:
        ram = {}
    return {'ok': True, 'items': items, 'total': total, 'ram': ram}
