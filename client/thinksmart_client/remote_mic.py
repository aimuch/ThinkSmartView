"""遥控器无线麦：小米蓝牙遥控器、Chromecast 遥控器的语音键当小麦的麦克风，别的键放歌、翻页、调音量。
来自 fubin0478/thinksmart-view 的「无线麦」（GPL-3.0），按这里的对话流程和页面改写。

声音走的路：遥控器 → bt_helper.py（remote_ble.py 解码成 16 kHz PCM）→ 这里 → Opus → 网关，和按住说话是同一种听法
（listen mode="manual"）。录音期间屏幕自己的麦克风不上传、不听唤醒词；遥控器没给够声音就当没按，绝不改用屏幕的麦克风。

一台屏配一个遥控器。绑定的地址、每种遥控器的按键安排和开关存在 config.json 旁边的 remote-mic.json。默认关。
"""
import asyncio
import base64
import json
import logging
import math
import os
import pathlib
import re
import tempfile
import time

import numpy as np

from . import bg, mcp
from .opus import Encoder

log = logging.getLogger(__name__)

ADDRESS = re.compile(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}')
MODELS = {'rc003': '小米蓝牙遥控器 2 Pro', 'rc001': '小米蓝牙遥控器 2', 'chromecast': 'Chromecast 遥控器'}
KEY_NAMES = {'voice': '语音', 'power': '电源', 'tv': '电视', 'ok': '确定', 'up': '上', 'down': '下', 'left': '左',
             'right': '右', 'home': '主页', 'back': '返回', 'menu': '菜单', 'vol_up': '音量 +', 'vol_down': '音量 −',
             'youtube': 'YouTube', 'netflix': 'Netflix', 'source': '输入源', 'mute': '静音', 'play': '播放'}
ACTIONS = {'talk': '按住说话', 'play': '播放 / 暂停', 'prev': '上一首', 'next': '下一首', 'rewind': '后退 10 秒',
           'forward': '前进 10 秒', 'louder': '音量加', 'quieter': '音量减', 'mute': '静音 / 恢复', 'screen': '亮屏 / 息屏',
           'end': '结束对话', 'home': '回首页', 'close': '关掉当前页面', 'settings': '打开设置', 'smart': '打开家居',
           'weather': '打开天气', 'album': '打开相册', 'tools': '打开工具箱', 'tutor': '打开讲题', 'none': '不用'}
PAGES = ('home', 'close', 'settings', 'smart', 'weather', 'album', 'tools', 'tutor')   # 和 mcp.PAGES 的名字一样
DEFAULTS = {'voice': 'talk', 'power': 'screen', 'tv': 'smart', 'ok': 'play', 'up': 'prev', 'down': 'next',
            'left': 'rewind', 'right': 'forward', 'home': 'home', 'back': 'close', 'menu': 'tools',
            'vol_up': 'louder', 'vol_down': 'quieter'}
GOOGLE_DEFAULTS = {**{k: v for k, v in DEFAULTS.items() if k not in ('menu', 'tv')},
                   'youtube': 'smart', 'netflix': 'album', 'source': 'settings', 'mute': 'mute'}
STEP = 5              # 音量键一下
SEEK = 10             # 左右键跳几秒
LONG, DOUBLE = .58, .29   # 按住多久算长按；松开后等多久看有没有第二下
LEARN = 15            # 「试按键」等几秒
MAX_SPEECH = 30       # 一句最多录几秒
MIN_SPEECH = 3200     # 字节：不到 0.1 秒的声音当没说
QUIET = 2.6           # 秒：遥控器这么久没送来声音就算断了
FRAME = 640           # 字节：20 ms 一包


def defaults(model):
    return GOOGLE_DEFAULTS if model == 'chromecast' else DEFAULTS


def _valid_key(key):
    m = re.fullmatch(r'key_([1-9][0-9]{0,2})', key) if isinstance(key, str) else None
    return bool(isinstance(key, str) and key in KEY_NAMES or m and int(m.group(1)) <= 767)


def _mapping(values, model, extra=False):
    """{按键: 做什么}；extra 是双击、长按那两份（没有默认，语音键不能设）。"""
    if not isinstance(values, dict) or len(values) > 32:
        raise ValueError('按键设置不对')
    base = defaults(model)
    for key, action in values.items():
        if not _valid_key(key) or action not in ACTIONS or (key in KEY_NAMES and key not in base and key != 'play'):
            raise ValueError('没有这个按键或操作')
        if action == 'talk' and (extra or key != 'voice') or extra and key == 'voice':
            raise ValueError('只有语音键能按住说话')
    out = dict(values) if extra else {**base, **values}
    if len(out) > 32:
        raise ValueError('按键太多了')
    return out


def profile(model, values):
    """一种遥控器的安排：{'mode': hold 按住说 / toggle 按一下开始再按结束, 'keys', 'double', 'long'}。"""
    mode = values.get('mode', 'hold')
    if mode != 'hold' and not (model == 'chromecast' and mode == 'toggle'):
        raise ValueError('这种遥控器只能按住说')
    keys = _mapping(values.get('keys', {}), model)
    out = {'mode': mode, 'keys': keys}
    for gesture in ('double', 'long'):
        actions = _mapping(values.get(gesture, {}), model, extra=True)
        if not actions.keys() <= keys.keys():
            raise ValueError('先给这个键设好单击')
        out[gesture] = {k: v for k, v in actions.items() if v != 'none'}
    return out


def load(path):
    """→ {'enabled', 'address', 'model', 'profiles'}；文件没有或坏了就用默认，坏了的那种遥控器单独退回默认。"""
    out = {'enabled': False, 'address': '', 'model': 'rc003', 'profiles': {m: profile(m, {}) for m in MODELS}}
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    out['enabled'] = data.get('enabled') is True
    if isinstance(data.get('address'), str) and ADDRESS.fullmatch(data['address']):
        out['address'] = data['address']
    if data.get('model') in MODELS:
        out['model'] = data['model']
    saved = data.get('profiles') if isinstance(data.get('profiles'), dict) else {}
    for m in MODELS:
        try:
            out['profiles'][m] = profile(m, saved.get(m) or {})
        except (ValueError, AttributeError, TypeError) as e:
            log.warning('remote: %s settings reset: %s', m, e)
    return out


def save(path, data):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.remote-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)


class RemoteMic:
    def __init__(self, client, path):
        self.client, self.path = client, path
        st = load(path)
        self.enabled, self.address, self.model, self.profiles = st['enabled'], st['address'], st['model'], st['profiles']
        self.epoch = 0            # 每次重新配置加一：旧配置的回音不认
        self.status = {}          # 助手进程报的：连没连上、能不能用、电量、搜到的
        self.error = self.last_key = ''
        self.sequence = 0         # 按过几下（页面「试按键」看它变没变）
        self.learning = 0.0       # 「试按键」到几时（monotonic）：这期间按键只显示、不做事
        self.session = None       # 正在说的这一句（Press）
        self.held, self.taps, self.repeats = {}, {}, {}
        self.unmute = None        # 静音前的音量
        self.lock = asyncio.Lock()

    @property
    def capturing(self):
        """遥控器正在录音：屏幕的麦克风让开（app._on_block、_sender 在别的线程里也看它）。"""
        return self.session is not None

    @property
    def keys(self):
        return self.profiles[self.model]['keys']

    # ---- 页面 ----

    def view(self):
        st, bt = self.status, self.client.bt
        return {'enabled': self.enabled, 'bt_on': bt.enabled, 'available': bool(bt.state.get('available')),
                'paired': bool(self.address), 'model': self.model, 'models': MODELS, 'labels': KEY_NAMES, 'actions': ACTIONS,
                'profile': self.profiles[self.model], 'defaults': defaults(self.model),
                'connected': bool(st.get('connected')), 'ready': bool(st.get('ready')), 'battery': st.get('battery'),
                'scanning': bool(st.get('scanning')), 'pairing': bool(st.get('pairing')), 'found': st.get('candidates') or [],
                'recording': self.capturing, 'key': self.last_key, 'sequence': self.sequence,
                'learning': max(0, math.ceil(self.learning - time.monotonic())),
                'error': self.error or st.get('error') or ''}

    def _changed(self):
        self.client.events.publish('remote', self.view())

    def _tell(self, text):
        self.error = text
        self.client.events.publish('toast', {'kind': 'info', 'text': text})
        self._changed()

    def _save(self, **over):
        now = {'enabled': self.enabled, 'address': self.address, 'model': self.model, 'profiles': self.profiles}
        save(self.path, {**now, **over})

    # ---- 助手进程 ----

    async def send(self, action, **values):
        return await self.client.bt._send({'cmd': 'remote', 'action': action, 'epoch': self.epoch, **values})

    async def configure(self):
        """告诉助手进程：开没开、绑的是哪一个（开机、开关、重连时）。"""
        self.epoch += 1
        self.offline()
        return await self.send('configure', enabled=self.enabled, address=self.address, model=self.model)

    def offline(self):
        self._forget_keys()
        self.learning = 0.0
        self.status, self.error = {}, ''
        if self.session:
            self.session.cancel()
        self._changed()

    def _forget_keys(self):
        for _, timer, _ in self.held.values():
            if timer:
                timer.cancel()
        for timer in self.taps.values():
            timer.cancel()
        self.held.clear()
        self.taps.clear()
        self.repeats.clear()

    async def control(self, action, on=None, id=None, profile_=None):
        """设置页的按钮。做不了时抛 ValueError（一句能直接给用户看的话）。"""
        async with self.lock:
            if self.capturing:
                raise ValueError('正在录音，说完再改')
            if action == 'enable':
                if bool(on) != self.enabled:
                    self._save(enabled=bool(on))
                    self.enabled = bool(on)
                    if self.enabled and self.address and not self.client.bt.enabled:
                        await self.client.bluetooth(enabled=True)
                    await self.configure()
            elif not self.enabled:
                raise ValueError('先打开遥控器无线麦')
            elif action == 'save':
                updated = profile(self.model, {**self.profiles[self.model], **(profile_ or {})})
                profiles = {**self.profiles, self.model: updated}
                self._save(profiles=profiles)
                self.profiles = profiles
                self._forget_keys()
            elif action == 'learn':
                if not self.status.get('ready'):
                    raise ValueError('遥控器还没连上，按一下它的任意键')
                self._forget_keys()
                self.last_key = ''
                self.learning = time.monotonic() + LEARN if on is not False else 0.0
            elif action == 'scan':
                if self.address:
                    raise ValueError('已经绑了一个，先解除绑定')
                if self.client.bt.state.get('window'):
                    raise ValueError('正在等手机配对，先停掉')
                if not self.client.bt.enabled and not await self.client.bluetooth(enabled=True):
                    raise ValueError('蓝牙打不开')
                await self._command('scan')
            elif action == 'pair':
                if id not in [c['id'] for c in self.status.get('candidates') or []]:
                    raise ValueError('搜到的已经过期了，再搜一次')
                await self._command('pair', id=id)
            elif action in ('cancel', 'forget'):
                await self._command(action)
            else:
                raise ValueError('没有这个操作')
        self._changed()
        return self.view()

    async def _command(self, action, **values):
        self.error = ''
        if not await self.send(action, **values):
            raise ValueError('蓝牙没有响应')

    def receive(self, msg):
        """助手进程来的一条（bt.py 读到就给这里）。"""
        if not self.enabled or msg.get('epoch') != self.epoch:
            return
        event = msg.get('event')
        if event == 'status':
            self.status = msg['state']
            if not self.status.get('ready'):
                self._forget_keys()
                self.learning = 0.0
                if self.session:
                    self.session.cancel()
            self._changed()
        elif event == 'bound':
            self._bound(msg.get('address') or '', msg.get('model'))
        elif event == 'error':
            self.error = str(msg.get('error') or '蓝牙操作失败')
            if self.session:
                self.session.cancel()
            self._changed()
        elif not self.address or not self.status.get('ready'):
            return
        elif event == 'lost':
            self._forget_keys()
        elif event == 'key':
            self._key(msg['key'], msg['serial'], bool(msg.get('repeat')))
        elif event == 'release':
            if self.repeats.get(msg.get('key')) == msg['serial']:
                self.repeats.pop(msg['key'], None)
            if time.monotonic() >= self.learning:
                self._gesture(msg.get('key'), msg['serial'], False)
        elif self.session and msg.get('serial') == self.session.serial:
            if event == 'toggle_ready':
                if self.session.valid() and not self.session.ended:
                    self.client.events.publish('toast', {'kind': 'info', 'text': '在听了，再按一下语音键结束'})
            elif event == 'audio':
                self.session.feed(base64.b64decode(msg['pcm'], validate=True))
            elif event == 'end':
                self.session.feed(None) if msg.get('submit') else self.session.cancel()

    def _bound(self, address, model):
        if address and not ADDRESS.fullmatch(address):
            return
        self._forget_keys()
        self.address, self.last_key = address, ''
        if address:
            self.model = model if model in MODELS else 'rc003'
        try:
            self._save()
        except OSError as e:
            log.warning('remote: cannot save the binding: %s', e)
            self.error = '绑定没存下来，重启后要重新配对'
        log.info('remote: %s', f'bound {self.model}' if address else 'unbound')
        self._changed()

    # ---- 按键 ----

    def _key(self, key, serial, repeat):
        if not _valid_key(key):
            return
        if not repeat:
            self.repeats.pop(key, None)
            self.last_key, self.sequence, self.error = key, self.sequence + 1, ''
            self._changed()
        if time.monotonic() >= self.learning and (repeat or not self._gesture(key, serial, True)):
            self._dispatch(key, self.keys.get(key, 'none'), serial, repeat)
        # Chromecast 的语音键一按就自己开始送声音：没接这一下就叫它停
        if self.model == 'chromecast' and key == 'voice' and not repeat and (not self.session or self.session.serial != serial):
            bg.spawn(self.send('close', serial=serial), name='remote-close')

    def _gesture(self, key, serial, down):
        """设了双击、长按的键：按下、松开凑成单击 / 双击 / 长按。返回 True 表示这一下由这里管。"""
        cfg = self.profiles[self.model]
        double, long = cfg['double'].get(key), cfg['long'].get(key)
        if not double and not long:
            return False
        loop = asyncio.get_running_loop()
        if down:
            before = self.held.pop(key, None)
            if before and before[1]:
                before[1].cancel()
            tap = self.taps.pop(key, None)
            if tap:
                tap.cancel()

            def fire():
                self.held.pop(key, None)
                self._dispatch(key, long, serial)
            self.held[key] = (serial, loop.call_later(LONG, fire) if long else None, bool(tap))
        elif self.held.get(key, (None,))[0] == serial:
            _, timer, second = self.held.pop(key)
            if timer:
                timer.cancel()
            if second and double:
                self._dispatch(key, double, serial)
            elif double:
                def single():
                    self.taps.pop(key, None)
                    self._dispatch(key, self.keys.get(key, 'none'), serial)
                self.taps[key] = loop.call_later(DOUBLE, single)
            else:
                self._dispatch(key, self.keys.get(key, 'none'), serial)
        return True

    def mic_allowed(self):
        """机身的麦克风开关关着、视频通话、正在录新唤醒词时不录。"""
        c = self.client
        return bool(getattr(c.keys, 'mic_on', False)) and not self._in_call() and getattr(c, 'wake_rec', None) is None

    def _in_call(self):
        ic = getattr(self.client, 'intercom', None)
        return bool(ic is not None and ic.active)

    def _dispatch(self, key, action, serial, repeat=False):
        if not self.enabled or not self.status.get('ready') or time.monotonic() < self.learning:
            return
        if repeat:                                  # 按住连发：只有音量键
            if self.repeats.get(key) != serial:
                return
        elif action in ('louder', 'quieter'):
            self.repeats[key] = serial
        if action == 'talk':
            if key != 'voice' or self.capturing or self.client.ptt_held:
                return
            if not self.mic_allowed():
                self._tell('通话时不能用遥控器说话' if self._in_call() else '麦克风已关，拨开机身侧面的开关就能说话')
                return
            self.session = Press(self, serial)
            self.session.task = bg.spawn(self.session.run(), name='remote-talk')
            self._changed()
        elif action != 'none':
            bg.spawn(self.perform(action, self.epoch), name='remote-key')

    async def perform(self, action, epoch):
        c = self.client
        try:
            if epoch != self.epoch or not self.enabled:
                return
            if action in ('louder', 'quieter'):
                await c.volume_step(STEP if action == 'louder' else -STEP)
            elif self._in_call():
                self._tell('通话时遥控器只能调音量')
            elif action == 'mute':
                await self._mute()
            elif action == 'end':
                if self.session:
                    self.session.cancel()
                elif c.state != 'idle' or c.hub.connected:
                    await c.end()
            elif action == 'screen':
                c.screen.poke() if getattr(c, 'dark', False) else c.screen.black()
            elif action in PAGES:
                c.open_page(action)
            elif action in ('rewind', 'forward'):
                if not await c._media_player().music_seek(SEEK if action == 'forward' else -SEEK):
                    self._tell('现在没在放歌')
            else:
                await self._music(action)
        except Exception:
            log.exception('remote: %s failed', action)
            self._tell('这个键没办成')

    async def _music(self, action):
        c = self.client
        if action == 'play':
            now = c._media_player().now or {}
            playing = bool(now) and not now.get('paused')
            if not now and c.airplay and c.airplay.view().get('can_control'):
                playing = c.airplay.view().get('playing') is not False
            action = 'pause' if playing else 'resume'
        r = await c.music_control(action)
        if r.get('pass'):
            self._tell('现在没在放歌')

    async def _mute(self):
        c = self.client
        async with c.volume_lock:
            volume = c.held_volume if c.held_volume is not None else await mcp.get_volume()
            if volume is None or c.ring:
                return
            if volume > 0:
                self.unmute = volume
            volume = await c._apply_volume(0 if volume > 0 else self.unmute or 50)
        c.events.publish('volume', {'volume': volume, 'source': 'key'})


class Press:
    """按着语音键说的一句：先攒着声音，等连上网关、开始听了再一起送过去。"""

    def __init__(self, plugin, serial):
        self.plugin, self.serial, self.epoch = plugin, serial, plugin.epoch
        self.queue = asyncio.Queue(maxsize=240)
        self.cancelled = self.ended = False
        self.started = time.monotonic()
        self.ticket = None        # client.listening 的号：别的事开始听、打断以后这一句就不算了
        self.ws = None
        self.bytes = 0
        self.task = None

    def feed(self, pcm):
        """一段 PCM（16 kHz 单声道 s16le）；None：说完了。"""
        if self.ended or self.cancelled:
            return
        if pcm is None:
            self.ended = True
        elif not pcm or len(pcm) % 2 or len(pcm) > 4096 or not self.plugin.mic_allowed():
            self.cancel()
            return
        else:
            self.bytes += len(pcm)
            if self.bytes > 32000 * MAX_SPEECH:
                self.plugin._tell(f'一次最多说 {MAX_SPEECH} 秒，分两次说吧')
                self.cancel()
                return
        try:
            self.queue.put_nowait(pcm)
        except asyncio.QueueFull:        # 网关太久没连上
            self.cancel()

    def cancel(self):
        self.cancelled = True
        if self.queue.empty():
            self.queue.put_nowait(None)      # 叫醒等着的 run()

    def valid(self):
        p = self.plugin
        return (not self.cancelled and p.enabled and self.epoch == p.epoch and p.mic_allowed()
                and time.monotonic() - self.started < MAX_SPEECH + 3)

    def _listening(self):
        """网关还在听的是这一句，连接也没换过。"""
        c = self.plugin.client
        return (self.ticket is not None and self.ticket == c.listening.generation and c.uploading
                and c.listen_mode == 'manual' and c.hub.connected and c.hub.ws is self.ws)

    async def _open(self):
        """和 Client.ptt_start 一样开始听，只有一处不同：连接期间松了键不会改用屏幕的麦克风接着听。"""
        c = self.plugin.client
        if not c.in_turn() and await c.kids_refuse():
            return False
        if not self.valid():
            return False
        c.ptt_held = True
        if c.in_turn():
            await c.abort()
        if not await c.ensure_connected() or not self.valid():
            return False
        if not await c.start_listening('manual'):
            return False
        self.ticket, self.ws = c.listening.generation, c.hub.ws
        c.heard = False
        c.deadline = None
        return True

    async def run(self):
        p, c = self.plugin, self.plugin.client
        pending, encoder, submitted, opened = bytearray(), None, False, False
        try:
            c.screen.poke()
            toggle = p.profiles[p.model]['mode'] == 'toggle'
            if not await p.send('open', serial=self.serial, toggle=toggle):
                return
            while self.valid():
                chunk = await asyncio.wait_for(self.queue.get(), QUIET)
                if not self.valid():
                    return
                if chunk is not None:
                    pending.extend(chunk)
                if not opened:
                    if len(pending) < MIN_SPEECH:
                        if chunk is None:
                            if not pending and time.monotonic() - self.started >= .6:
                                p._tell('遥控器没送来声音，检查一下连接')
                            return
                        continue
                    opened = True            # 从这里起出错要收尾
                    if not await asyncio.wait_for(self._open(), 10):
                        return
                    encoder = Encoder(16000, 1)
                if chunk is None and len(pending) % FRAME:
                    pending.extend(bytes(FRAME - len(pending) % FRAME))
                while len(pending) >= FRAME:
                    if not self.valid() or not self._listening():
                        return
                    packet = encoder.encode(np.frombuffer(bytes(pending[:FRAME]), '<i2'))
                    del pending[:FRAME]
                    if not await asyncio.wait_for(c.hub.send_audio(packet, expected_ws=self.ws), 1.5):
                        p._tell('连接断了，再说一次')
                        return
                if chunk is None:
                    if self.valid() and self._listening():
                        submitted = True
                        await c.ptt_stop(remote=True)
                        log.info('remote: %.1f s of speech sent %.0f ms after the first press', self.bytes / 32000,
                                 (time.monotonic() - self.started) * 1000)
                    return
        except asyncio.TimeoutError:
            p._tell('遥控器或网关没跟上，再说一次')
        except Exception:
            log.exception('remote: speech failed')
            p._tell('这句没送出去，再说一次')
        finally:
            try:
                if opened and not submitted:
                    c.ptt_held = False
                    if self.ticket is None or self.ticket == c.listening.generation:
                        if not p._in_call():
                            await c.end()
                if self.epoch == p.epoch and not self.ended:
                    await p.send('close', serial=self.serial)
            finally:
                if p.session is self:
                    p.session = None
                p._changed()
