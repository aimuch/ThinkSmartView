"""AirPlay 屏幕镜像（mirror.py）：UxPlay 的参数、按它的输出认出开始 / 结束投屏、H.265、跟着 AirPlay 的总开关。

Run like test_barge_in.py.
"""
import asyncio

import pytest

from thinksmart_client import mirror


class Stream:
    def __init__(self, lines):
        self.lines = [x.encode() + b'\n' for x in lines]

    async def readline(self):
        await asyncio.sleep(0)
        return self.lines.pop(0) if self.lines else b''


class Proc:
    def __init__(self, lines):
        self.stdout = Stream(lines)
        self.returncode = None


def test_command_and_mac(tmp_path):
    mid = tmp_path / 'machine-id'
    mid.write_text('abc\n')
    mac = mirror.stable_mac(str(mid))
    assert mac == mirror.stable_mac(str(mid)) and len(mac.split(':')) == 6
    assert int(mac[:2], 16) & 0x03 == 0x02                 # 本地管理的单播地址
    assert mac != mirror.stable_mac(str(tmp_path / 'none'))
    cmd = mirror.command('小麦·书房 投屏', mac)
    i = cmd.index(mirror.UXPLAY)
    assert cmd[i + 1:i + 3] == ['-n', '小麦·书房 投屏'] and '-h265' not in cmd
    assert cmd[cmd.index('-p') + 1] == str(mirror.PORT) and cmd[cmd.index('-s') + 1] == '1280x1280@60'
    assert cmd[cmd.index('-vs') + 1].startswith('waylandsink fullscreen=true') and cmd[cmd.index('-as') + 1] == 'pulsesink'
    assert mirror.command('x', mac, h265=True)[-1] == '-h265'


def test_has_libs(tmp_path):
    assert not mirror.has_libs((str(tmp_path),))
    for need in mirror.NEEDS:
        f = tmp_path / 'aarch64-linux-gnu' / need
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('')
    assert mirror.has_libs((str(tmp_path),))


@pytest.mark.asyncio
async def test_reads_start_end_audio_and_h265():
    seen, changed = [], []
    m = mirror.Mirror(lambda: changed.append(1), {'mirror': True})
    m.on_change = lambda active, audio: seen.append((active, audio))
    ended = await m._read(Proc(['Accepted IPv4 client on socket 31', 'Begin streaming to GStreamer video pipeline',
                                'Begin streaming to GStreamer audio pipeline', 'audio progress (min:sec): 0:01',
                                'raop_rtp_mirror tcp socket was closed by client']))
    assert ended is True and seen == [(True, False), (True, True)]   # 结束这一步由 _run 停掉 UxPlay 时 _set(False, False)
    m._set(False, False)
    assert seen[-1] == (False, False) and m.active is False
    # 只放声音（在隔空播放里选了「… 投屏」）：不算投屏
    seen.clear()
    assert await m._read(Proc(['raop_rtp starting audio', 'Open connections: 0'])) is False
    assert seen == [(False, True), (False, False)]
    # iOS 27：要 H.265，记下来、提示再点一次
    assert await m._read(Proc(['received type 0x01 packet with no payload, needs bit 42'])) is True
    assert m.h265 and m.saved() == {'mirror': True, 'mirror_h265': True} and 'H.265' in m.view()['note']


@pytest.mark.asyncio
async def test_follows_airplay_switch(monkeypatch):
    m = mirror.Mirror(lambda: None, {'mirror': True})
    monkeypatch.setattr(mirror.Mirror, 'installed', property(lambda self: True))
    started = []
    monkeypatch.setattr(m, 'start', lambda: started.append(m.name))
    m.apply(True, '小麦·客厅')
    assert started == ['小麦·客厅 投屏'] and m.want
    m.enabled = False
    m.apply(True, '小麦·客厅')
    await asyncio.sleep(0)
    assert started == ['小麦·客厅 投屏'] and m.task is None    # 关着：不跑
    assert not m.end_session()                                 # 没在跑：没什么可停


def test_screen_stays_on_while_mirroring(monkeypatch):
    import test_barge_in
    c = test_barge_in.make_client()
    held = []
    c.screen.video = lambda on: held.append(on)
    c.airplay = type('A', (), {'mirror': type('M', (), {'h265': False})(), 'saved': lambda self: {}})()
    c._airplay_started = lambda: held.append('yield')
    c._mirror_changed(True, False)
    c._video_hold('media', False)
    c._mirror_changed(False, False)
    assert held == [True, 'yield', True, False]                # 投屏时亮着；本机视频停了也还亮着；投屏结束才放开


@pytest.mark.asyncio
async def test_not_announced_fixes_avahi_once_a_minute(monkeypatch):
    """UxPlay 说没登记上（来自 fubin0478/thinksmart-view 的发现自恢复）：把 avahi 弄好，再重开 UxPlay；一分钟只弄一次。"""
    from thinksmart_client import airplay
    a = airplay.AirPlay.__new__(airplay.AirPlay)
    a._mdns_at, fixed = None, []

    async def mdns(on):
        fixed.append(on)
        return True
    a._mdns = mdns
    m = mirror.Mirror(lambda: None, {'mirror': True})
    m.on_mdns_lost = a._mdns_again
    lost = ['*** ERROR dnssd_register_airplay failed with error code -65537']
    assert await m._read(Proc(lost)) is True and fixed == [True]
    assert await m._read(Proc(['No DNS-SD Server found (DNSServiceRegister call returned kDNSServiceErr_Unknown)'])) is False
    monkeypatch.setattr(airplay, 'MDNS_AGAIN', 0)
    assert await m._read(Proc(lost)) is True and fixed == [True, True]
    assert await m._read(Proc(['dnssd_register_raop ok'])) is False and len(fixed) == 2
