"""AirPlay 屏幕镜像：iPhone、iPad、Mac 的「屏幕镜像」里选这台设备，画面和声音放到它上面。

UxPlay（FDH2/UxPlay 1.73.7，GPL-3.0，系统层 airplay/uxplay，装到 /usr/local/bin/uxplay）收 AirPlay 2 的画面：
画面经 GStreamer 软解后用 waylandsink 全屏盖在页面上（Weston 的 kiosk-shell 把新窗口放在最上面，设备横竖
由 Weston 转），声音经 pulsesink 直接进 PipeWire。听歌照旧走 shairport-sync（airplay.py：说话压低、回声
消除、闹钟静音都管得到），所以这里在 iPhone 上叫「<名字> 投屏」，和听歌那一项分开。
它要的几个软件包（waylandsink、libplist、avahi 兼容库、pulsesink，约 300 MB）第一次打开时由系统层的
thinksmart-airplay-install mirror-install 从 Ubuntu 软件源装。
参数和从 UxPlay 输出里认「开始 / 结束投屏」的那几句来自 fubin0478/thinksmart-view 的
device/system/bin/thinksmart-airplay.py（GPL-3.0）：投屏一结束就停掉 UxPlay 再开，画面窗口马上关掉；
iOS 27 起有的 iPhone 要接收端声明 H.265（UxPlay 的 -h265）才发画面，看到那句提示就记下来、换 -h265 重开。
"""
import asyncio
import glob
import hashlib
import logging
import os
import re
import shutil
from pathlib import Path

from . import bg

log = logging.getLogger(__name__)

UXPLAY = '/usr/local/bin/uxplay'
INSTALLER = '/usr/local/sbin/thinksmart-airplay-install'
PORT = 7100                    # UxPlay 的端口从这里起（shairport-sync 用 5000、6001…）
RESTART_AFTER = 1.0            # 投屏结束停掉以后，隔这么久再开（让手机那边先断干净）
CRASH_WAIT = 5.0               # 自己退出的：隔这么久再开
# 缺了就跑不起来的：waylandsink、h264parse（plugins-bad）、pulsesink、libplist、avahi 的 dns_sd 兼容库
NEEDS = ('gstreamer-1.0/libgstwaylandsink.so', 'gstreamer-1.0/libgstvideoparsersbad.so', 'gstreamer-1.0/libgstpulseaudio.so',
         'libplist-2.0.so.4', 'libdns_sd.so.1')
MIRROR_ON = ('raop_rtp_mirror starting mirroring', 'Begin streaming to GStreamer video pipeline')
MIRROR_OFF = ('raop_rtp_mirror tcp socket was closed', 'raop_rtp_mirror tcp socket is closed', 'raop_rtp_mirror exiting TCP thread',
              'raop_rtp_mirror->running is no longer true', 'End streaming to GStreamer video pipeline', 'ntp timeout',
              'Resetting', 'Open connections: 0', 'lost connection with client', 'xdg_wm_base',
              'Error communicating with wayland')
AUDIO_ON = ('raop_rtp starting audio', 'Begin streaming to GStreamer audio pipeline')
AUDIO_OFF = ('End streaming to GStreamer audio pipeline', 'ntp timeout', 'Resetting', 'Open connections: 0',
             'lost connection with client')
# 没登记上：iPhone 的「屏幕镜像」里看不到它（avahi 没开、被关了发布；来自 fubin0478/thinksmart-view 的发现自恢复）
MDNS_LOST = re.compile(r'dnssd_register_\w+.*(?:fail|error)|No DNS-SD Server found', re.I)
H265_HINTS = ('SupportsScreenMultiCodec', 'received type 0x01 packet with no payload')


def has_libs(roots=('/usr/lib', '/lib')):
    """UxPlay 要的软件包装了没有（按文件找，不跑 dpkg）。"""
    for need in NEEDS:
        if not any(glob.glob(f'{r}/*/{need}') or os.path.exists(f'{r}/{need}') for r in roots):
            return False
    return True


def stable_mac(machine_id_path='/etc/machine-id'):
    """从 machine-id 算一个固定的「网卡地址」：AirPlay 的设备号不变，手机才记得住它（上游的算法）。"""
    try:
        seed = Path(machine_id_path).read_text(encoding='utf-8').strip() or 'thinksmart-view'
    except OSError:
        seed = 'thinksmart-view'
    d = hashlib.sha256(f'thinksmart-airplay:{seed}'.encode()).digest()
    return ':'.join(f'{b:02x}' for b in [(d[0] & 0xFE) | 0x02, *d[1:6]])


def command(name, mac, h265=False):
    """UxPlay 的参数（照上游在这块屏上调好的：软解 4 线程、不先转换颜色直接给 waylandsink、30 帧）。"""
    threads = 'thread-type=frame max-threads=4' if h265 else 'thread-type=slice max-threads=4'
    cmd = [UXPLAY, '-n', name, '-nh', '-m', mac, '-p', str(PORT),
           '-s', '1280x1280@60', '-fps', '30', '-vsync', '40',
           '-vp', 'h264parse config-interval=-1',
           '-vd', f'avdec_h264 {threads} output-corrupt=false discard-corrupted-frames=true qos=false',
           '-vc', 'queue max-size-buffers=6 max-size-bytes=0 max-size-time=0 ! '
                  'capssetter join=true replace=false caps=video/x-raw,pixel-aspect-ratio=1/1',
           '-vs', 'waylandsink fullscreen=true ts-offset=40000000 max-lateness=-1 qos=false enable-last-sample=false',
           '-as', 'pulsesink', '-taper', '-nohold', '-nofreeze', '-reset', '9']
    if h265:
        cmd.append('-h265')
    stdbuf = shutil.which('stdbuf')        # 一行一行地吐（管道里默认攒满一块才给）
    return ([stdbuf, '-oL', '-eL'] if stdbuf else []) + cmd


class Mirror:
    """开着时一直跑一个 UxPlay；投屏开始、结束告诉 on_change(active, audio)。"""

    def __init__(self, changed, settings=None):
        self.changed = changed                 # 状态变了（airplay.py 发 airplay 事件）
        s = settings if isinstance(settings, dict) else {}
        self.enabled = s.get('mirror') is True
        self.h265 = s.get('mirror_h265') is True   # iOS 27 起有的 iPhone 要 H.265：看到提示后记住
        self.installing = False
        self.error = None
        self.note = ''                         # 提示（换了 H.265 要再点一次）
        self.active = False                    # 正在投屏（画面）
        self.audio = False                     # 经它放声音（在 iPhone 的隔空播放里选了「… 投屏」那一项）
        self.on_mdns_lost = None               # airplay.py：UxPlay 没能让 iPhone 找到它时，去把 avahi 弄好（返回弄没弄过）
        self.on_change = None                  # app.py：亮屏并保持、本机的歌先停
        self.name = ''
        self.proc = None
        self.task = None
        self.want = False                      # AirPlay 总开关开着（airplay.py 管）

    @property
    def available(self):
        return os.path.exists(UXPLAY) and os.path.exists(INSTALLER)

    @property
    def installed(self):
        return self.available and has_libs()

    def saved(self):
        return {'mirror': self.enabled, 'mirror_h265': self.h265}

    def view(self):
        return {'available': self.available, 'installed': self.installed, 'installing': self.installing,
                'enabled': self.enabled, 'active': self.active, 'name': self.name, 'error': self.error, 'note': self.note}

    async def install(self):
        if self.installed:
            return
        if not self.available:
            raise ValueError('这台设备的系统层还没有屏幕镜像（升级系统层后再试）')
        if self.installing:
            raise ValueError('正在装')
        self.installing, self.error = True, None
        self.changed()
        try:
            proc = await asyncio.create_subprocess_exec('sudo', '-n', INSTALLER, 'mirror-install',
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                _, err = await asyncio.wait_for(proc.communicate(), 1200)
            except asyncio.TimeoutError:
                proc.kill()
                raise ValueError('装了太久没装完，检查一下网络再试')
            if proc.returncode or not has_libs():
                lines = err.decode(errors='replace').strip().splitlines()
                raise ValueError(lines[-1][:120] if lines and proc.returncode else '没装上')
            log.info('mirror: packages installed')
        except ValueError as e:
            self.error = str(e)
            raise
        finally:
            self.installing = False
            self.changed()

    # ---- 跑 UxPlay ----

    def apply(self, want, name):
        """AirPlay 总开关和名字（airplay.py 调）：该跑就跑，名字变了重开。"""
        name = f'{name} 投屏'
        restart = name != self.name and self.proc is not None
        self.want, self.name = want, name
        if not (want and self.enabled and self.installed):
            bg.spawn(self.stop(), name='mirror-stop')
        elif restart:
            bg.spawn(self.restart(), name='mirror-restart')
        else:
            self.start()

    def start(self):
        if self.task and not self.task.done():
            return
        self.task = bg.spawn(self._run(), name='mirror')

    async def stop(self):
        task, self.task = self.task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._set(False, False)

    async def restart(self):
        await self.stop()
        if self.want and self.enabled and self.installed:
            self.start()

    def end_session(self):
        """「停止投屏」：停掉 UxPlay（手机那边断开），一秒后再开着等下一次。"""
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            return True
        return False

    async def _run(self):
        env = {**os.environ, 'WAYLAND_DISPLAY': os.environ.get('WAYLAND_DISPLAY') or 'wayland-1'}
        env.pop('LD_PRELOAD', None)
        try:
            while self.want and self.enabled and self.installed:
                cmd = command(self.name, stable_mac(), self.h265)
                log.info('mirror: starting UxPlay as「%s」%s', self.name, ' (H.265)' if self.h265 else '')
                try:
                    self.proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                                     stderr=asyncio.subprocess.STDOUT, env=env)
                except OSError as e:
                    self.error = f'UxPlay 起不来：{e}'
                    self.changed()
                    return
                self.error = None
                ended = await self._read(self.proc)
                await self._kill()
                self._set(False, False)
                await asyncio.sleep(RESTART_AFTER if ended else CRASH_WAIT)
        finally:
            await self._kill()

    async def _kill(self):
        p, self.proc = self.proc, None
        if p and p.returncode is None:
            p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 3)
            except asyncio.TimeoutError:
                p.kill()
                await p.wait()

    async def _read(self, proc):
        """读 UxPlay 的输出到它退出或这一次投屏结束；结束了（要马上关窗口）返回 True。"""
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                return False
            line = raw.decode(errors='replace').strip()
            if not line or line.startswith('audio progress'):
                continue
            if MDNS_LOST.search(line):
                log.warning('mirror: not announced (%s)', line[:120])
                if self.on_mdns_lost and await self.on_mdns_lost():
                    return True               # avahi 重新开好了：UxPlay 重开一次才会再登记
            if not self.h265 and any(h in line for h in H265_HINTS):
                self.h265 = True              # 记进设置（airplay.py 存）；换 -h265 重开，手机上再点一次屏幕镜像
                log.info('mirror: the phone wants H.265, restarting with -h265')
                self.note = '这台手机要用 H.265：已经换好，请在手机上再点一次「屏幕镜像」'
                self.changed()
                return True
            if any(m in line for m in MIRROR_ON):
                self.note = ''
                self._set(True, self.audio)
            elif self.active and any(m in line for m in MIRROR_OFF):
                log.info('mirror: ended (%s)', line[:80])
                return True                   # 停掉再开：画面窗口马上关
            if any(m in line for m in AUDIO_ON):
                self._set(self.active, True)
            elif self.audio and any(m in line for m in AUDIO_OFF):
                self._set(self.active, False)
            if 'error' in line.lower() or 'fail' in line.lower():
                log.info('uxplay: %s', line[:200])

    def _set(self, active, audio):
        if (active, audio) == (self.active, self.audio):
            return
        if active != self.active:
            log.info('mirror: %s', 'mirroring' if active else 'stopped')
        self.active, self.audio = active, audio
        if self.on_change:
            try:
                self.on_change(active, audio)
            except Exception:
                log.exception('mirror: on_change')
        self.changed()
