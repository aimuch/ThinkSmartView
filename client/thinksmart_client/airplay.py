"""AirPlay 隔空播放（设计画布第 49 块）：iPhone、iPad、Mac 的隔空播放里选这台设备，歌从它放出来。

shairport-sync（Ubuntu 24.04 是 3.3.8：经典 AirPlay，MIT）由系统层的 thinksmart-airplay-install 在页面上
第一次点「安装」时从软件源装上（它自带的系统服务被关掉）。打开开关时这里自己启动它：声音输出到 stdout
（44.1 kHz 16 位立体声），换成 48 kHz 送进客户端的 AirPlay 背景声道（audio.Audio.airplay），和蓝牙音箱一样：
说话时自动压低、闹钟响时静音、回声消除认得它，放歌时照样能唤醒。歌名、哪台手机在放从它的元数据管道读。
想法来自 fubin0478/thinksmart-view（MIT）；那边用 UxPlay 投屏，这里只放声音。
"""
import asyncio
import base64
import logging
import os
import re
import shutil
import time
from pathlib import Path

import numpy as np

from . import bg
from .mirror import Mirror
from .audio import OUT_RATE

log = logging.getLogger(__name__)

INSTALLER = '/usr/local/sbin/thinksmart-airplay-install'
RATE = 44100
CHUNK = RATE // 50 * 4          # 20 ms of 16-bit stereo
RESTART_AFTER = 5               # seconds before starting shairport-sync again after it died
MDNS_AGAIN = 60       # 秒：隔这么久才再去弄一次 avahi
PLAYING_GAP = 2.0               # no sound for this long: not playing any more
NAME_MAX = 30
CONF = Path('~/.cache/thinksmart-client/airplay.conf').expanduser()
META = Path(os.environ.get('XDG_RUNTIME_DIR') or '/tmp') / 'thinksmart-airplay.meta'
ITEM = re.compile(rb'<item><type>([0-9a-f]{8})</type><code>([0-9a-f]{8})</code><length>(\d+)</length>'
                  rb'(?:\s*<data encoding="base64">\s*([^<]*)</data>)?\s*</item>')


def default_name(device_name):
    return f'小麦·{device_name}' if device_name else '小麦'


def clean_name(name):
    """AirPlay 里显示的名字：去掉引号、反斜杠和控制字符（要写进配置文件），最多 NAME_MAX 个字。"""
    name = re.sub(r'["\\\x00-\x1f]', '', str(name or '')).strip()
    return name[:NAME_MAX]


def config_text(name):
    return f'''// written by thinksmart-client (airplay.py); regenerated every start
general = {{
  name = "{clean_name(name) or '小麦'}";
  output_backend = "stdout";
  mdns_backend = "avahi";
  interpolation = "basic";
  volume_range_db = 50;
}};
sessioncontrol = {{
  session_timeout = 20;
  allow_session_interruption = "yes";
}};
metadata = {{
  enabled = "yes";
  include_cover_art = "no";
  pipe_name = "{META}";
}};
'''


def parse_items(buf):
    """元数据管道里攒的字节 → ([(type, code, bytes)], 没读完的尾巴)。"""
    items, end = [], 0
    for m in ITEM.finditer(buf):
        data = b''
        if m.group(4):
            try:
                data = base64.b64decode(m.group(4))
            except ValueError:
                data = b''
        items.append((bytes.fromhex(m.group(1).decode()).decode('latin-1'),
                      bytes.fromhex(m.group(2).decode()).decode('latin-1'), data))
        end = m.end()
    rest = buf[end:].lstrip()
    if len(rest) > 65536:      # garbage that never closes an item
        rest = b''
    return items, rest


# QQ 音乐、网易云投过来的元数据不像普通播放器（fubin0478/thinksmart-view 的 issue #4）：歌词一行一行塞在歌名里刷新，
# 「歌手」写成「歌手/歌名」或「歌名 · 歌手」，歌名里还会冒出「作词：…」「作曲：…」这种署名行
CREDIT = re.compile(r'^\s*(作词|作曲|编曲|词|曲|制作人|监制|混音|母带|录音|和声|吉他|贝斯|鼓|弦乐|钢琴|出品|发行|OP|SP|'
                    r'(滚动)?歌词(贡献者|校对)?|Lyrics?( by)?|Composed( by)?|Arranged( by)?|Producer)\s*[:：]', re.I)
LYRIC_CHANGES = 2         # 同一首歌里歌名在 LYRIC_WINDOW 秒内又变了这么多次：那是歌词
LYRIC_WINDOW = 30.0


def split_artist(artist):
    """「歌手/歌名」→ (歌手, 歌名)；「歌名 · 歌手」→ (歌手, 歌名)；拆不开 → (原样, '')。"""
    a = (artist or '').strip()
    if '/' in a and not a.startswith('/'):
        left, right = a.split('/', 1)
        if left.strip() and right.strip():
            return left.strip(), right.strip()
    for sep in (' · ', '·', ' - '):
        if sep in a:
            left, right = a.split(sep, 1)
            if left.strip() and right.strip():
                return right.strip(), left.strip()
    return a, ''


class Track:
    """把一串元数据更新整理成稳定的「歌名、歌手」和当前一行歌词。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.raw_artist = self.album = ''
        self.title = self.artist = self.lyric = ''
        self.lyric_mode = False
        self.changes = []                 # 同一首歌里歌名变的时间

    def update(self, key, text, now=None):
        now = time.monotonic() if now is None else now
        if key == 'artist':
            if text == self.raw_artist:
                return False
            self.raw_artist, self.changes, self.lyric_mode, self.lyric = text, [], False, ''
            self.artist = text
            self._from_artist()
            return True
        if key == 'album':
            if text == self.album:
                return False
            self.album = text
            return False
        # 歌名
        if CREDIT.match(text):
            return False                  # 署名行不当歌名，也不当歌词
        if not self.title:
            self.title = text
            self._from_artist()
            return True
        if text == self.title or text == self.lyric:
            return False
        self.changes = [t for t in self.changes if now - t < LYRIC_WINDOW] + [now]
        if not self.lyric_mode and len(self.changes) >= LYRIC_CHANGES:
            self.lyric_mode = True
            self._from_artist()
        if self.lyric_mode:
            self.lyric = text
        else:
            self.title = text
        return True

    def _from_artist(self):
        """「歌手」那栏写成「歌手/歌名」：拆出来的歌名和现在的对得上，或者歌名那栏已经被歌词占了，才拆
        （「周杰伦/费玉清」这种合唱的名字别拆坏）。"""
        artist, title = split_artist(self.raw_artist)
        if title and title == self.title:
            self.artist = artist
        elif title and self.lyric_mode:
            self.artist, self.title = artist, title


def to_float(pcm):
    """16 位立体声字节 → float32 (n, 2)。"""
    return np.frombuffer(pcm, dtype='<i2').reshape(-1, 2).astype(np.float32) / 32768.0


class AirPlay:
    def __init__(self, channel, publish, settings=None):
        self.channel = channel               # audio.Background
        self.publish = publish
        settings = settings if isinstance(settings, dict) else {}
        self.enabled = settings.get('enabled') is True
        self.name = clean_name(settings.get('name'))
        self.device_name = ''
        self.installed = bool(shutil.which('shairport-sync'))
        self.installing = False
        self.error = None
        self.proc = None
        self.task = None
        self.meta_task = None
        self.playing_until = 0.0
        self.now = {}                         # 'client'
        self.track = Track()                  # 歌名、歌手、歌词（整理过的）
        self.session = False                  # 手机连着（pbeg 到 pend），暂停时也算
        self.paused = False
        self.dacp = {}                        # 手机的遥控地址：'ip', 'port', 'remote'（Active-Remote）
        self.on_start = None                  # 开始放的时候（app.py：本机的歌先停下，让给手机）
        self._paused_at = 0.0
        self._resampler = None
        self.mirror = Mirror(self._changed, settings)   # 屏幕镜像（UxPlay）：跟着这里的总开关和名字走
        self.mirror.on_mdns_lost = self._mdns_again
        self._mdns_at = None

    @property
    def available(self):
        return os.path.exists(INSTALLER) or self.installed

    def shown_name(self):
        return self.name or default_name(self.device_name)

    def saved(self):
        return {'enabled': self.enabled, 'name': self.name, **self.mirror.saved()}

    def playing(self):
        return time.monotonic() < self.playing_until

    def view(self):
        playing = self.playing()
        shown = playing or self.session
        t = self.track
        return {'available': self.available, 'installed': self.installed, 'installing': self.installing,
                'enabled': self.enabled, 'name': self.shown_name(), 'custom_name': self.name,
                'default_name': default_name(self.device_name), 'playing': playing,
                'session': bool(self.session), 'paused': bool(self.session and self.paused and not playing),
                'can_control': bool(shown and self.controllable()),
                'client': shown and self.now.get('client') or '', 'title': shown and t.title or '',
                'artist': shown and t.artist or '', 'lyric': playing and t.lyric or '', 'error': self.error,
                'mirror': self.mirror.view()}

    # ---- 在设备上遥控手机（DACP，fubin0478/thinksmart-view 的 issue #4）：shairport-sync 的元数据里有手机的地址、
    #      遥控端口和 Active-Remote，往那里发 ctrl-int 命令，手机就暂停、下一首 ----

    def controllable(self):
        d = self.dacp
        return bool(d.get('ip') and d.get('port') and d.get('remote'))

    async def control(self, action):
        """action：pause、resume、playpause、next、prev、stop。发到了返回 True。"""
        cmd = {'pause': 'pause', 'resume': 'play', 'play': 'play', 'playpause': 'playpause',
               'next': 'nextitem', 'prev': 'previtem', 'stop': 'pause'}.get(action)
        if not cmd or not self.controllable():
            return False
        import aiohttp
        d = self.dacp
        host = f"[{d['ip']}]" if ':' in d['ip'] else d['ip']
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as s:
                async with s.get(f"http://{host}:{d['port']}/ctrl-int/1/{cmd}",
                                 headers={'Active-Remote': d['remote'], 'User-Agent': 'AirPlay/1.0'}) as r:
                    ok = r.status < 300
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            log.info('airplay: %s → phone failed: %s', cmd, e)
            return False
        if ok and cmd in ('pause', 'play', 'playpause'):
            # 暂停后缓冲里的声音还要放一两秒，别让界面在「已暂停」和「在放」之间闪
            self.paused = cmd == 'pause' or (cmd == 'playpause' and self.playing())
            if self.paused:
                self.playing_until, self._paused_at = 0.0, time.monotonic()
            self._changed()
        log.info('airplay: %s → phone %s', cmd, 'ok' if ok else 'refused')
        return ok

    def _changed(self):
        self.publish('airplay', self.view())

    # ---- 安装（系统层的脚本，sudo -n） ----

    async def install(self):
        if self.installed:
            return self.view()
        if not os.path.exists(INSTALLER):
            raise ValueError('这台设备的系统层还没有 AirPlay（升级系统层后再试）')
        if self.installing:
            raise ValueError('正在装')
        self.installing, self.error = True, None
        self._changed()
        try:
            proc = await asyncio.create_subprocess_exec('sudo', '-n', INSTALLER, 'install',
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                out, err = await asyncio.wait_for(proc.communicate(), 600)
            except asyncio.TimeoutError:
                proc.kill()
                raise ValueError('装了太久没装完，检查一下网络再试')
            if proc.returncode:
                lines = err.decode(errors='replace').strip().splitlines()
                raise ValueError(lines[-1][:120] if lines else '没装上')
            self.installed = bool(shutil.which('shairport-sync'))
            if not self.installed:
                raise ValueError('没装上')
            log.info('airplay: shairport-sync installed (%s)', out.decode(errors='replace').strip())
        except ValueError as e:
            self.error = str(e)
            raise
        finally:
            self.installing = False
            self._changed()
        if self.enabled:
            self.start()
        return self.view()

    async def _mdns(self, on):
        """系统层把 avahi（让 iPhone 找得到它）默认关着：AirPlay 开时开，关时关。"""
        if not os.path.exists(INSTALLER):
            return True
        try:
            proc = await asyncio.create_subprocess_exec('sudo', '-n', INSTALLER, 'on' if on else 'off',
                                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await asyncio.wait_for(proc.communicate(), 30)
        except (OSError, asyncio.TimeoutError) as e:
            log.warning('airplay: avahi %s: %s', on, e)
            return False
        if proc.returncode:
            log.warning('airplay: avahi %s: %s', on, err.decode(errors='replace').strip()[:200])
        return proc.returncode == 0

    async def _mdns_again(self):
        """UxPlay 说没登记上：把 avahi 再开好一次。一分钟最多一次，免得 avahi 真坏了时反复重启。"""
        now = time.monotonic()
        if self._mdns_at is not None and now - self._mdns_at < MDNS_AGAIN:
            return False
        self._mdns_at = now
        return await self._mdns(True)

    # ---- 开关、名字 ----

    async def set(self, enabled=None, name=None, mirror=None):
        if mirror is not None:
            if mirror and not self.mirror.installed:
                raise ValueError('先装好屏幕镜像')
            self.mirror.enabled = bool(mirror)
        restart = False
        if name is not None:
            new = clean_name(name)
            restart = new != self.name
            self.name = new
        if enabled is not None:
            if enabled and not self.installed:
                raise ValueError('先装好 AirPlay')
            restart = restart or (bool(enabled) != self.enabled)
            self.enabled = bool(enabled)
        if restart:
            await self.stop()
            if self.enabled:
                self.start()
            elif enabled is False:
                await self._mdns(False)
        self.apply_mirror()
        self._changed()
        return self.view()

    def apply_mirror(self):
        """屏幕镜像跟着 AirPlay：总开关开着、装好了、自己也开着才跑；名字是「<AirPlay 的名字> 投屏」。"""
        self.mirror.apply(self.enabled and self.installed, self.shown_name())

    async def set_device_name(self, device_name):
        """网关后台给这台设备起的名字到了（/kiosk/today）：没自己改过名字时用「小麦·<名字>」。"""
        device_name = clean_name(device_name)
        if device_name == self.device_name:
            return
        self.device_name = device_name
        if not self.name and self.proc:
            await self.stop()
            self.start()
        self.apply_mirror()
        self._changed()

    # ---- 跑 shairport-sync ----

    def start(self):
        self.apply_mirror()
        if self.task and not self.task.done():
            return
        self.task = bg.spawn(self._run(), name='airplay')

    async def stop(self):
        task, self.task = self.task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self.channel.clear()
        self.playing_until = 0.0

    async def _run(self):
        while self.enabled and self.installed:
            if not await self._mdns(True):
                self.error = '没开起 avahi，iPhone 可能找不到它'
                self._changed()
            CONF.parent.mkdir(parents=True, exist_ok=True)
            CONF.write_text(config_text(self.shown_name()), encoding='utf-8')
            self._make_fifo()
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    'shairport-sync', '-c', str(CONF), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            except OSError as e:
                self.error = f'启动不了：{e}'
                self._changed()
                return
            log.info('airplay: shairport-sync started as %r', self.shown_name())
            self.error = None
            self._resampler = None
            self.meta_task = bg.spawn(self._read_meta(), name='airplay-meta')
            errors = bg.spawn(self._read_errors(self.proc), name='airplay-log')
            try:
                await self._read_audio(self.proc)
                await self.proc.wait()
            finally:
                if self.proc.returncode is None:
                    self.proc.terminate()
                    try:
                        await asyncio.wait_for(self.proc.wait(), 3)
                    except asyncio.TimeoutError:
                        self.proc.kill()
                self.meta_task.cancel()
                errors.cancel()
                self.playing_until = 0.0
                self._changed()
            log.warning('airplay: shairport-sync exited (%s); again in %d s', self.proc.returncode, RESTART_AFTER)
            await asyncio.sleep(RESTART_AFTER)

    async def _read_audio(self, proc):
        import soxr
        try:
            while True:
                data = await proc.stdout.readexactly(CHUNK)
                if self._resampler is None:
                    self._resampler = soxr.ResampleStream(RATE, OUT_RATE, 2, dtype='float32', quality='MQ')
                out = self._resampler.resample_chunk(to_float(data))
                if len(out):
                    self.channel.push(np.ascontiguousarray(out, dtype=np.float32))
                if np.abs(out).max(initial=0.0) > 1e-4 and not self._pause_tail():
                    self._heard()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    def _heard(self):
        was = self.playing()
        self.playing_until = time.monotonic() + PLAYING_GAP
        if self.paused or not was:
            self.paused = False
            if not was and self.on_start:
                try:
                    self.on_start()
                except Exception:  # noqa: BLE001
                    log.exception('airplay on_start')
            self._changed()

    def _pause_tail(self):
        """刚在设备上点了暂停：缓冲里剩的那一两秒声音不算又开始放。"""
        return self.paused and time.monotonic() - self._paused_at < 2.5

    async def _read_errors(self, proc):
        async for line in proc.stderr:
            text = line.decode(errors='replace').strip()
            if text:
                log.info('shairport-sync: %s', text[:200])

    def _make_fifo(self):
        try:
            if META.exists() and not META.is_fifo():
                META.unlink()
            if not META.exists():
                os.mkfifo(META, 0o600)
        except OSError as e:
            log.warning('airplay metadata pipe: %s', e)

    async def _read_meta(self):
        """元数据：哪台手机（snam）、歌名（minm）、歌手（asar）；暂停、结束（pfls、pend）。"""
        loop = asyncio.get_running_loop()
        try:
            fd = os.open(META, os.O_RDONLY | os.O_NONBLOCK)
        except OSError as e:
            log.warning('airplay metadata pipe: %s', e)
            return
        ready = asyncio.Event()
        loop.add_reader(fd, ready.set)
        buf = b''
        try:
            while True:
                await ready.wait()
                ready.clear()
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:                 # the writer closed: wait for it to open again
                    await asyncio.sleep(0.5)
                    continue
                items, buf = parse_items(buf + chunk)
                if self._apply(items):
                    self._changed()
        finally:
            loop.remove_reader(fd)
            os.close(fd)

    def _apply(self, items):
        """元数据：哪台手机（snam）、歌名（minm）、歌手（asar）、专辑（asal）；开始、暂停、接着放、结束
        （pbeg、pfls、prsm、pend）；遥控手机用的地址、端口、Active-Remote（clip、dapo、acre）。"""
        changed = False
        for typ, code, data in items:
            text = data.decode('utf-8', errors='replace').strip()
            tc = (typ, code)
            if tc == ('ssnc', 'snam'):
                if self.now.get('client') != text:
                    self.now['client'] = text
                    changed = True
            elif tc in (('core', 'minm'), ('core', 'asar'), ('core', 'asal')):
                changed = self.track.update({'minm': 'title', 'asar': 'artist', 'asal': 'album'}[code], text) or changed
            elif tc == ('ssnc', 'clip'):
                self.dacp['ip'] = text
            elif tc == ('ssnc', 'dapo'):
                self.dacp['port'] = text if text.isdigit() else ''
            elif tc == ('ssnc', 'acre'):
                self.dacp['remote'] = text
                changed = True
            elif tc == ('ssnc', 'pbeg'):
                self.now = {'client': self.now.get('client', '')}
                self.track.reset()
                self.session, self.paused = True, False
                changed = True
            elif tc == ('ssnc', 'pfls'):      # 手机暂停（换歌、拖进度也会来一次，接着有声音就又算在放）
                if not self.paused:
                    self.paused = True
                    changed = True
            elif tc == ('ssnc', 'prsm'):
                if self.paused:
                    self.paused = False
                    changed = True
            elif tc == ('ssnc', 'pend'):
                self.now, self.dacp = {}, {}
                self.track.reset()
                self.session = self.paused = False
                changed = True
        return changed
