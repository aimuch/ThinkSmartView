"""The voice client: wake word → listen → hub replies → follow-up window → idle.

States shown to the page: idle, connecting, listening, thinking, speaking.
- Wake (voice or button): chime, connect if needed, stream the microphone ("realtime": the
  hub cuts sentences with its VAD).
- Once the hub has recognised what was said, the microphone stops uploading until the reply has
  been played: talking during a reply (to someone else, "嗯", a cough) never interrupts it. Only
  the wake word (still listened for meanwhile) or the button does: the reply stops, the hub is told
  how much of it was heard (it keeps only that in the context), and what is said next is a new turn.
  The same while the hub is still recognising what was said (the wake word is listened for again
  once its VAD says the user stopped) or thinking: the question is dropped, whatever of that turn
  still arrives (its text, its reply) is ignored, and the mic opens for a new one at once.
- After a reply the microphone stays open for follow_up_seconds, then stops uploading. With
  follow_up 'question' (the default) only a reply that asks something back opens it: otherwise
  talking on after an answer, to someone else in the room, would be taken as the next question.
  'always' opens it after every reply, 'never' after none (the wake word is then needed each time);
  翻译模式 always does (its replies are translations, never questions).
  The connection itself stays until the hub closes it (no speech for ~2 minutes, an exit
  word, the end button), so waking again within that time keeps the conversation.
- The hub keeps every model's conversation on disk (data/chat.db) and gives the next connection
  its recent part, so the page's threads survive a closed connection and a restart: they are loaded
  from the hub (/kiosk/chat/history) when not connected. Clearing them (settings, or saying
  "清除聊天记录") clears the hub's copy too.
- The screen stays on while not idle and blanks after the user's screen-off (device.Screen); the volume
  keys and the mic-mute switch are handled here too (device.Keys).
- Reports (Grok Bot finishing later) are polled from the hub: when idle the client chimes and
  connects so the hub reads them; in the sleep hours (sleep.py) they wait on the screen and the
  screen is dimmed.
- Countdowns, alarms and reminders (alarms.py) are kept and rung here; the model only sets them
  through device tools. A ring lights the screen, switches the speaker to the alarm volume until it
  stops (the wake word, 停止 or 再睡 on the page; given up on after 10 minutes, a reminder (its chime and words over and over) after 3) and stops whatever
  the conversation was doing. The volume keys then change only that ring's volume.
- Bluetooth speaker (bt.py): a phone's music is mixed under the replies, lowered from the wake to the
  end of the reply, muted while an alarm rings (the phone is asked to pause then and is not resumed).
"""
import asyncio
import base64
import datetime
import io
import json
import logging
import os
import random
import re
import shutil
import socket
import time
import urllib.parse
import wave
from functools import cached_property
from pathlib import Path

import aiohttp
import numpy as np

from .listening import Listening, Phase as ListenPhase
from .remote_control import RemoteControl
from . import bg
from . import backup, cn_workday, recurrence
from . import airplay, alarms, appproxy, door, quiet, health, kiosk_shot, intercom, broadcast, bt, camera, hub_node, config, cook, perf, daily, focus, gentle, hub_album, kids, looks, study, usb, mcp, media, offline, photos, remote_mic, rotation, sleep, update, wake_verify, wake_words
from . import __version__
from .mijia import MijiaService
from .audio import OUT_RATE, Audio, load_wav
from .device import BLANK_LEVELS, DARK_LUX, DIM_LEVEL, STATE_PATH, Keys, Screen, normalize_screen_off, proximity_status
from .hub import Hub
from .screen_state import ScreenState
from .ring_state import Ring
from .kws import Kws
from .opus import Decoder, Encoder

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
# after echo cancellation, above this the user is probably still talking (keeps the mic open).
# Was 0.012 (-38 dBFS): speech from across the room (~-42 dBFS in the wake word evaluation) fell
# under it, the mic closed after 10 s while the user was mid-sentence and the hub never got the
# end of it. Room noise here is ~-57 dBFS.
SPEECH_RMS = 0.005
# halt, not poweroff: with the power cable in, the board powers straight back on after a poweroff;
# halted it stays dark with the file systems unmounted, so the cable can be pulled safely
HALT = ('sudo', '-n', 'systemctl', 'halt')
REBOOT = ('sudo', '-n', 'systemctl', 'reboot')
CARD_TITLE_MAX, CARD_TEXT_MAX, CARD_IMAGES_MAX, CARDS_MAX = 80, 12000, 6, 30
CARDS = Path.home() / '.local' / 'share' / 'thinksmart-client' / 'cards.json'
PHOTOS = Path.home() / '.local' / 'share' / 'thinksmart-client' / 'photos'   # 拍照问答 (photo_start)
PHOTO_POLL = 1.5
ALBUM = Path.home() / '.local' / 'share' / 'thinksmart-client' / 'album'   # 待机页的家庭相册
ALBUM_MAX = 60
BACKLIGHT = Path('/sys/class/backlight/backlight/brightness')   # 息屏时 idle-blanker 写 10（BLANK_BRIGHTNESS）
DARK_LEVEL = 10
HUB_ALBUM = Path.home() / '.local' / 'share' / 'thinksmart-client' / 'album-hub'   # 网关家庭相册的缓存（设计画布第 66 块）
STUDY_LOG = Path.home() / '.local' / 'share' / 'thinksmart-client' / 'study'   # 学习陪伴：每天的文字记录
STANDBY_MINUTES = (1, 2, 5, 10)
# 待机时有人走近（接近传感器）：留在待机，还是去哪一页（2026-12-13）
STANDBY_NEAR = {'stay': '保持屏保', 'home': '首页', 'smart': '家居', 'plan': '日程', 'tools': '工具', 'work': '工作台'}
HALT_AFTER = 3           # seconds to read "正在关机 … 等 10 秒再拔" before the screen goes dark
# installing for a page request, or finishing an interrupted one at boot (self-test, rollback)
UPDATE_UNITS = ('thinksmart-update-run.service', 'thinksmart-update-boot.service')
MAX_LISTEN = 60          # seconds: one wake never keeps the mic open longer (a TV could otherwise)
RECOGNITION_WAIT = 15    # seconds to wait for the hub's text after the user stops (long sentences)
NORMAL_STOP_TAIL = 0.6   # a normal "tts stop" leaves less than this queued; more means aborted
PUNCT = set('，。！？；：、,.!?;:…')
QUESTION_TAIL = 15       # a reply asks back when a question mark is among its last this many characters
# after the last question mark: closing quotes and brackets, a trailing emoji, or a short add-on
# such as "要不要设个闹钟？比如明早七点"
TRAILING = set(' \t\n）)」』"”’\'～~…—*')
FOLLOW_UPS = ('question', 'always', 'never')
FOLLOW_SECONDS = (5, 10, 20)
HEALTH_EVERY = 60        # seconds between health reports to the hub (设计画布第 83 块)
REPORT_POLL = 10         # seconds between asking the hub for pending reports (local HTTP)
HISTORY_LIMIT = 50       # messages per model shown from the hub's saved conversations
MODEL_POLL = 30          # seconds between asking the hub for its models (changes made in its admin page)
MODEL_RETRY = 3          # until the hub answers (it takes over a minute to start after a boot)
ALARM_VOLUME = 70        # the alarms' own volume until the user sets one
TTS_TIMEOUT = 30         # seconds for the hub to synthesise a reminder's words
PREVIEW_SECONDS = 8      # the settings' 试听 plays at most this much of a tone
CLIP_GAP = 0.8           # seconds of silence after each spoken reminder in a ring
BACKGROUND_DUCKED = 0.2  # a phone's music (Bluetooth speaker) under a conversation

# Hub vendor id -> (logo file, company). A newer hub names the logo itself (design board 42); this table
# covers older hubs, and unknown vendors are guessed from the model name. Files are in web/logos/.
VENDORS = {
    'claude': ('claude-color', 'Anthropic'), 'claude-code': ('claudecode-color', 'Anthropic'),
    'claude_cli': ('claudecode-color', 'Anthropic'), 'openai': ('openai-color', 'OpenAI'),
    'gemini': ('gemini-color', 'Google'), 'deepseek': ('deepseek-color', 'DeepSeek'), 'dsh': ('deepseek-color', 'DeepSeek'),
    'qwen': ('qwen-color', '阿里通义'), 'doubao': ('doubao-color', '字节豆包'),
    'glm': ('zhipu-color', '智谱'), 'kimi': ('kimi-color', '月之暗面'),
    'siliconflow': ('siliconcloud-color', '硅基流动'), 'qianfan': ('wenxin-color', '百度千帆'),
    'hunyuan': ('hunyuan-color', '腾讯混元'), 'minimax': ('minimax-color', 'MiniMax'),
    'stepfun': ('stepfun-color', '阶跃星辰'), 'spark': ('spark-color', '讯飞星火'), 'xai': ('xai-color', 'xAI'),
    'mistral': ('mistral-color', 'Mistral AI'), 'openrouter': ('openrouter-color', 'OpenRouter'),
    'ollama': ('ollama-color', 'Ollama'), 'lmstudio': ('lmstudio-color', 'LM Studio'), 'magpie': ('magpie-color', 'Magpie'),
    'grok_bot': ('grok-color', 'Grok Bot'), 'grok': ('grok-color', 'xAI'),
}
BY_MODEL = [
    (('claude',), 'claude'), (('deepseek',), 'deepseek'), (('gemini',), 'gemini'),
    (('qwen', 'qwq'), 'qwen'), (('doubao',), 'doubao'), (('glm',), 'glm'),
    (('kimi', 'moonshot'), 'kimi'), (('grok',), 'grok'), (('gpt', 'o1-', 'o3', 'o4-'), 'openai'),
    (('ernie',), 'qianfan'), (('hunyuan',), 'hunyuan'), (('minimax',), 'minimax'), (('step-',), 'stepfun'),
    (('mistral',), 'mistral'),
]
LOGO_DIR = Path(__file__).resolve().parent.parent / 'web' / 'logos'


def describe(option):
    vendor = option['vendor']
    if vendor not in VENDORS:
        low = (option.get('model') or '').lower()
        vendor = next((v for keys, v in BY_MODEL if any(k in low for k in keys)), vendor)
    logo, company = VENDORS.get(vendor, ('', option.get('label', '')))
    hub_logo = str(option.get('logo') or '')
    if hub_logo and (LOGO_DIR / f'{hub_logo}.svg').is_file():
        logo = hub_logo   # the hub knows its own vendors best, but only use a file this client has
    # calls: the names that summon it (「嗨 + 称呼」), shown in 设置 → 智能体 → 可以叫的
    return {'kind': option['kind'], 'vendor': option['vendor'], 'label': option['label'],
            'entry': option['entry'], 'model': option.get('model', ''), 'logo': logo, 'company': company,
            'calls': [str(c) for c in option.get('calls') or []]}


def marimba(notes, gap=0.1, peak=0.2):
    """Soft marimba notes as 48 kHz stereo: every prompt sound (wake, goodbye, didn't catch that,
    no hub, a new report) is from this one family. notes: Hz, one every `gap` seconds."""
    dur = 0.45
    t = np.arange(int(OUT_RATE * dur)) / OUT_RATE
    out = np.zeros(int(OUT_RATE * (gap * (len(notes) - 1) + dur)))
    for i, f in enumerate(notes):
        # a struck bar: the fundamental rings, the 4th and ~10th partials only for the strike
        x = (np.sin(2 * np.pi * f * t) * np.exp(-9 * t)
             + 0.35 * np.sin(2 * np.pi * 4 * f * t) * np.exp(-28 * t)
             + 0.12 * np.sin(2 * np.pi * 9.9 * f * t) * np.exp(-45 * t)) * np.minimum(1, t / 0.0015)
        start = int(OUT_RATE * gap * i)
        out[start:start + len(x)] += x
    out[-int(OUT_RATE * 0.015):] *= np.linspace(1, 0, int(OUT_RATE * 0.015))
    x = (out * peak / np.max(np.abs(out))).astype(np.float32)
    return np.repeat(x[:, None], 2, axis=1)


def overlay(base, extra, at):
    """`extra` mixed into `base` starting `at` seconds in (both 48 kHz stereo)."""
    start = int(OUT_RATE * at)
    out = np.zeros((max(len(base), start + len(extra)), 2), np.float32)
    out[:len(base)] += base
    out[start:start + len(extra)] += extra
    return np.clip(out, -1, 1)


ZAI_AT = 0.15   # seconds into the wake chime: just after its second note (0.09 s)
C5, E5, G5, A5, B5, C6, D6, E6 = 523.25, 659.25, 783.99, 880.0, 987.77, 1046.5, 1174.66, 1318.5


def asks_back(text):
    """The reply ends by asking the user something (the hub keeps "？" on the sentences it sends;
    it strips "。！" and emoji). Upstream PR #2 (naplesblue)."""
    t = (text or '').rstrip()
    while t and (t[-1] in TRAILING or ord(t[-1]) >= 0x1F000):
        t = t[:-1]
    return t.endswith('吗') or any(ch in '？?' for ch in t[-QUESTION_TAIL:])


def wake_loudness(audio, rate=16000):
    """唤醒词那一段有多响（dBFS）：20 ms 一帧，取最响的 0.5 秒平均。就近唤醒用它比谁离得近（设计画布第 55 块）。"""
    audio = np.asarray(audio, dtype=np.float32)
    n = rate // 50
    frames = len(audio) // n
    if frames == 0:
        return -100.0
    rms = np.sqrt(np.mean(audio[:frames * n].reshape(frames, n) ** 2, axis=1))
    top = np.sort(rms)[-max(1, min(frames, 25)):]
    return round(float(20 * np.log10(np.mean(top) + 1e-9)), 1)


def has_default_route():
    """An IPv4 default route (/proc/net/route: destination 00000000), as a hint whether the device is online."""
    try:
        with open('/proc/net/route') as f:
            return any(line.split()[1] == '00000000' for line in f.readlines()[1:] if len(line.split()) > 1)
    except OSError:
        return True   # can't tell: don't claim it is offline


def local_ip():
    """The LAN address the device reaches the network from (the one to type into a computer's browser), or None offline.
    connect() on a UDP socket only picks the route and source address; nothing is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('1.1.1.1', 53))   # a unicast address: a broadcast one is refused without SO_BROADCAST
            ip = s.getsockname()[0]
    except OSError:
        return None
    return None if ip.startswith('127.') or ip == '0.0.0.0' else ip

async def on_beat(period):
    """睡到下一个整拍（period 的整数倍）。几个一直转的轮询用它就在同一刻醒，一起干完再睡：各走各的点时，
    每次醒来缓存都是冷的（2026-12-24 客厅实测：四个轮询 2.4% → 1.5% 的一个核）。"""
    await asyncio.sleep(period - asyncio.get_running_loop().time() % period)


class Events:
    """Fan-out to the page's Server-Sent Events streams."""

    def __init__(self):
        self.queues = set()

    def publish(self, event, data):
        for q in list(self.queues):
            if q.qsize() < 500:
                q.put_nowait((event, data))


class Client:
    photo = photo_task = photo_card = None   # 拍照问答 (set in __init__ too; tests build bare clients)
    kids = kids.DEFAULT                       # 儿童模式 (kids.py), likewise
    cooking = None                            # 做菜模式 (cook.py)
    media = None                              # 电台、助眠声、音乐 (media.py)
    gentle = gentle.Gentle()                  # 温柔叫醒 (gentle.py), likewise
    focus = focus.Focus()                     # 专注计时 (focus.py), likewise
    study = study.Study()                     # 学习陪伴 (study.py), likewise
    study_task = None
    airplay = None                            # AirPlay (airplay.py)
    intercom = None                           # 视频对讲 (intercom.py)
    door = None                               # 门口来人 (door.py)
    notes = []                                # 留言 (daily.py)
    lists = None                              # 清单 (the hub keeps them: /kiosk/lists)
    alert = None                              # the red banner of a Mijia sensor alert
    reconnect_after_reply = False             # 翻译模式 changed: the next connection gets the new prompt
    offline_until = 0.0                       # 断网兜底: its commands are listened for until then (monotonic)
    kids_seconds = 0.0
    kids_clips = {}

    asked_at = None   # 这一轮说完的时刻（monotonic），第一段回话出声时算用了多久（health.replied）
    wake_rec = None   # a new wake word being said on the settings page: mic blocks (wake_words.py)

    def __init__(self, cfg):
        self.cfg = cfg
        self.events = Events()
        self.screens = ScreenState()
        self.loop = None
        self.state = 'idle'
        self.uploading = False
        self.deadline = None          # monotonic: stop listening if nothing is said by then
        self.listen_since = 0.0       # monotonic: when this wake started listening
        self.listen_mode = None       # 'realtime' (the hub's VAD ends it) or 'manual' (push-to-talk)
        self.ptt_held = False         # the mic button is held down (push-to-talk)
        self.powering_off = False     # 关机 was confirmed: the halt is on its way
        self.awaiting_text = False    # the user spoke, the mic is closed, the hub is still recognising
        self.recognising = False      # the hub heard the user stop (its VAD) and is recognising, mic still open
        self.hub_pending = False      # the hub said "vad end" and hasn't answered it yet (text or "empty")
        self.vad_ended = False        # the hub is recognising, kept while the user talks on: the wake word is listened for
        self.aborted_at = None        # monotonic: the last abort, until listening starts again (logged)
        self.abort_pending = None     # monotonic: abort sent, the hub hasn't confirmed it yet (its "tts stop")
        self.question = None          # the user's message of this turn, until its reply starts
        self.heard = False            # anything recognised since this wake (so a listening window that
                                      # times out after it is a follow-up: it ends quietly)
        self.mute_audio = False       # after an abort, drop the old reply's frames
        self.listen_after_reply = False   # the mic was closed for this reply: reopen it when played
        self.reply_samples = 0        # reply audio received since "tts start" (to tell what was heard)
        self.reply_packets = 0
        self.muted_packets = 0
        self.recognised = 0           # count of "stt" messages
        self.threads = {}             # model entry -> messages (the hub's saved ones, then this connection's)
        self.history_loaded = False
        self.entry = None             # the model this connection talks to
        self.models = {'current': None, 'options': []}
        self.bot_msg = None
        self.decoder = None
        self._seq = 0
        self._send_q = None
        self.encoder = Encoder(16000, 1)
        self.kws = Kws(str(ROOT / 'models' / 'kws-zh'), cfg['wake_words'],
                       cfg['kws_score'], cfg['kws_threshold'], cfg['kws_paths'], cfg['kws_gain_db'])
        self.verifier = wake_verify.make(cfg['wake_verify'], cfg['wake_words'], cfg['hub_http'])
        self.wake_rec_t = 0.0
        self.wake_lock = asyncio.Lock()
        self.backlog = None           # mic blocks since a wake word hit, uploaded once listening starts
        self.audio = Audio(self._on_block)
        self.hub = Hub(cfg['hub_ws'], cfg['device_id'], cfg['client_id'], cfg['token'],
                       self._on_json, self._on_audio, self._on_closed)
        self.hub.extra_features = lambda: {'turn_filter': True, 'wake_words': self.wake_labels()}   # 设计画布第 52 块
        sounds = ROOT / 'web' / 'sounds'
        # Wake: two rising marimba notes; goodbye is the same two falling
        self.sounds = {'wake': marimba([G5, D6], 0.09), 'bye': marimba([D6, G5], 0.12, 0.16),
                       'miss': marimba([E6, C6], 0.12, 0.16), 'error': marimba([A5, E5, C5], 0.14),
                       'report': marimba([G5, B5, D6], 0.08)}
        if (sounds / 'zai.wav').exists():
            # the one-character "在" comes in as the second note rings, over its tail: played after
            # the whole chime it came ~0.4 s later
            self.sounds['wake'] = overlay(self.sounds['wake'], load_wav(sounds / 'zai.wav'), ZAI_AT)
        self.speech_end = 0.0         # monotonic: last time the user was heard talking
        self.tools_listed = asyncio.Event()   # the hub asked for our device tools on this connection
        self.connecting = asyncio.Lock()      # one connection: a second wake while connecting waits for it
        self.screen = Screen()
        self.camera = camera.Camera(rotation.current)   # 机身摄像头（设计画布第 27 块）
        self.perf = perf.Perf()                         # 性能页（设计画布第 30 块）
        self.slides = photos.Slides(photos.spool_root())   # 照片轮播 (photos.py, upstream PR #3)
        self._slides_timer = None     # closes the open show after its minutes
        try:
            self.sleep = sleep.normalize(cfg.get('sleep'))
        except ValueError:
            log.warning('invalid sleep setting %r, using the default', cfg.get('sleep'))
            self.sleep = sleep.normalize(None)
        self.sleeping = False
        try:
            self.broadcast = broadcast.normalize(cfg.get('broadcast'))
            if isinstance(cfg.get('broadcast'), dict) and 'items' not in cfg['broadcast']:
                config.save(broadcast=self.broadcast)   # 以前的天气播报：换成新格式存下，每条的 id 才不会每次启动都变
        except ValueError:
            log.warning('invalid broadcast setting %r, using the default', cfg.get('broadcast'))
            self.broadcast = broadcast.normalize(None)
        self.broadcast_fired = set()
        if cfg.get('avatar') in looks.RETIRED:       # 去掉的小动物形象（设计画布第 41 块）：回到光球
            cfg['avatar'] = 'orb'
            config.unset('avatar')
        for key, fix in (('theme', looks.normalize_theme), ('avatar', looks.normalize_avatar), ('layout', looks.normalize_layout)):
            try:
                cfg[key] = fix(cfg.get(key))
            except ValueError:
                log.warning('invalid %s %r, using the default', key, cfg.get(key))
                cfg[key] = config.DEFAULTS[key]
        cfg['home_blocks'] = looks.normalize_blocks(cfg.get('home_blocks'))
        cfg['work'] = appproxy.normalize_work(cfg.get('work'), (cfg.get('home_tabs') or {}).get('work', ''))   # 工作台（第 75 块）
        cfg.pop('home_tabs', None)   # 家居的分页没了（只放米家，设计画布第 75 块）；以前存的「工作台先看」上面已经迁走   # 家居的分页（设计画布第 62 块）
        cfg['dash_cards'] = looks.normalize_blocks(cfg.get('dash_cards'), looks.DASH_CARDS)
        try:
            cfg['dash_default'] = looks.normalize_dash_tab(cfg.get('dash_default'))
        except ValueError:
            cfg['dash_default'] = 'home'
        self.today = None             # the home page's weather and lunar date (/kiosk/today)
        # 接入网关上的服务（设计画布第 38 块）：工作台（DeskHub、机柜、仓库）和智能中枢的蓝牙灯，/kiosk/integrations
        self.integrations = None
        self.integ_visible = False    # 工作台或家居页开着：15 秒刷新一次，否则 60 秒
        self._integ_wake = asyncio.Event()
        self._rack_seen = {}          # 告警键 -> 连续看到几次（连续两次才提醒）
        self._rack_told = set()       # 已经提醒过、还没恢复的
        try:
            self.kids = kids.normalize(cfg.get('kids'))
        except ValueError:
            log.warning('invalid kids setting %r, using the default', cfg.get('kids'))
            self.kids = kids.normalize(None)
        self.kids_seconds = kids.load_usage(datetime.date.today().isoformat())
        self.kids_clips = {}          # 'limit' / 'bedtime' -> the hub's synthesised words
        self.music_info = {'ready': False, 'sections': []}   # 网关的媒体库（refresh_music），播放器共用这个 dict
        self.notes = daily.load_notes()
        self.lists = None
        self.photo = None             # the photo question waiting for the phone (photo_start)
        self.photo_task = None
        self.photo_card = None        # its card, shown when the hub echoes the request   # 'YYYY-MM-DD HH:MM' done (played or given up) today
        self.home = cfg.get('home') if isinstance(cfg.get('home'), dict) and cfg['home'].get('name') else None
        self.rec_seconds = wake_words.RECORD_SECONDS   # how long the current hold-to-say may record
        self.bright_in_sleep = False  # the user set a brightness in these sleep hours: don't dim
        level = cfg.get('brightness')
        if isinstance(level, bool) or not isinstance(level, (int, float)):
            log.warning('invalid brightness %r, using 100', level)
            level = 100
        self.screen.level = max(0, min(100, int(level)))
        try:
            self.screen_off = normalize_screen_off(cfg.get('screen_off'))
        except ValueError:
            log.warning('invalid screen_off %r, using the default', cfg.get('screen_off'))
            self.screen_off = normalize_screen_off(None)
        self.screen.idle = self._screen_off_seconds()   # written by start()'s release()
        self.screen.proximity = self.screen_off['proximity']
        self.screen.blank = BLANK_LEVELS[self.screen_off['blank']]
        self.screen.dark_lux = DARK_LUX[self.screen_off['dark_level']] if self.screen_off['dark'] else None
        self.reports = 0              # pending on the hub
        self.hub_seen = 0.0           # monotonic: last answer from the hub's HTTP side (health check)
        self.keys = Keys(on_step=self.volume_step, on_mic=self._on_mic)
        self.volume = None            # the device volume 0-100 (keys, voice, the page), as last read or set
        self.volume_lock = asyncio.Lock()   # one change of the speaker's volume at a time
        self.held_volume = None       # a ring or a tone preview has the speaker: the device volume to put back
        self.alarms = alarms.Alarms()
        self.clock_ok = False         # the system clock is synchronised: alarms are judged
        self.ring = None              # current Ring owns the speaker until release completes
        self.preview = None           # task playing a ring tone from the settings
        level = cfg.get('alarm_volume', ALARM_VOLUME)
        if isinstance(level, bool) or not isinstance(level, (int, float)):
            log.warning('invalid alarm_volume %r, using %d', level, ALARM_VOLUME)
            level = ALARM_VOLUME
        self.alarm_volume = max(0, min(100, int(level)))
        self.alarm_tone = cfg.get('alarm_tone') if cfg.get('alarm_tone') in alarms.TONES else alarms.DEFAULT_TONE
        self.gentle = gentle.Gentle(cfg.get('gentle_wake'))   # 温柔叫醒（设计画布第 46 块）
        self.usb = usb.Usb(ALBUM, ALBUM_MAX, on_change=self._usb_changed)   # USB 接口（设计画布第 46 块）
        self.hub_album = hub_album.HubAlbum(HUB_ALBUM, lambda: self.cfg['hub_http'], cfg['device_id'], ALBUM, on_change=self.publish_standby)
        # 这台的设置每天交网关一份，网关后台能「恢复到」这台（换机；backup.py，想法来自 fubin0478/thinksmart-view）
        self.device_backup = backup.DeviceBackup(lambda: self.cfg['hub_http'], cfg['device_id'], __version__)
        self.album_now = None   # 待机页正在放的那张（网关相册的 id），「这张是哪年的」「别放这张了」用
        self.album_want = 0     # 说了「放相册」：对话结束后进待机页
        self.dark = False       # 息屏了：页面停装饰动画（_dark_loop）
        self.focus = focus.Focus(cfg.get('focus'))                           # 专注计时（设计画布第 47 块）
        self.study = study.Study(cfg.get('study'), STUDY_LOG)                # 学习陪伴（设计画布第 48 块）
        self.study.restore(cfg.get('study_on'), time.time())   # 开着时重启（升级、音频看门狗）照样开着
        self.bt = bt.Bluetooth(self.audio.background, self.events.publish, cfg.get('bluetooth') is not False)
        self.remote_mic = self.bt.remote = remote_mic.RemoteMic(self, config.PATH.with_name('remote-mic.json'))   # 遥控器当麦克风
        # 当智能中枢的蓝牙节点（设计画布第 73 块）：开关在「接入的服务」里，连法和令牌问网关
        self.hub_node = hub_node.HubNode(self._hub_http, cfg['device_id'], __version__, self.events.publish, bool(cfg.get('hub_node')))
        self.airplay = airplay.AirPlay(self.audio.airplay, self.events.publish, cfg.get('airplay'))   # 设计画布第 49 块
        self.airplay.on_start = self._airplay_started
        self.airplay.mirror.on_change = self._mirror_changed     # 屏幕镜像（UxPlay，mirror.py）
        # 机柜和智能中枢自己的网页放在「家居」里：设备本机的小代理（appproxy.py，设计画布第 62 块）
        self.appproxy = appproxy.AppProxy(cfg['hub_http'], cfg['device_id'])
        self.appproxy.client = self      # 讲题页的「语音读题」用这台的麦克风（appproxy 截下 /api/tutor/voice_record）
        self.intercom = intercom.Intercom(   # 视频对讲（设计画布第 51 块）
            cfg['hub_http'], cfg['device_id'], self.audio.call, self.events.publish,
            lambda: camera.ROTATE.get(rotation.current(), camera.ROTATE['normal']), cfg.get('intercom'),
            on_active=self._call_active, ring=self._call_ring,
            saved=lambda history: config.save(intercom_history=history))
        self.intercom.history = intercom.load_history(cfg.get('intercom_history'))
        self.intercom.dnd = self.dnd_active             # 勿扰时家人打来也不自动接通（设计画布第 81 块）
        # 门口来人（设计画布第 86 块）：网关听 Home Assistant 的门铃、人体、门磁，触发了弹门口的画面
        self.door = door.Door(cfg['hub_http'], cfg['device_id'], self.events.publish, on_event=self.door_event)
        self.quiet = quiet.normalize(cfg.get('quiet'))   # 静音和勿扰（quiet.py）
        self._dnd_was = quiet.dnd_active(self.quiet)
        self.mijia = MijiaService(self.events.publish)
        self.rotation = rotation.Rotation(cfg.get('rotation_auto'), self.events.publish, config.save)
        self.cards = []               # content cards shown in the conversations (self.screen.show_card)
        self._card_seq = 0
        self._load_cards()

    # ---- wake words (wake_words.py) ----

    def wake_label(self):
        return wake_words.parse((self.cfg.get('wake_words') or config.DEFAULTS['wake_words'])[0])['label']

    def wake_view(self):
        lines = self.cfg['wake_words']
        return {'words': [wake_words.parse(x) for x in lines], 'primary': self.wake_label(),
                'custom': lines != config.DEFAULTS['wake_words'], 'recording': self.wake_rec is not None,
                'max': wake_words.MAX_WORDS}

    def _kws_extra(self):
        """唤醒词模型里除了唤醒词还要听的：做菜模式的「下一步」等、断网时的几句口令。两种模式可能同时开着，
        所以每次重建都按现在的状态一起算（以前各自重建，会把对方的词丢掉）。"""
        extra = [wake_words.keyword(w) for w in cook.WORDS] if self.cooking else []
        if time.monotonic() < self.offline_until:
            extra += [wake_words.keyword(w) for w in offline.WORDS]
        return extra

    async def _rebuild_kws(self, lines=None):
        """按现在的唤醒词和模式重建唤醒词模型（约 1 秒，在线程里）。调用方已经改好状态。"""
        async with self.wake_lock:
            self.kws, self.verifier = await asyncio.get_running_loop().run_in_executor(
                None, self._build_kws, lines or self.cfg['wake_words'], self._kws_extra())

    def _build_kws(self, lines, extra=()):
        cfg = self.cfg
        kws = Kws(str(ROOT / 'models' / 'kws-zh'), list(lines) + list(extra),
                  cfg['kws_score'], cfg['kws_threshold'], cfg['kws_paths'], cfg['kws_gain_db'])
        return kws, wake_verify.make(cfg['wake_verify'], lines, cfg['hub_http'])

    async def set_wake_words(self, lines):
        """Use these keyword lines from now on: rebuild the wake word model and the second look off the
        event loop (loading the model takes ~1 s here), swap them in, store the list."""
        lines = wake_words.validate(list(lines))
        cfg = self.cfg
        extra = self._kws_extra()

        async with self.wake_lock:
            self.kws, self.verifier = await asyncio.get_running_loop().run_in_executor(None, self._build_kws, lines, extra)
            cfg['wake_words'] = lines
            if lines == config.DEFAULTS['wake_words']:
                config.unset('wake_words')
            else:
                config.save(wake_words=lines)
        log.info('wake words now: %s', ', '.join(wake_words.parse(x)['label'] for x in lines))
        view = self.wake_view()
        self.events.publish('wake_words', view)
        return view

    def wake_labels(self):
        return [w['label'] for w in self.wake_view()['words']]

    async def add_wake_word(self, text, picks=None):
        """Add a wake word (Chinese text; picks: reading per character). Returns (view, warning);
        ValueError with the reason when it can't be added."""
        found = wake_words.analyse(text, self.wake_labels())
        if found['error']:
            raise ValueError(found['error'])
        if len(self.cfg['wake_words']) >= wake_words.MAX_WORDS:
            raise ValueError(f'最多 {wake_words.MAX_WORDS} 个唤醒词，先删掉一个')
        line = wake_words.keyword(found['label'], picks)
        return await self.set_wake_words(self.cfg['wake_words'] + [line]), found['warning']

    async def remove_wake_word(self, label):
        lines = [x for x in self.cfg['wake_words'] if wake_words.parse(x)['label'] != label]
        if len(lines) == len(self.cfg['wake_words']):
            raise ValueError(f'没有「{label}」这个唤醒词')
        if not lines:
            raise ValueError('至少要留一个唤醒词')
        return await self.set_wake_words(lines)

    async def reset_wake_words(self):
        return await self.set_wake_words(config.DEFAULTS['wake_words'])

    async def wake_record_start(self, seconds=wake_words.RECORD_SECONDS):
        if self.wake_rec is not None:
            raise ValueError('正在录另一段，先松手')
        if not self.keys.mic_on:
            raise ValueError('麦克风关着，拨开机身侧面的开关再说')
        if self.uploading or self.in_turn() or self.state != 'idle':
            raise ValueError('正在对话，等它说完再录')
        self.screen.poke()
        self.play('report')   # a few notes, no voice (the wake chime's 在 would be recognised too)
        self.wake_rec_t = time.monotonic()
        self.rec_seconds = seconds
        self.wake_rec = []
        self.events.publish('wake_words', self.wake_view())

    def _record_audio(self):
        """Stop the hold-to-say recording: what was said (16 kHz float32, the start notes cut off),
        or None for nothing loud enough."""
        rec, self.wake_rec = self.wake_rec, None
        self.events.publish('wake_words', self.wake_view())
        if rec is None:
            raise ValueError('没在录音')
        audio = np.concatenate(rec) if rec else np.zeros(0, np.float32)
        audio = audio[int(0.3 * 16000):]   # the start notes
        if len(audio) < 0.3 * 16000 or float(np.sqrt(np.mean(audio ** 2))) < 10 ** (-55 / 20):
            return None
        return audio

    async def _record_text(self, what):
        """Stop the hold-to-say recording and recognise it with the hub's recogniser: the text, or ''
        for nothing (or nothing loud enough) said. ValueError when the hub can't be asked."""
        audio = self._record_audio()
        if audio is None:
            return ''
        checker = wake_verify.HubChecker(self.cfg['hub_http'])
        try:
            text = await asyncio.get_running_loop().run_in_executor(None, checker.text, wake_verify.prepare(audio))
        except Exception as e:
            log.warning('recognising %s failed: %s', what, e)
            raise ValueError('连不上小麦网关，没法识别，稍后再试') from e
        log.info('%s heard as %r', what, text)
        return text

    async def tutor_record_start(self):
        """AI 讲题的「语音读题」用这台的麦克风（讲题服务在网关上，原来录的是网关那台机器的麦克风）：最多 27 秒。"""
        if self.wake_rec is not None:
            self.wake_rec = None
        await self.wake_record_start(seconds=27)

    async def tutor_record_stop(self):
        """录到的交给网关识别（一次最多 10 秒：长的分段识别再接起来）。"""
        audio = self._record_audio()
        if audio is None:
            return ''
        checker = wake_verify.HubChecker(self.cfg['hub_http'])
        step, parts = int(9.5 * 16000), []
        for i in range(0, len(audio), step):
            seg = audio[i:i + step]
            if len(seg) < 0.3 * 16000:
                continue
            try:
                parts.append(await asyncio.get_running_loop().run_in_executor(None, checker.text, wake_verify.prepare(seg)))
            except Exception as e:
                raise ValueError('连不上小麦网关，没法识别，稍后再试') from e
        return ''.join(p.strip() for p in parts if p)

    def tutor_record_cancel(self):
        if self.wake_rec is not None:
            self.wake_rec = None
            self.events.publish('wake_words', self.wake_view())

    async def wake_record_stop(self):
        """Stop recording; recognise it with the hub's recogniser -> wake_words.analyse result."""
        return wake_words.analyse(await self._record_text('new wake word'), self.wake_labels())

    # ---- 拍照问答: the phone takes the picture (设计画布第 7 块, the hub's core/agent/photo_ask.py) ----

    def photo_view(self):
        p = self.photo
        return p and {k: p.get(k) for k in ('token', 'url', 'question', 'expires', 'state', 'error', 'image',
                                            'purpose', 'styles', 'style', 'preview', 'avatar_ready', 'received',
                                            'camera', 'shooting', 'shots')}

    def publish_photo(self):
        self.events.publish('photo', self.photo_view() or {'state': 'closed'})

    async def photo_start(self, question='', purpose='ask'):
        """Open a one-time upload on the hub and show its QR code. Returns what the model should say.
        purpose 'avatar': the photo becomes a cartoon avatar (avatar_style, avatar_use) instead."""
        try:
            data = await self._hub_http('/kiosk/photo/start', {'device': self.cfg['device_id'], 'question': question,
                                                               'purpose': purpose})
        except Exception as e:
            log.warning('cannot start a photo question: %s', e)
            raise ValueError('连不上小麦网关') from e
        if not data.get('ok'):
            raise ValueError(data.get('error') or '没开成')
        self.photo = {'token': data['token'], 'url': data['url'], 'question': data['question'],
                      'expires': data['expires'], 'state': 'waiting', 'error': None, 'image': None,
                      'purpose': purpose, 'styles': data.get('styles') or [], 'style': None, 'preview': None,
                      'avatar_ready': data.get('avatar_ready', False),
                      # 有机身摄像头就用它（拍照问倒数后自动拍；形象、相册点快门拍，设计画布第 33 块），没有才出二维码
                      'camera': camera.available(), 'shooting': False, 'shots': []}
        if self.photo_task and not self.photo_task.done():
            self.photo_task.cancel()
        self.photo_task = asyncio.create_task(self._photo_poller(self.photo))
        self.screen.poke()
        self.publish_photo()
        log.info('photo question %r: waiting for the %s', data['question'], 'camera' if self.photo['camera'] else 'phone')
        return {'vision_ready': data.get('vision_ready', True), 'avatar_ready': data.get('avatar_ready', False),
                'camera': self.photo['camera']}

    def _camera_can_shoot(self, p):
        if not p or not p.get('camera') or p.get('shooting'):
            return False
        if p.get('purpose') == 'avatar':      # 形象：第 1 张以后同一个码接着收姿势，最多 looks.POSES 张
            return p['state'] in ('waiting', 'received') and len(p.get('shots') or []) < looks.POSES
        return p['state'] == 'waiting'

    async def camera_shoot(self):
        """用机身摄像头拍一张，像手机一样传给网关（/photo/<token>），后面照常：拍照问轮询拿答案；
        形象拍完点「好了」选画风；相册由轮询取回。"""
        p = self.photo
        if not self._camera_can_shoot(p):
            raise ValueError('现在没在等拍照')
        p['shooting'] = True
        self.publish_photo()
        try:
            jpeg = await self.camera.shoot()
            form = aiohttp.FormData()
            form.add_field('question', p['question'])
            form.add_field('photo', jpeg, filename='camera.jpg', content_type='image/jpeg')
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                async with s.post(f"{self.cfg['hub_http']}/photo/{p['token']}", data=form) as r:
                    data = await r.json(content_type=None)
            if not data.get('ok'):
                raise ValueError(data.get('error') or '没传上去')
            log.info('photo %s: shot with the camera (%d bytes)', p.get('purpose'), len(jpeg))
            if p.get('purpose') in ('avatar', 'album'):   # 下面一排小图；接着拍下一张
                PHOTOS.mkdir(parents=True, exist_ok=True)
                name = f"{int(time.time() * 1000)}-cam{len(p['shots'])}.jpg"
                (PHOTOS / name).write_bytes(jpeg)
                p['shots'] = p['shots'] + [f'/api/photos/{name}']
                p['shooting'] = False
                if p.get('purpose') == 'avatar' and p['state'] == 'waiting':
                    p['state'] = 'received'
                if p.get('purpose') == 'album':
                    p['received'] = len(p['shots'])
                if p.get('purpose') == 'avatar' and len(p['shots']) >= looks.POSES:
                    p['camera'] = False                  # 拍满了：去选画风
                self.publish_photo()
            return {}
        except Exception as e:
            log.warning('camera shot failed: %s', e)
            p['shooting'] = False
            self.publish_photo()
            raise ValueError(str(e) if isinstance(e, ValueError) else '没拍成，再试一次或者用手机拍') from e

    async def camera_done(self):
        """形象、相册用摄像头拍好了：形象去选画风（和手机拍的一样）；相册把还没取回的取回来，然后关上。"""
        p = self.photo
        if not p or not p.get('shots'):
            raise ValueError('还没拍')
        if p.get('purpose') == 'avatar':
            p['camera'] = False
            self.publish_photo()
            return {}
        if p.get('purpose') == 'album':
            try:
                v = await self._hub_http(f"/kiosk/photo/{p['token']}")
                await self._fetch_album(p, int(v.get('album_count') or 0))
            except Exception as e:
                log.warning('album: cannot fetch the last photos: %s', e)
            await self.photo_cancel()
        return {}

    async def camera_to_phone(self):
        """不用摄像头了（拍不清楚）：换回二维码，用手机拍。"""
        p = self.photo
        if p and p.get('camera'):
            p['camera'] = False
            self.publish_photo()
        return {}

    async def photo_cancel(self):
        p, self.photo = self.photo, None
        if p:
            try:
                await self._hub_http(f"/kiosk/photo/{p['token']}/cancel", {})
            except Exception:
                pass
        if self.photo_task and not self.photo_task.done():
            self.photo_task.cancel()
        self.publish_photo()

    async def _photo_poller(self, p):
        try:
            while self.photo is p:
                await asyncio.sleep(PHOTO_POLL)
                try:
                    v = await self._hub_http(f"/kiosk/photo/{p['token']}")
                except Exception as e:
                    log.warning('photo question: %s', e)
                    continue
                state = v.get('state') if v.get('ok') else 'expired'
                if state in ('received', 'done', 'generating', 'generated') and not p['image']:
                    p['image'] = await self._fetch_photo(p['token'])
                    p['question'] = v.get('question') or p['question']
                if p.get('purpose') == 'album' and (v.get('album_count') or 0) > p.get('album_got', 0):
                    await self._fetch_album(p, v['album_count'])
                    p['error'] = None
                    p['received'] = p.get('album_got', 0)
                    self.publish_photo()
                if state == 'generated' and not p['preview']:
                    p['preview'] = await self._fetch_photo(p['token'], avatar=True)
                    # 「原图」形象可以有 2～4 张：在听、在想、在说的样子（设计画布第 26 块）
                    p['poses'] = [p['preview']] + [await self._fetch_photo(p['token'], avatar=True, pose=i)
                                                   for i in range(1, min(int(v.get('poses') or 1), looks.POSES))]
                error = v.get('error') or (None if v.get('ok') else '二维码过期了')
                if state != p['state'] or error != p['error']:
                    p['state'], p['error'] = state, error
                    self.screen.poke()
                    self.publish_photo()
                if state == 'done' and p['purpose'] == 'ask':
                    await self._photo_answered(p, v.get('answer') or '')
                    return
                if state in ('error', 'expired', 'cancelled'):
                    if p.get('purpose') == 'album' and p.get('album_got'):
                        if self.photo is p:      # the album's code ran out after some photos: that's done
                            self.photo = None
                            self.publish_photo()
                        return
                    self.play('miss')
                    await asyncio.sleep(6)       # long enough to read why
                    if self.photo is p:
                        self.photo = None
                        self.publish_photo()
                    return
        except asyncio.CancelledError:
            pass

    async def _fetch_photo(self, token, avatar=False, pose=0):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
                async with s.get(f"{self.cfg['hub_http']}/kiosk/photo/{token}/{'avatar' if avatar else 'image'}"
                                 + (f'?pose={pose}' if pose else '')) as r:
                    if r.status != 200:
                        return None
                    data = await r.read()
            PHOTOS.mkdir(parents=True, exist_ok=True)
            name = f"{int(time.time())}-{re.sub(r'[^0-9A-Za-z_-]', '', token)[:10]}{'-av' if avatar else ''}{pose or ''}.jpg"
            (PHOTOS / name).write_bytes(data)
            return f'/api/photos/{name}'
        except Exception as e:
            log.warning('cannot fetch the photo: %s', e)
            return None

    async def avatar_start(self):
        # 没有百炼 Key 也能开始：「原图」不用 Key（拍自己的公仔）；选别的画风时网关会说要 Key
        return await self.photo_start('卡通形象', purpose='avatar')

    async def avatar_style(self, style):
        """Draw the received photo in this style (the hub's wanx-style-repaint; ~15 s)."""
        p = self.photo
        if not p or p.get('purpose') != 'avatar':
            raise ValueError('没有在生成形象')
        data = await self._hub_http(f"/kiosk/photo/{p['token']}/avatar", {'style': int(style)})
        if not data.get('ok'):
            raise ValueError(data.get('error') or '没开始画')
        p.update(state='generating', style=int(style), preview=None, error=None)
        self.publish_photo()
        return {}

    async def avatar_use(self):
        """Keep the generated picture as an avatar and switch to it."""
        p = self.photo
        if not p or not p.get('preview'):
            raise ValueError('还没画好')
        pngs = [(PHOTOS / u.rsplit('/', 1)[1]).read_bytes() for u in (p.get('poses') or [p['preview']]) if u]
        avatar = await self.make_avatar(pngs)
        self.photo = None
        self.publish_photo()
        return {'looks': await self.set_looks(avatar=avatar)}

    async def _photo_answered(self, p, answer):
        """Put the photo and the vision model's words in the conversation (as a card, shown when the
        hub echoes the request), then ask the chat model to answer from them (spoken; follow-ups work)."""
        self.photo = None
        self.publish_photo()
        self.photo_card = (p['question'], answer, [p['image']] if p['image'] else [])
        hhmm = datetime.datetime.now().strftime('%H:%M')
        await self.say(f"【拍照问 {hhmm}】我用{'小麦的摄像头' if p.get('camera') else '手机'}拍了张照片问：「{p['question']}」。看图模型看到的是：{answer}"
                       '\n请根据这些直接回答我，一两句话说清楚，不要提「看图模型」。')

    # ---- 断网兜底 (offline.py): a few commands without the hub ----

    def _offline_clip(self, name):
        path = offline.CLIPS / f'{name}.wav'
        try:
            return load_wav(path) if path.is_file() else None
        except Exception:
            return None

    def _play_clips(self, names):
        clips = [self._offline_clip(n) for n in names]
        if all(c is not None for c in clips):
            self.audio.player.trim(0)
            for c in clips:
                self.audio.player.push(c)
            return True
        self.play('miss')
        return False

    async def offline_start(self):
        """The hub didn't answer a wake: listen for the offline commands for a while."""
        self.offline_until = time.monotonic() + offline.WINDOW
        self.events.publish('toast', {'kind': 'error', 'text': '连不上小麦网关。现在可以直接说：' + '、'.join(offline.WORDS)
                                      + f'（{offline.WINDOW} 秒内）'})
        await self._rebuild_kws()
        self._play_clips(['hint'])
        if not getattr(self, '_offline_task', None) or self._offline_task.done():   # 一个窗口只要一个收尾任务
            self._offline_task = asyncio.create_task(self._offline_end())

    async def _offline_end(self):
        while time.monotonic() < self.offline_until:
            await asyncio.sleep(0.5)
        await self._rebuild_kws()

    async def offline_command(self, label):
        self.offline_until = time.monotonic() + offline.WINDOW   # another one may follow
        self.screen.poke()
        log.info('offline command: %s', label)
        if label in ('音量大一点', '音量小一点'):
            await self.set_volume(max(0, min(100, self.volume + (15 if label == '音量大一点' else -15))), 'voice')
            self._play_clips(['ok'])
        elif label == '现在几点':
            now = datetime.datetime.now()
            self.events.publish('toast', {'kind': 'info', 'text': f'现在 {now:%H:%M}'})
            self._play_clips(offline.time_clips(now.hour, now.minute))
        else:
            on = label == '打开所有灯'
            m = self.mijia
            lights = [c for c in (m.cards.values() if m and m.session else []) if c.get('kind') == 'light' and c.get('online')]
            if not lights:
                self._play_clips(['no_home'])
                return
            results = await asyncio.gather(*(m.control(c['id'], 'on' if on else 'off') for c in lights), return_exceptions=True)
            done = sum(1 for r in results if isinstance(r, dict) and r.get('ok'))
            self.events.publish('toast', {'kind': 'info', 'text': f"{'打开' if on else '关掉'}了 {done} 盏灯"})
            self._play_clips(['ok'] if done else ['no_home'])

    async def _offline_clips_loop(self):
        """While the hub answers, have it synthesise the offline answers once (kept on disk)."""
        await asyncio.sleep(60)
        offline.CLIPS.mkdir(parents=True, exist_ok=True)
        for name, words in offline.phrases().items():
            path = offline.CLIPS / f'{name}.wav'
            if path.is_file():
                continue
            wav = await self._speech(words)
            if not wav:
                return            # the hub is away: try again at the next start
            path.write_bytes(wav)
            await asyncio.sleep(1)
        log.info('offline answers ready')

    # ---- 家人声音 (the hub's core/utils/local_voiceprint.py): who is talking ----

    VOICE_SENTENCES = ('今天天气不错，我们下午带宝宝去公园散步吧。', '小麦小麦，帮我看看明天早上要不要带伞。',
                       '晚饭想吃番茄炒蛋，再做一个清炒西兰花。')

    async def voices_view(self):
        try:
            data = await self._hub_http('/kiosk/voiceprint?' + urllib.parse.urlencode({'device': self.cfg['device_id']}))
        except Exception:
            return {'available': False, 'people': [], 'sentences': self.VOICE_SENTENCES, 'error': '连不上小麦网关'}
        return {'available': data.get('available', False), 'people': data.get('people') or [],
                'sentences': self.VOICE_SENTENCES}

    async def voice_record_start(self):
        await self.wake_record_start(seconds=9.0)

    async def voice_name_stop(self):
        """The name said on the settings page -> {'name'} or {'error'}."""
        text = (await self._record_text('a family member\'s name')).strip().rstrip('。.！!？?，,')
        if not text:
            return {'error': '没听清，按住再说一次名字'}
        return {'name': text[:12]}

    async def voice_sample_stop(self, name, child=False):
        """A sentence read by this person -> the hub adds it to their voiceprint."""
        audio = self._record_audio()
        if audio is None:
            return {'error': '没听到声音，按住再念一次'}
        pcm = np.clip(audio * 32768, -32768, 32767).astype('<i2').tobytes()
        q = urllib.parse.urlencode({'device': self.cfg['device_id'], 'name': name, 'child': '1' if child else '0'})
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                async with s.post(f"{self.cfg['hub_http']}/kiosk/voiceprint/enroll?{q}", data=pcm) as r:
                    data = await r.json(content_type=None)
        except Exception as e:
            log.warning('voiceprint enroll failed: %s', e)
            return {'error': '连不上小麦网关，稍后再试'}
        if not data.get('ok'):
            return {'error': data.get('error') or '没录上'}
        self.events.publish('voices', await self.voices_view())
        return {'samples': data['samples']}

    async def voice_remove(self, name):
        data = await self._hub_http('/kiosk/voiceprint/remove', {'device': self.cfg['device_id'], 'name': name})
        if not data.get('ok'):
            raise ValueError(data.get('error') or '没删掉')
        view = await self.voices_view()
        self.events.publish('voices', view)
        return view

    # ---- 定时任务: at a time, ask the model to do something (weather, lists, Mijia…) ----

    def tasks_view(self):
        return {'tasks': [{**t, 'day_keys': recurrence.keys_for(t['days'])}
                          for t in self.cfg.get('tasks') or []], 'max': 20}

    async def task_add(self, time_, prompt, days='daily'):
        prompt = str(prompt or '').strip()
        if not prompt:
            raise ValueError('要说清楚到点做什么')
        if days not in ('daily', 'workdays', 'weekend', 'once'):
            raise ValueError('days 只能是 daily、workdays、weekend、once')
        hhmm = broadcast._time(time_)
        tasks = list(self.cfg.get('tasks') or [])
        if len(tasks) >= 20:
            raise ValueError('最多 20 个定时任务，先删掉一个')
        # 毫秒时间戳做 id；同一毫秒加两个（一句话里调两次工具）会重复，删一个就把两个都删了：往后挪到没用过的
        taken, n = {t['id'] for t in tasks}, int(time.time() * 1000)
        while f't{n}' in taken:
            n += 1
        task = {'id': f't{n}', 'time': hhmm, 'days': days, 'prompt': prompt[:300]}
        self.cfg['tasks'] = tasks + [task]
        config.save(tasks=self.cfg['tasks'])
        self.events.publish('tasks', self.tasks_view())
        return task

    async def task_delete(self, task_id):
        tasks = [t for t in self.cfg.get('tasks') or [] if t['id'] != task_id]
        if len(tasks) == len(self.cfg.get('tasks') or []):
            raise ValueError('没有这个定时任务')
        self.cfg['tasks'] = tasks
        if tasks:
            config.save(tasks=tasks)
        else:
            config.unset('tasks')
        self.events.publish('tasks', self.tasks_view())
        return self.tasks_view()

    def _due_tasks(self, now):
        out = []
        for t in self.cfg.get('tasks') or []:
            days = 'daily' if t['days'] == 'once' else t['days']
            one = {'items': [{'id': 'task', 'time': t['time'], 'days': days, 'on': True}]}
            for _item, key, at in broadcast.due(one, now, self.broadcast_fired):
                out.append((t, f"{key} {t['id']}", at))
        return [(t, k, at) for t, k, at in out if k not in self.broadcast_fired]

    async def _run_task(self, task):
        log.info('scheduled task %s: %s', task['time'], task['prompt'])
        if task['days'] == 'once':
            await self.task_delete(task['id'])
        self.screen.poke()
        self.play('report')
        await self.say(f"【定时任务 {task['time']}】{task['prompt']}（这是我之前让你定时做的事，现在到点了，直接做，"
                       '需要的话调用工具查最新的数据，说得简短）')

    # ---- 主动告警: Mijia leak / door sensors watched in the background ----

    def alerts_view(self):
        sensors = [c for c in (self.mijia.cards.values() if self.mijia else []) if {'leak', 'contact'} & set(c.get('feats') or {})]
        return {**self.cfg['alerts'], 'sensors': len(sensors), 'alert': self.alert}

    async def set_alerts(self, **changes):
        a = {**self.cfg['alerts'], **{k: bool(v) for k, v in changes.items() if k in ('leak', 'door_night', 'rack')}}
        self.cfg['alerts'] = a
        if a == config.DEFAULTS['alerts']:
            config.unset('alerts')
        else:
            config.save(alerts=a)
        self.events.publish('alerts', self.alerts_view())
        return self.alerts_view()

    async def clear_alert(self):
        self.alert = None
        self.events.publish('alerts', self.alerts_view())
        return self.alerts_view()

    async def _alert_loop(self):
        last = {}   # card id -> {'leak': bool, 'contact': bool}
        while True:
            await asyncio.sleep(60)
            try:
                m = self.mijia
                if not m or not m.session or m.state != 'ready':
                    continue
                cards = [c for c in m.cards.values() if {'leak', 'contact'} & set(c.get('feats') or {})]
                if not cards:
                    continue
                if not m.visible:     # the page polls while it is open
                    await asyncio.wait_for(m.poll(cards), 15)
                for c in cards:
                    v, before = c.get('values') or {}, last.get(c['id'])
                    now = {'leak': v.get('leak'), 'contact': v.get('contact')}
                    last[c['id']] = now
                    if before is None:
                        continue      # the first look only sets what "before" was
                    name = c.get('name') or '传感器'
                    if self.cfg['alerts'].get('leak') and now['leak'] is True and before['leak'] is not True:
                        await self._raise_alert(f'{name}检测到漏水', urgent=True)
                    if (self.cfg['alerts'].get('door_night') and self.sleeping and now['contact'] is False
                            and before['contact'] is True):
                        await self._raise_alert(f'{name}被打开了', urgent=False)
            except Exception:
                log.exception('mijia alerts')

    async def _raise_alert(self, text, urgent):
        log.warning('alert: %s', text)
        self.alert = {'text': text, 'time': time.time(), 'urgent': urgent}
        self.events.publish('alerts', self.alerts_view())
        dnd = self.dnd_active()
        if not dnd:
            self.screen.poke()
        self.notes, _ = daily.new_note(self.notes, '家里人', f'⚠ {text}', '小麦')
        daily.save_notes(self.notes)
        self.events.publish('notes', self.notes_view())
        if self.ring is None and not dnd:   # 勿扰：只记在首页和留言里
            self.play('report')
            await self._say_local(f'注意，{text}。' * (2 if urgent else 1))

    # ---- 接入网关上的服务：工作台和蓝牙灯（设计画布第 38 块；网关 core/integrations） ----

    async def refresh_integrations(self, fresh=False):
        q = {'device': self.cfg['device_id']}
        if fresh:
            q['fresh'] = '1'
        try:
            data = await self._hub_http('/kiosk/integrations?' + urllib.parse.urlencode(q))
        except Exception as e:
            log.info('integrations: %s', e)
            return self.integrations
        if data and data.get('ok'):
            data.pop('ok', None)
            data['at'] = time.time()
            self.integrations = data
            self.events.publish('integrations', data)
            await self._rack_alerts(data)
        return self.integrations

    async def set_integrations_visible(self, on):
        self.integ_visible = bool(on)
        if on:
            self._integ_wake.set()
        return {'visible': self.integ_visible}

    async def _integrations_loop(self):
        await asyncio.sleep(8)
        while True:
            await self.refresh_integrations()
            self._integ_wake.clear()
            try:
                await asyncio.wait_for(self._integ_wake.wait(), 15 if self.integ_visible else 60)
            except asyncio.TimeoutError:
                pass

    async def _rack_alerts(self, data):
        rack = data.get('rack_status')
        if not isinstance(rack, dict) or 'alerts' not in rack:
            return
        now = rack['alerts']
        self._rack_seen = {k: self._rack_seen.get(k, 0) + 1 for k in now}
        self._rack_told &= set(now)
        if not self.cfg['alerts'].get('rack'):
            return
        for key, text in now.items():
            if self._rack_seen[key] >= 2 and key not in self._rack_told:
                self._rack_told.add(key)
                await self._raise_alert(text, urgent=False)

    async def smarthub_act(self, ident, action, value=None):
        r = await self._hub_http('/kiosk/smarthub', {'device': self.cfg['device_id'], 'id': ident, 'action': action, 'value': value})
        if r and r.get('ok') and self.integrations and isinstance(self.integrations.get('smart_hub'), dict):
            devs = self.integrations['smart_hub'].get('devices') or []
            self.integrations['smart_hub']['devices'] = [r['device'] if d.get('id') == ident else d for d in devs]
            self.events.publish('integrations', self.integrations)
        return r

    # ---- 家居里的 Home Assistant（设计画布第 84 块；网关 core/integrations/hass.py） ----

    async def hass_view(self, fresh=False):
        q = urllib.parse.urlencode({'device': self.cfg['device_id'], **({'fresh': '1'} if fresh else {})})
        return await self._hub_http('/kiosk/hass?' + q)

    async def hass_control(self, entity, op, value=None):
        return await self._hub_http('/kiosk/hass/control', {'device': self.cfg['device_id'], 'entity': entity, 'op': op, 'value': value})

    async def set_plugin(self, name, on):
        """设备设置里「接入的服务」的开关（设计画布第 40 块）：改网关上这台设备的插件，只改这台；改完重新拉一次。"""
        r = await self._hub_http('/kiosk/plugin', {'device': self.cfg['device_id'], 'name': name, 'on': bool(on)})
        if r and r.get('ok'):
            await self.refresh_integrations()
        return r

    async def desk_command(self, op, ident):
        r = await self._hub_http('/kiosk/deskhub', {'device': self.cfg['device_id'], 'op': op, 'id': ident})
        if r and r.get('desk') is not None and self.integrations:
            self.integrations['desk_hub'] = r['desk']
            self.events.publish('integrations', self.integrations)
        return r

    # ---- 翻译模式 (the hub's prompt; the device listens longer) ----

    def translate_view(self):
        return dict(self.cfg['translate'])

    async def set_translate(self, enabled, a=None, b=None):
        t = {'enabled': bool(enabled), 'a': str(a or self.cfg['translate'].get('a') or '中文').strip()[:12],
             'b': str(b or self.cfg['translate'].get('b') or '英文').strip()[:12]}
        if t['enabled'] and t['a'] == t['b']:
            raise ValueError('两种语言不能一样')
        self.cfg['translate'] = t
        config.save(translate=t)
        await self._hub_http('/kiosk/prefs', {'device': self.cfg['device_id'], 'translate': t})
        self.events.publish('translate', self.translate_view())
        # the prompt is set per connection: reconnect once this reply has been played
        self.reconnect_after_reply = True
        if not self.in_turn() and self.state == 'idle':
            await self.hub.close()
            self.reconnect_after_reply = False
        return self.translate_view()

    def follow_up_seconds(self):
        """How long the mic stays open after a reply: longer in 翻译模式 (two people take turns)."""
        if self.cfg.get('translate', {}).get('enabled'):
            return 30
        s = self.cfg.get('follow_up_seconds')
        return s if s in FOLLOW_SECONDS else 10

    def open_page(self, page):
        """让页面打开某一页（语音、口令都用；页面上 wf.js 的 handlers.open_page）。"""
        if page == 'album':     # 「放相册」：对话结束后进待机页（设计画布第 66 块）
            self.album_show()
            return
        self.screen.poke()
        self.events.publish('open_page', {'page': page})

    # ---- 说完以后怎么听（设计画布第 52 块） ----

    def listen_scene(self):
        """场景自动换档：做菜、翻译、学习陪伴时每次都接着听；睡眠时段每句都要唤醒。"""
        if self.cfg.get('translate', {}).get('enabled'):
            return 'translate'
        if self.cooking:
            return 'cook'
        if self.study.enabled:
            return 'study'
        if self.sleeping:
            return 'sleep'
        return None

    def listen_view(self):
        mode = self.cfg.get('follow_up', 'question')
        return {'follow_up': mode if mode in FOLLOW_UPS else 'question', 'seconds': self.follow_up_seconds(),
                'lock': self.cfg.get('follow_lock', True) is not False, 'choices': list(FOLLOW_UPS),
                'seconds_choices': list(FOLLOW_SECONDS), 'scene': self.listen_scene()}

    def set_listen(self, follow_up=None, seconds=None, lock=None):
        changes = {}
        if follow_up is not None:
            if follow_up not in FOLLOW_UPS:
                raise ValueError('只能是 question、always 或 never')
            changes['follow_up'] = follow_up
        if seconds is not None:
            if seconds not in FOLLOW_SECONDS:
                raise ValueError('只能是 5、10 或 20 秒')
            changes['follow_up_seconds'] = seconds
        if lock is not None:
            changes['follow_lock'] = bool(lock)
        if changes:
            self.cfg.update(changes)
            config.save(**changes)
        view = self.listen_view()
        self.events.publish('listen', view)
        return view

    async def _after_playback(self, then):
        give_up = time.monotonic() + 8
        while self.audio.player.buffered() > 0.02 and time.monotonic() < give_up:
            await asyncio.sleep(0.05)
        await then()

    async def _reconnect_for_translate(self):
        self.reconnect_after_reply = False
        await self.hub.close()
        if self.cfg['translate']['enabled']:
            await asyncio.sleep(0.3)
            await self.wake('button', chimed=True)   # straight back to listening, on the new prompt

    # ---- 电台和助眠声 (media.py) ----

    def media_view(self):
        # 播放器第一次放的时候才建；在那之前设置页也要能列出电台和助眠声（以前是空的，屏幕上点不了）
        return self.media.view() if self.media else {'playing': None,
                                                     'stations': [{'id': k, 'name': v[0]} for k, v in media.STATIONS.items()],
                                                     'sounds': [{'id': k, 'name': v} for k, v in media.SOUNDS.items()],
                                                     'music': getattr(self, 'music_info', {'ready': False, 'sections': []}),
                                                     'modes': [{'id': k, 'name': v} for k, v in media.MODES.items()]}

    def _media_player(self):
        if self.media is None:
            self.media = media.Player(self.audio.background, on_change=self._media_changed,
                                      on_error=lambda t: self.events.publish('toast', {'kind': 'error', 'text': t}))
            self.media.stream_url = lambda sid: f"{self.cfg['hub_http']}/kiosk/media/stream/{urllib.parse.quote(sid, safe='')}"
            self.media.music_info = self.music_info
            self.media.video_info = self._video_info
            self.media.on_video = lambda on: self._video_hold('media', on)
            self.media.on_progress = lambda rec: bg.spawn(self._report_progress(rec), name='media-progress')
        return self.media

    def _media_changed(self, view):
        self.events.publish('media', view)
        now = view.get('playing') or {}
        if now.get('kind') == 'music' and now.get('id') != getattr(self, '_kid_played', None):
            self._kid_played = now.get('id')
            sec = now.get('section') or {}
            if sec.get('kid') or self.kids.get('enabled'):          # 儿童区的、儿童模式下放的：记给「孩子和学习」
                self.kid_report('played', title=now.get('name') or '', section=sec.get('name') or '')

    def _kids_block(self):
        """儿童模式过了限时、到了睡觉时间：屏幕上点也不放（设计画布第 58 块）。"""
        why = kids.blocked(self.kids, self.kids_seconds)
        if why:
            raise ValueError(kids.SAY_BEDTIME if why == 'bedtime' else kids.SAY_LIMIT)

    # ---- 媒体：歌、故事、英语、动画、菜谱视频 (media.py, 网关 core/agent/media.py; 设计画布第 58、60 块) ----

    def _media_query(self, **extra):
        """问网关时带上这台设备（网关看这一轮是不是孩子在说）和儿童模式（开着只给儿童区）。"""
        return urllib.parse.urlencode({'device': self.cfg['device_id'], 'kids': '1' if self.kids.get('enabled') else '0',
                                       **{k: v for k, v in extra.items() if v not in (None, '')}})

    async def refresh_music(self):
        """网关有没有接媒体库、有哪些分区（设置页、仪表盘的按钮用；儿童模式只有儿童区）。"""
        try:
            data = await self._hub_http('/kiosk/media?' + self._media_query())
        except Exception as e:
            log.info('media info from the hub: %s', e)
            return
        if data and data.get('ok'):
            info = {'ready': bool(data.get('ready')), 'sections': data.get('sections') or []}
            if info != self.music_info:
                self.music_info.clear()
                self.music_info.update(info)
                self.events.publish('media', self.media_view())

    async def _video_info(self, sid):
        data = await self._hub_http(f"/kiosk/media/info/{urllib.parse.quote(sid, safe='')}")
        return data if data and data.get('ok') else {'direct': True}

    async def _report_progress(self, rec):
        try:
            await self._hub_http('/kiosk/media/progress', {'device': self.cfg['device_id'], **rec})
        except Exception as e:
            log.info('media progress: %s', e)

    def video_event(self, event, at=None, duration=None):
        """网页里的 <video> 报：pos（放到第几秒）、ended、error。"""
        if self.media:
            self.media.video_report(event, at, duration)

    def _video_hold(self, who, on):
        """本机放视频、手机投屏：有一个在放就亮屏并保持（device.Screen.video）。"""
        held = self.__dict__.setdefault('_video_on', {})        # 谁要屏幕亮着：'media'（本机的视频）、'mirror'（投屏）
        held[who] = bool(on)
        self.screen.video(any(held.values()))

    def _mirror_changed(self, active, audio):
        """屏幕镜像开始 / 结束（mirror.py）：投屏时亮屏不熄；投屏或经它放声音时，本机的歌先停下让给手机。
        学到要用 H.265 时把它存进设置，下次开机直接用。"""
        self._video_hold('mirror', active)
        if active or audio:
            self._airplay_started()
        if self.airplay.mirror.h265 != (self.cfg.get('airplay') or {}).get('mirror_h265', False):
            config.save(airplay=self.airplay.saved())
            self.cfg['airplay'] = self.airplay.saved()

    def _airplay_started(self):
        """手机开始往这台投歌（AirPlay）：本机正在放的歌先暂停让给它，不然两首一起响（上游 issue #4）。不自动接着放：
        想听本机的说「继续」。"""
        p = self._media_player()
        if p.music_playing() and not (p.now or {}).get('paused'):
            log.info('airplay started: pausing the local music')
            bg.spawn(p.stop() if (p.now or {}).get('kind') == 'radio' else p.music_pause(), name='airplay-yield')

    async def music_control(self, action='play', query=None, tag=None, mode=None, minutes=None, section=None, lesson=None,
                            video=None):
        """self.music.play 和屏幕上的按钮。返回 {'success', 'response'}；'pass': True 表示这句不归这里管
        （没在放却说「暂停」、没找到、分区是空的、没接媒体库）：网关的常用口令就交给大模型。"""
        action = action or 'play'
        p = self._media_player()
        playing = p.music_playing()
        if action == 'cook_video':
            v = (self.cooking or {}).get('video')
            if not v:
                return {'success': False, 'pass': True, 'reason': '没在做菜，或者这道菜没有视频'}
            action, query, section = 'play', None, None
            now = await p.play_music([v], 0, 'loop', self.cooking['title'])
            return {'success': True, 'response': f"好，放{now['name']}。"}
        if action == 'play' or (action == 'resume' and not playing and (query or tag or section)):
            return await self._music_start(p, query, tag, mode, minutes, section, lesson, video)
        if action == 'stop':
            await p.stop()
            return {'success': True, 'response': '好，停了。'}
        if action == 'timer':
            if not playing:
                return {'success': False, 'pass': True, 'reason': '现在没在放'}
            p.music_timer(minutes)
            return {'success': True, 'response': f'好，{int(minutes)} 分钟后停。' if minutes else '好，不定时了。'}
        if not playing and action in ('pause', 'resume', 'next', 'prev') and self.airplay and self.airplay.view()['can_control']:
            # 本机没在放、手机在往这台投（AirPlay）：「暂停」「下一首」遥控手机（fubin0478/thinksmart-view 的 issue #4）
            if await self.airplay.control(action):
                return {'success': True, 'response': {'pause': '好，暂停了。', 'resume': '好，接着放。', 'next': '好，下一首。', 'prev': '好，上一首。'}[action]}
            return {'success': False, 'response': '手机没响应，在手机上点一下吧。'}
        if not playing:
            if action in ('pause', 'resume') and p.now and p.now.get('kind') == 'radio' and action == 'pause':
                await p.stop()                  # 电台没法暂停：停掉
                return {'success': True, 'response': '好，电台停了。'}
            return {'success': False, 'pass': True, 'reason': '现在没在放'}
        what = '集' if p.is_video() else '首'
        if action == 'next':
            now = await p.music_next()
            return {'success': True, 'response': f"下一{what}，{now['name']}。"}
        if action == 'prev':
            now = await p.music_prev()
            return {'success': True, 'response': f"好，{now['name']}。"}
        if action == 'pause':
            if p.now.get('paused'):
                return {'success': True, 'response': '已经暂停了，说「继续」接着放。'}
            await p.music_pause()
            return {'success': True, 'response': '好，暂停了。'}
        if action == 'resume':
            if not p.now.get('paused'):
                return {'success': False, 'pass': True, 'reason': '正在放，没有暂停'}
            self._kids_block()
            await p.music_resume()
            return {'success': True, 'response': '好，接着放。'}
        if action == 'mode':
            now = await p.music_mode(mode)
            return {'success': True, 'response': f"好，{media.MODES[now['mode']]}。"}
        if action == 'status':
            now = p.now
            return {'success': True, 'playing': now['name'], 'artist': now['artist'], 'paused': now['paused'],
                    'video': now.get('media') == 'video', 'mode': media.MODES[now['mode']], 'next': (now.get('next') or {}).get('name'),
                    'section': (now.get('section') or {}).get('name'), 'index': now['index'], 'count': now['count'],
                    'response': f"正在放{now['name']}" + (f"，{now['artist']}" if now['artist'] else '') + '。'}
        raise ValueError(f'不认识的操作：{action}')

    async def _music_start(self, p, query, tag, mode, minutes, section=None, lesson=None, video=None):
        if self.airplay and self.airplay.playing() and self.airplay.controllable():
            await self.airplay.control('pause')   # 要放本机的了：手机投过来的那首先暂停（上游 issue #4）
        if tag in ('kids', 'bedtime'):           # 58 块的说法
            section, tag = {'kids': 'songs', 'bedtime': 'stories'}[tag], None
        if query and not video and not section:
            # 「放雨声」「放东方广播」：先认助眠声和电台（说法和歌名撞了，它们优先；助眠声儿童模式睡觉时间也能放）
            sound = media.find_sound(query)
            if sound:
                now = await p.play_sound(sound, 30 if minutes is None else minutes)
                return {'success': True, 'response': f"好，开始放{now['name']}。"}
            self._kids_block()
            key = media.find_station(query)
            if key:
                now = await p.play_radio(key)
                return {'success': True, 'response': f"好，开始放{now['name']}。"}
        self._kids_block()
        if section and not query:
            path = f"/kiosk/media/section/{urllib.parse.quote(str(section), safe='')}?" + self._media_query(lesson=lesson, n=40)
        elif query:
            path = '/kiosk/media/find?' + self._media_query(q=query, n=30, section=section,
                                                            video={True: '1', False: '0'}.get(video))
        else:
            path = f"/kiosk/music/tag/{tag or 'any'}?n=40"
        try:
            data = await self._hub_http(path)
        except Exception as e:
            log.info('media: hub %s', e)
            return {'success': False, 'pass': True, 'reason': '网关连不上，放不了'}
        tracks = (data or {}).get('tracks') or []
        if not tracks:
            reason = (data or {}).get('error') or (f'媒体库里没找到「{query}」' if query else '没有能放的')
            return {'success': False, 'pass': True, 'reason': reason}
        sec = data.get('section') if isinstance(data.get('section'), dict) else None
        tail = f'，{int(minutes)} 分钟后停' if minutes else ''
        if sec:
            course = sec['play'] == 'course'
            now = await p.play_music(tracks, data.get('start') or 0, mode or 'loop', sec['name'], minutes, section=sec,
                                     at=data.get('at') or 0)
            if course and lesson:
                say = f"好，{sec['name']}第 {lesson} 个，{now['name']}{tail}。"
            elif course and data.get('at'):
                say = f"好，{sec['name']}接着上次的，{now['name']}{tail}。"
            elif course:
                say = f"好，{sec['name']}第 {data.get('lesson') or 1} 个，{now['name']}{tail}。"
            else:
                say = f"好，放{sec['name']}，第一{'集' if now.get('media') == 'video' else '首'}{now['name']}{tail}。"
        else:
            name = '' if query and data.get('match') == 'song' else (data.get('name') or '')
            now = await p.play_music(tracks, 0, mode or ('shuffle' if tag else 'loop'), name, minutes)
            if tag:
                say = f"好，随便放几首，第一首{now['name']}{tail}。"
            elif data.get('match') == 'artist':
                say = f"好，放{data.get('name')}的歌，第一首{now['name']}{tail}。"
            elif data.get('match') == 'album':
                say = f"好，放{data.get('name')}{tail}。"
            else:
                say = f"好，放{now['name']}{tail}。"
        log.info('media: %s → %d, first %s (%s)', query or section or tag, len(tracks), now['name'], now.get('media'))
        return {'success': True, 'response': say}

    async def _cook_video(self, title):
        """做菜模式（设计画布第 60 块）：网关「菜谱」分区里有这道菜的视频，步骤旁边就多一个「看视频」。"""
        try:
            data = await self._hub_http('/kiosk/media/find?' + self._media_query(q=title, n=1, section='recipes', video='1'))
        except Exception as e:
            log.info('cook video: %s', e)
            return
        tracks = (data or {}).get('tracks') or []
        if tracks and self.cooking and self.cooking['title'] == title:
            self.cooking['video'] = tracks[0]
            log.info('cook video for %r: %s', title, tracks[0]['title'])
            self.publish_cook()

    async def media_play(self, kind, name, minutes=None):
        if kind == 'radio':
            self._kids_block()
        p = self._media_player()
        if kind == 'radio':
            key = media.find_station(name)
            if not key:
                raise ValueError(f"没有「{name}」这个电台，能放的有：{'、'.join(v[0] for v in media.STATIONS.values())}")
            return await p.play_radio(key)
        key = media.find_sound(name)
        if not key:
            raise ValueError(f"助眠声只有：{'、'.join(media.SOUNDS.values())}")
        return await p.play_sound(key, 30 if minutes is None else minutes)

    async def media_stop(self):
        if self.media:
            await self.media.stop()
        return self.media_view()

    # ---- 场景口令和留言 (daily.py) ----

    def scenes_view(self):
        return {'scenes': self.cfg.get('scenes') or [], 'max': daily.MAX_SCENES}

    async def save_scene(self, name, steps):
        self.cfg['scenes'] = daily.save_scene(self.cfg.get('scenes') or [], name, steps)
        config.save(scenes=self.cfg['scenes'])
        self.events.publish('scenes', self.scenes_view())
        return self.scenes_view()

    async def delete_scene(self, name):
        scene = daily.find_scene(self.cfg.get('scenes') or [], name)
        if not scene:
            raise ValueError(f'没有「{name}」这个场景')
        self.cfg['scenes'] = [s for s in self.cfg['scenes'] if s is not scene]
        if self.cfg['scenes']:
            config.save(scenes=self.cfg['scenes'])
        else:
            config.unset('scenes')
        self.events.publish('scenes', self.scenes_view())
        return self.scenes_view()

    def notes_view(self):
        return {'notes': self.notes[::-1]}

    async def leave_note(self, to, text, sender=''):
        self.notes, note = daily.new_note(self.notes, to, text, sender)
        daily.save_notes(self.notes)
        self.screen.poke()
        self.events.publish('notes', self.notes_view())
        return note

    async def note_done(self, note_id):
        gone = next((x for x in self.notes if x['id'] == note_id), None)
        if gone and gone.get('board'):                   # 手机那边标「看过了」
            bg.spawn(self._hub_http('/kiosk/msgboard/seen', {'device': self.cfg['device_id'], 'id': gone['board']}))
        before = len(self.notes)
        self.notes = [n for n in self.notes if n['id'] != note_id]
        if len(self.notes) == before:
            raise ValueError('没有这条留言')
        daily.save_notes(self.notes)
        self.events.publish('notes', self.notes_view())
        return self.notes_view()

    # ---- 孩子和学习：学一学（kids.LEARN，设计画布第 34 块） ----

    async def learn(self, kind):
        text = kids.learn_prompt(kind, self.kids.get('age'))      # 先确认 kind 认得（不认得抛 ValueError）
        try:                    # 网关后台「孩子和学习」里改的字表、古诗、口算范围（设计画布第 61 块）；连不上用自带的
            data = await self._hub_http('/kiosk/kids/learn?' + urllib.parse.urlencode({'kind': kind, 'age': self.kids.get('age') or 6}))
            if (data or {}).get('text'):
                text = text.split('】', 1)[0] + '】' + data['text']
        except Exception as e:
            log.info('learn content from the hub: %s', e)
        self.kid_report('learn', learn=kind)
        self.screen.poke()
        await self.say(text)
        return {}

    # ---- 语音：这台设备回答用的声音（网关 /kiosk/voice，存在网关的按设备配置里，下一次连接生效） ----

    async def voice_view(self):
        return await self._hub_http('/kiosk/voice?' + urllib.parse.urlencode({'device': self.cfg['device_id']}))

    async def set_voice(self, voice):
        data = await self._hub_http('/kiosk/voice', {'device': self.cfg['device_id'], 'voice': voice})
        if not data.get('ok'):
            raise ValueError(data.get('error') or '没改成')
        return await self.voice_view()

    # ---- 复刻我的声音（设计画布第 50 块）：设备上念一段，交给网关 → 阿里云百炼复刻 ----
    CLONE_SECONDS = 20
    CLONE_MIN = 8
    CLONE_PASSAGE = ('今天天气不错，我们一起去公园散散步吧。回来的路上顺便买点水果，晚上做你最爱吃的番茄炒蛋。'
                     '小麦，记得提醒我明天早上七点起床哦。')
    clone_audio = None

    async def clone_record_start(self):
        self.clone_audio = None
        await self.wake_record_start(seconds=self.CLONE_SECONDS)

    def clone_record_stop(self):
        """念完了：录下的声音留着等起名字；返回秒数，太短、没声音时 ValueError。"""
        audio = self._record_audio()
        if audio is None:
            raise ValueError('没听到声音，再念一次')
        seconds = len(audio) / 16000
        if seconds < self.CLONE_MIN:
            raise ValueError(f'只录到 {seconds:.0f} 秒，念完整段（10–20 秒）')
        self.clone_audio = audio
        return {'seconds': round(seconds)}

    async def clone_upload(self, name):
        if self.clone_audio is None:
            raise ValueError('还没录')
        pcm = np.clip(self.clone_audio * 32768, -32768, 32767).astype('<i2').tobytes()
        buf = io.BytesIO()
        with wave.open(buf, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(pcm)
        q = urllib.parse.urlencode({'device': self.cfg['device_id'], 'name': name or ''})
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as s:
                async with s.post(f"{self.cfg['hub_http']}/kiosk/voice/clone?{q}", data=buf.getvalue()) as r:
                    data = await r.json(content_type=None)
        except Exception as e:
            log.warning('voice clone upload failed: %s', e)
            raise ValueError('连不上小麦网关，稍后再试')
        if not data.get('ok'):
            raise ValueError(data.get('error') or '没复刻成')
        self.clone_audio = None
        log.info('voice clone: %s sent (%s)', data['clone']['name'], data['clone']['voice_id'])
        return data['clone']

    async def note_read(self, note_id):
        n = next((x for x in self.notes if x['id'] == note_id), None)
        if not n:
            raise ValueError('没有这条留言')
        if n.get('audio') and n.get('board'):          # 手机录的语音：放原声
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                    url = f"{self.cfg['hub_http']}/kiosk/msgboard/audio/{n['board']}?" + urllib.parse.urlencode({'device': self.cfg['device_id']})
                    async with s.get(url) as r:
                        wav = await r.read() if r.status == 200 else None
            except Exception:
                wav = None
            if wav:
                await self._say_local(f"{n['from'] or '家里人'}的语音留言")
                await asyncio.sleep(0.2)
                self.audio.player.push(load_wav(io.BytesIO(wav)))
                return {}
        await self._say_local(f"{n['from'] + '给' if n['from'] else '这是给'}{n['to']}的留言：{n['text']}")
        return {}

    # ---- 清单 (the hub keeps them, so a phone can tick them off: core/utils/device_lists.py) ----

    async def refresh_lists(self):
        try:
            data = await self._hub_http('/kiosk/lists?' + urllib.parse.urlencode({'device': self.cfg['device_id']}))
        except Exception as e:
            log.info('no lists from the hub: %s', e)
            return self.lists
        if data and data.get('ok'):
            if (not self.lists or data['version'] != self.lists.get('version') or data.get('url_out') != self.lists.get('url_out')
                    or data.get('msg_url') != self.lists.get('msg_url')):
                self._set_lists(data)
        return self.lists

    LIST_KEYS = ('version', 'lists', 'scopes', 'url', 'url_out', 'msg_url', 'msg_url_out', 'devices', 'here_name')

    def _set_lists(self, data):
        self.lists = {k: data.get(k) for k in self.LIST_KEYS}
        self.events.publish('lists', self.lists)
        try:
            self._sync_list_alarms()
        except Exception:
            log.exception('list reminders')

    async def list_change(self, op, name, items=(), done=None, **extra):
        """清单的改动（设计画布第 76 块）。extra：scope、new_name、text、due、time、repeat、remind。"""
        data = await self._hub_http('/kiosk/lists', {'device': self.cfg['device_id'], 'op': op, 'name': name,
                                                     'items': list(items or []), 'done': done, **extra})
        if not data.get('ok'):
            raise ValueError(data.get('error') or '没改成')
        self._set_lists(data)
        return self.lists

    def _list_reminders(self, now=None):
        """清单里要在这台响铃的提醒 -> {key: (到点的时间, 念的话, 显示的字)}。key 记着是哪一项、哪一次、提前多少。"""
        now = now or time.time()
        me, out = self.cfg['device_id'], {}
        for name, items in ((self.lists or {}).get('lists') or {}).items():
            for x in items or []:
                r = x.get('remind') or {}
                if x.get('done') or not x.get('due') or r.get('mode') != 'ring':
                    continue
                where = r.get('where') or []
                if where and 'all' not in where and me not in where:
                    continue
                try:
                    at = datetime.datetime.fromisoformat(f"{x['due']}T{x.get('time') or '09:00'}")
                except ValueError:
                    continue
                for b in r.get('before') or [0]:
                    fire = at - datetime.timedelta(minutes=int(b))
                    if fire.timestamp() <= now:
                        continue
                    lead = '' if not b else f"（{'明天' if b == 1440 else f'{b // 1440} 天后' if b % 1440 == 0 else f'{b // 60} 小时后' if b % 60 == 0 else f'{b} 分钟后'}）"
                    out[f"list:{x['id']}:{fire.isoformat(timespec='minutes')}"] = (fire, f"提醒{lead}：{x['text']}", x['text'] + lead)
        return out

    def _sync_list_alarms(self):
        """把清单里要响铃的提醒排成这台的提醒（alarms.py）：响铃、再睡、断电后补响都和闹钟一样；划掉、改了的自动撤掉。"""
        if not alarms.clock_synced():
            return
        want = self._list_reminders()
        have = {i.get('src'): i for i in self.alarms.items if str(i.get('src') or '').startswith('list:')}
        changed = False
        now = time.time()
        for src, item in have.items():
            # 还没到点的才撤（划掉了、改了时间）；响过的留给闹钟自己收拾，「再睡 10 分钟」还找得到它
            if src not in want and (item.get('at') or 0) > now and not (self.ring and any(i['id'] == item['id'] for i in self.ring.items)):
                self.alarms.remove(item['id'])
                changed = True
        for src, (fire, say, label) in want.items():
            if src in have:
                continue
            try:
                item = self.alarms.create('reminder', label, say, None, date=fire.date().isoformat(), time=fire.strftime('%H:%M'))
            except ValueError as e:
                log.info('list reminder %s not set: %s', src, e)
                continue
            item['src'] = src
            self.alarms.save()
            bg.spawn(self._make_clip(item))
            changed = True
        if changed:
            self.publish_alarms()

    async def _lists_loop(self):
        while True:
            await self.refresh_lists()
            await self.refresh_msgboard()
            await asyncio.sleep(20)

    async def refresh_msgboard(self):
        """手机给屏幕的留言（网关 core/agent/msg_board.py，想法来自 fubin0478/thinksmart-view）：取来变成首页便签，「叮」一声。"""
        try:
            data = await self._hub_http('/kiosk/msgboard?' + urllib.parse.urlencode({'device': self.cfg['device_id']}))
        except Exception:
            return
        new = (data or {}).get('new') or []
        for m in new:
            text = m.get('text') or (f"🎤 语音留言 {m.get('seconds') or ''} 秒" + (f"：{m['transcript']}" if m.get('transcript') else ''))
            self.notes, note = daily.new_note(self.notes, '家里人', text, m.get('from') or '手机')
            note['board'] = m['id']
            if m.get('audio'):
                note['audio'] = True
        if new:
            daily.save_notes(self.notes)
            self.events.publish('notes', self.notes_view())
            if not self.dnd_active():
                self.screen.poke()
                if self.ring is None:
                    self.play('report')

    # ---- 做菜模式 (cook.py): one step per screen, voice commands recognised here ----

    def cook_view(self):
        c = self.cooking
        if not c:
            return {'on': False}
        step = c['steps'][c['i']]
        v = c.get('video')
        return {'on': True, 'title': c['title'], 'steps': c['steps'], 'i': c['i'], 'minutes': cook.minutes(step),
                'video': {'id': v['id'], 'title': v['title'], 'cover': v.get('cover') or ''} if v else None}

    def publish_cook(self):
        self.events.publish('cook', self.cook_view())

    async def cook_start(self, card_id=None, read=True):
        """Cook from this card (None: the newest card with numbered steps). read=False: the caller says
        the first step (the voice tool puts it in the hub's reply, which would talk over ours)."""
        if card_id is None:
            card = next((m for m in reversed(self.cards) if cook.steps((m.get('card') or {}).get('markdown'))), None)
        else:
            card = next((m for m in self.cards if str(m.get('id')) == str(card_id)), None)
        if not card:
            raise ValueError('找不到这张菜谱')
        found = cook.steps((card.get('card') or {}).get('markdown'))
        if not found:
            raise ValueError('这张卡片里没有编号的步骤')
        first = self.cooking is None
        self.cooking = {'title': card['text'], 'steps': found, 'i': 0, 'touched': time.monotonic()}
        if first:
            await self._rebuild_kws()
        log.info('cooking %r: %d steps', card['text'], len(found))
        self.publish_cook()
        bg.spawn(self._cook_video(card['text']), name='cook-video')
        if read:
            await self._read_step()
        return self.cook_view()

    async def cook_stop(self):
        if not self.cooking:
            return {'on': False}
        self.cooking = None
        await self._rebuild_kws()
        log.info('cooking mode ended')
        self.publish_cook()
        return {'on': False}

    async def cook_go(self, by=0, to=None):
        c = self.cooking
        if not c:
            raise ValueError('没在做菜模式')
        i = c['i'] + int(by) if to is None else int(to)
        if not 0 <= i < len(c['steps']):
            if i >= len(c['steps']):
                await self._say_local('已经是最后一步了，做好啦。')
            return self.cook_view()
        c['i'], c['touched'] = i, time.monotonic()
        self.publish_cook()
        await self._read_step()
        return self.cook_view()

    async def cook_timer(self):
        c = self.cooking
        m = c and cook.minutes(c['steps'][c['i']])
        if not m:
            raise ValueError('这一步没有要计时的')
        await self.create_alarm('timer', label=f"{c['title']} 第 {c['i'] + 1} 步", seconds=int(m * 60))
        await self._say_local(f'好，{m:g} 分钟倒计时开始了。')
        return self.cook_view()

    async def cook_word(self, label):
        self.screen.poke()
        try:
            if label == '下一步':
                await self.cook_go(1)
            elif label == '上一步':
                await self.cook_go(-1)
            elif label == '再说一遍':
                await self._read_step()
            elif label == '开始计时':
                await self.cook_timer()
            elif label == '退出做菜':
                await self.cook_stop()
                await self._say_local('好，退出做菜模式。')
            elif label == '看视频':                 # 菜谱分区里有这道菜的视频（设计画布第 60 块）
                r = await self.music_control('cook_video')
                if not r.get('success'):
                    await self._say_local('这道菜没有找到视频。')
        except ValueError as e:
            await self._say_local(str(e))

    async def _read_step(self):
        c = self.cooking
        if c:
            await self._say_local(f"第 {c['i'] + 1} 步，{c['steps'][c['i']]}")

    async def _say_local(self, text):
        """Say a short sentence without a conversation (the hub only synthesises it)."""
        wav = await self._speech(text)
        if wav:
            self.audio.player.trim(0)
            self.audio.player.push(load_wav(io.BytesIO(wav)))

    async def _cook_loop(self):
        while True:
            await asyncio.sleep(30)
            c = self.cooking
            if c and time.monotonic() - c['touched'] > cook.IDLE_SECONDS:
                log.info('cooking mode idle for %d minutes: ending it', cook.IDLE_SECONDS // 60)
                await self.cook_stop()

    # ---- 待机页 and the family album ----

    def standby_settings(self):
        return {**config.DEFAULTS['standby'], **self.cfg['standby']}

    def standby_view(self):
        s = self.standby_settings()
        photos = sorted(ALBUM.glob('*.jpg'), key=lambda p: p.stat().st_mtime, reverse=True) if ALBUM.is_dir() else []
        local = [{'u': f'/api/album/{p.name}', 'p': None} for p in photos]
        ha = getattr(self, 'hub_album', None)
        hub = ha.show() if ha and s['source'] == 'hub' else []
        if s['source'] == 'hub' and s['order'] == 'shuffle':
            first = [x for x in hub if x['otd']]
            rest = [x for x in hub if not x['otd']]
            random.Random(datetime.date.today().isoformat()).shuffle(rest)
            hub = first + rest
        show = [] if s['source'] == 'none' else hub or local   # 网关的还没取到时先放本机的
        return {**s, 'album': s['source'] != 'none', 'choices': STANDBY_MINUTES, 'near_choices': STANDBY_NEAR, 'photos': [x['u'] for x in local], 'max': ALBUM_MAX,
                'show': show, 'hub': {'albums': ha.albums, 'count': len(ha.cached()), 'total': ha.total, 'synced': int(ha.synced)} if ha else None,
                'want': getattr(self, 'album_want', 0)}

    def publish_standby(self):
        self.events.publish('standby', self.standby_view())

    async def set_standby(self, enabled=None, minutes=None, album=None, near=None, **more):
        s = self.standby_settings()
        if near is not None:
            if near not in STANDBY_NEAR:
                raise ValueError('有人走近时只能是：' + '、'.join(STANDBY_NEAR.values()))
            s['near'] = near
        if enabled is not None:
            s['enabled'] = bool(enabled)
        if album is not None:     # 老的开关：关了就是不放照片
            more.setdefault('source', 'hub' if album else 'none')
        changed = hub_album.clean(more)
        if changed:
            s.update(changed)
            s['album'] = s['source'] != 'none'
            s['updated'] = int(time.time())
        if minutes is not None:
            if int(minutes) not in STANDBY_MINUTES:
                raise ValueError(f"只能是 {'、'.join(map(str, STANDBY_MINUTES))} 分钟")
            s['minutes'] = int(minutes)
        self.cfg['standby'] = s
        if {k: v for k, v in s.items() if k != 'updated'} == {k: v for k, v in config.DEFAULTS['standby'].items() if k != 'updated'}:
            config.unset('standby')
        else:
            config.save(standby=s)
        self.publish_standby()
        if changed and getattr(self, 'hub_album', None):
            bg.spawn(self.hub_album.push(s))
        return self.standby_view()

    async def _near_loop(self):
        """接近传感器在待机页开着时（或熄屏时）看到有人走近：系统层写 near_at，这里转给页面（「有人走近时」去选好的那页）。"""
        last = (proximity_status() or {}).get('near_at') or 0
        while True:
            await on_beat(0.5)
            at = (proximity_status() or {}).get('near_at') or 0
            if at and at != last:
                last = at
                if time.time() - at < 5:
                    self.events.publish('near', {'at': at})

    async def _album_loop(self):
        """网关的家庭相册：10 分钟同步一次；改了设置、后台点了「收进相册」时提前。"""
        await asyncio.sleep(20)
        while True:
            try:
                newer = await self.hub_album.sync(self.standby_settings())
                if newer:
                    s = {**self.standby_settings(), **newer}
                    s['album'] = s['source'] != 'none'
                    self.cfg['standby'] = s
                    config.save(standby=s)
                    log.info('standby settings from the hub: %s', newer)
                self.publish_standby()
            except Exception as e:
                log.info('album sync: %s', e)
            self.hub_album.kick.clear()
            try:
                await asyncio.wait_for(self.hub_album.kick.wait(), hub_album.SYNC_EVERY)
            except asyncio.TimeoutError:
                pass

    async def _dark_loop(self):
        """息屏了（背光降到 10，这块屏还看得见）就告诉页面：停掉装饰动画省电，时间和内容照常更新；亮回来再开。"""
        if not BACKLIGHT.exists():
            return
        while True:
            try:   # idle-blanker 0.2.17 起写状态文件（熄屏后的亮度能调了，不能再看背光是不是 10）
                dark = bool(json.loads(STATE_PATH.read_text())['blanked'])
            except (OSError, ValueError, KeyError, TypeError):
                try:
                    dark = int(BACKLIGHT.read_text().strip() or 0) <= DARK_LEVEL
                except (OSError, ValueError):
                    dark = self.dark
            if dark != self.dark:
                self.dark = dark
                self.events.publish('dark', {'dark': dark})
            await on_beat(0.2)

    def album_now_set(self, pid):
        self.album_now = pid if isinstance(pid, str) and hub_album.ID.fullmatch(pid) else None

    def album_info(self):
        """「这张是哪年的」：待机页正在放的那张。"""
        p = self.hub_album.info(self.album_now) if self.album_now else None
        if not p:
            return {'success': False, 'reason': '现在没在放网关相册里的照片'}
        out = {'success': True, 'albums': p.get('albums') or []}
        if p.get('taken'):
            t = datetime.datetime.fromtimestamp(p['taken'])
            out['taken'] = f'{t.year} 年 {t.month} 月 {t.day} 日'
            out['years_ago'] = datetime.date.today().year - t.year
        else:
            out['taken'] = '照片里没记拍摄时间'
        return out

    async def album_hide_now(self):
        """「别放这张了」：这台设备以后跳过它，马上换下一张。"""
        pid = self.album_now
        if not pid:
            return {'success': False, 'reason': '现在没在放网关相册里的照片'}
        try:
            await self.hub_album.hide(pid)
        except Exception as e:
            log.info('album hide: %s', e)
        self.album_now = None
        self.publish_standby()
        self.events.publish('album_next', {})
        return {'success': True}

    def album_show(self):
        """「放相册」：对话一结束就进待机页（open_page 'album'）。"""
        self.album_want = int(time.time() * 1000)
        self.publish_standby()

    async def album_start(self):
        r = await self.photo_start('家庭相册', purpose='album')
        return r

    async def album_delete(self, name):
        if not re.fullmatch(r'[0-9A-Za-z_-]{1,60}\.jpg', name or ''):
            raise ValueError('没有这张照片')
        (ALBUM / name).unlink(missing_ok=True)
        self.publish_standby()
        return self.standby_view()

    async def _fetch_album(self, p, count):
        """Copy the album photos the phone sent so far (p['album_got'] of count) into ALBUM."""
        async with self.album_lock:     # 轮询和摄像头「完成」可能同时取：不重复取同一张
            await self._fetch_album_locked(p, count)

    async def _fetch_album_locked(self, p, count):
        got = p.setdefault('album_got', 0)
        while got < count:
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                    async with s.get(f"{self.cfg['hub_http']}/kiosk/photo/{p['token']}/album/{got}") as r:
                        if r.status != 200:
                            break
                        data = await r.read()
            except Exception as e:
                log.warning('cannot fetch an album photo: %s', e)
                break
            ALBUM.mkdir(parents=True, exist_ok=True)
            (ALBUM / f"{int(time.time() * 1000)}-{got}.jpg").write_bytes(data)
            got += 1
        p['album_got'] = got
        old = sorted(ALBUM.glob('*.jpg'), key=lambda x: x.stat().st_mtime, reverse=True)[ALBUM_MAX:] if ALBUM.is_dir() else []
        for x in old:
            x.unlink(missing_ok=True)
        self.publish_standby()

    # ---- 儿童模式 (kids.py): the hub makes the answers child-friendly, the limits are kept here ----

    def kids_view(self):
        return {**self.kids, 'used_minutes': int(self.kids_seconds // 60),
                'week': kids.week(datetime.date.today().isoformat()),
                'blocked': kids.blocked(self.kids, self.kids_seconds)}

    def publish_kids(self):
        self.events.publish('kids', self.kids_view())

    async def set_kids(self, **changes):
        """Change the kids setting (page; by voice only enabled=True). bedtime_shift/minutes_step move
        those by the page's ± buttons. ValueError for anything invalid."""
        if changes.get('bedtime_shift'):
            changes['bedtime'] = kids.shift_time(self.kids['bedtime'] or '20:30', int(changes.pop('bedtime_shift')))
        changes.pop('bedtime_shift', None)
        if changes.get('minutes_step'):
            changes['daily_minutes'] = max(0, min(600, self.kids['daily_minutes'] + int(changes.pop('minutes_step'))))
        changes.pop('minutes_step', None)
        self.kids = kids.normalize(self.kids, changes)
        if self.kids == kids.DEFAULT:
            config.unset('kids')
        else:
            config.save(kids=self.kids)
        log.info('kids mode: %s', self.kids)
        self.publish_kids()
        await self._sync_prefs()
        return self.kids_view()

    async def _sync_prefs(self):
        """Tell the hub (data/device_prefs.json): next connection uses the kids prompt and voice. The hub keeps
        the family's limits too (孩子和学习, 设计画布第 61 块): ours are now the newest, remember its time."""
        try:
            data = await self._hub_http('/kiosk/prefs', {'device': self.cfg['device_id'], 'kids': self.kids})
            self._kids_synced(((data or {}).get('kids') or {}).get('updated'))
            if self.hub.connected and not self.in_turn():
                await self.hub.close()   # the prompt and the voice are set per connection
            return True
        except Exception as e:
            log.warning('could not tell the hub the kids setting: %s', e)
            return False

    def _kids_synced(self, updated):
        if isinstance(updated, (int, float)) and updated > (self.cfg.get('kids_synced') or 0):
            self.cfg['kids_synced'] = updated
            config.save(kids_synced=updated)

    async def refresh_kids(self):
        """网关后台「孩子和学习」改了儿童模式（全家的限时、睡觉时间、声音，这台开不开、几岁）：比上次用的新就照它的。
        设备设置页上改的走 _sync_prefs，网关记成最新的；谁新听谁的。"""
        try:
            data = await self._hub_http('/kiosk/kids?' + urllib.parse.urlencode({'device': self.cfg['device_id']}))
        except Exception as e:
            log.info('kids from the hub: %s', e)
            return False
        gw = (data or {}).get('kids') or {}
        updated = gw.get('updated') or 0
        if not data.get('ok') or updated <= (self.cfg.get('kids_synced') or 0):
            return False
        try:
            new = kids.normalize(self.kids, {k: gw[k] for k in ('enabled', 'age', 'daily_minutes', 'bedtime', 'voice') if k in gw})
        except ValueError as e:
            log.warning('kids from the hub not usable: %s', e)
            return False
        self._kids_synced(updated)
        if new == self.kids:
            return False
        log.info('kids mode from the hub: %s', new)
        prompt_changed = (new['enabled'], new['voice'], new['age']) != (self.kids['enabled'], self.kids['voice'], self.kids['age'])
        self.kids = new
        if new == kids.DEFAULT:
            config.unset('kids')
        else:
            config.save(kids=new)
        self.publish_kids()
        if prompt_changed and self.hub.connected and not self.in_turn():
            await self.hub.close()     # the prompt and the voice are set per connection
        return True

    def kid_report(self, kind, **value):
        """报给网关「孩子和学习」的记录（只有分钟数、次数和名字）；网关连不上就算了。"""
        bg.spawn(self._kid_report(kind, value), name='kid-report')

    async def _kid_report(self, kind, value):
        try:
            await self._hub_http('/kiosk/kids/report', {'device': self.cfg['device_id'], 'kind': kind, **value})
        except Exception as e:
            log.info('kid report (%s): %s', kind, e)

    async def kids_refuse(self):
        """In kids mode past a limit: say why (no hub connection). True when the wake was refused."""
        why = kids.blocked(self.kids, self.kids_seconds)
        if not why:
            return False
        log.info('kids mode: wake refused (%s)', why)
        clip = self.kids_clips.get(why)
        if clip is None:
            wav = await self._speech(kids.SAY_BEDTIME if why == 'bedtime' else kids.SAY_LIMIT)
            if wav:
                clip = self.kids_clips[why] = load_wav(io.BytesIO(wav))
        self.screen.poke()
        self.events.publish('toast', {'kind': 'info', 'text': kids.SAY_BEDTIME if why == 'bedtime' else kids.SAY_LIMIT})
        if clip is not None:
            self.audio.player.push(clip)
        else:
            self.play('miss')
        return True

    async def _kids_loop(self):
        synced = False
        while True:
            await asyncio.sleep(5)
            try:
                if not synced:
                    synced = await self._sync_prefs()
                today = datetime.date.today().isoformat()
                if getattr(self, '_kids_day', today) != today:
                    self.kids_seconds = 0.0
                    self.publish_kids()
                self._kids_day = today
                m = self.media
                watching = bool(m and m.is_video() and not m.now.get('paused'))
                if self.kids['enabled'] and watching and self.state not in ('listening', 'thinking', 'speaking'):   # 看视频也算孩子的时间（设计画布第 60 块；说话时下面算过了）
                    before = int(self.kids_seconds // 60)
                    self.kids_seconds += 5
                    kids.save_usage(today, self.kids_seconds)
                    if int(self.kids_seconds // 60) != before:
                        self.publish_kids()
                why = kids.blocked(self.kids, self.kids_seconds) if self.kids['enabled'] else None
                if m and m.now and ((why == 'bedtime' and m.now.get('kind') in ('music', 'radio')) or (why and watching)):
                    log.info('kids mode: %s, media stopped', why)
                    await m.stop()                   # 到睡觉时间歌停下（助眠声照放）；过了限时视频停下
                    self.events.publish('toast', {'kind': 'info', 'text': '到睡觉时间了，先停下吧' if why == 'bedtime' else '今天看得够多啦，明天再看吧'})
                if self.kids['enabled'] and self.state in ('listening', 'thinking', 'speaking'):
                    before = int(self.kids_seconds // 60)
                    self.kids_seconds += 5
                    kids.save_usage(today, self.kids_seconds)
                    if int(self.kids_seconds // 60) != before:
                        self.publish_kids()
                if self.kids['enabled'] and int(self.kids_seconds // 300) != getattr(self, '_kid_talk_reported', -1):
                    self._kid_talk_reported = int(self.kids_seconds // 300)     # 每多 5 分钟报一次今天聊了多久
                    self.kid_report('talk', seconds=round(self.kids_seconds), date=today)
            except Exception:
                log.exception('kids mode')

    # ---- 外观: theme, avatar, home blocks (looks.py) and the home page's weather ----

    def looks_view(self):
        return looks.view(self.cfg)

    async def set_looks(self, theme=None, avatar=None, blocks=None, move=None, toggle=None, layout=None,
                        dash_default=None, dash_move=None, dash_toggle=None):
        """Change the looks (page or voice). move={'id', 'by': -1|1} reorders a block; toggle=id flips it.
        ValueError for anything invalid."""
        changes = {}
        if theme is not None:
            changes['theme'] = looks.normalize_theme(theme)
        if avatar is not None:
            changes['avatar'] = looks.normalize_avatar(avatar)
            if changes['avatar'].startswith('pack:'):      # 外观里光球后面列最近用过的形象库款式
                changes['avatar_recent'] = looks.remember_recent(self.cfg.get('avatar_recent'), changes['avatar'])
        if layout is not None:
            changes['layout'] = looks.normalize_layout(layout)
        if dash_default is not None:
            changes['dash_default'] = looks.normalize_dash_tab(dash_default)
        if dash_move or dash_toggle:        # 仪表盘首页的卡片：排序、开关（和首页内容同一套做法）
            cards = looks.normalize_blocks(self.cfg.get('dash_cards'), looks.DASH_CARDS)
            ids = [b for b, _ in cards]
            target = (dash_move or {}).get('id') if dash_move else dash_toggle
            if target not in ids:
                raise ValueError('没有这张卡片')
            i = ids.index(target)
            if dash_move:
                cards.insert(max(0, min(len(cards) - 1, i + int(dash_move.get('by') or 0))), cards.pop(i))
            else:
                cards[i][1] = not cards[i][1]
            changes['dash_cards'] = cards
        order = looks.normalize_blocks(blocks if blocks is not None else self.cfg['home_blocks'])
        if move:
            ids = [b for b, _ in order]
            if move.get('id') not in ids:
                raise ValueError('没有这个首页内容')
            i = ids.index(move['id'])
            j = max(0, min(len(order) - 1, i + int(move.get('by') or 0)))
            order.insert(j, order.pop(i))
        if toggle:
            hit = [b for b in order if b[0] == toggle]
            if not hit:
                raise ValueError('没有这个首页内容')
            hit[0][1] = not hit[0][1]
        if blocks is not None or move or toggle:
            changes['home_blocks'] = order
        self.cfg.update(changes)
        for key, value in changes.items():
            if value == config.DEFAULTS[key]:
                config.unset(key)
            else:
                config.save(**{key: value})
        if changes:
            log.info('looks: %s', changes)
        view = self.looks_view()
        self.events.publish('looks', view)
        return view

    async def refresh_today(self):
        try:
            data = await self._hub_http('/kiosk/today?' + urllib.parse.urlencode({'device': self.cfg['device_id']}))
        except Exception as e:
            log.info('no weather for the home page: %s', e)
            return
        if data and data.get('ok'):
            today = {k: data.get(k) for k in ('lunar', 'weather', 'weather_error')}
            old = (self.today or {}).get('weather')
            # _at 用单调时钟：开机后系统时间会跳一下，按墙上时间算「几分钟前」会错，甚至把上一次的当成过期
            if not today['weather'] and old and old.get('_at') is not None and time.monotonic() - old['_at'] < 12 * 3600:
                # 网关这次没取到（天气服务偶尔超时）：接着显示上一次的，标上是几分钟前的，不让首页、待机页的天气消失
                today['weather'] = dict(old, stale_min=int((time.monotonic() - old['_at']) // 60))
            elif isinstance(today['weather'], dict):
                today['weather'] = dict(today['weather'], _at=time.monotonic() - 60 * (today['weather'].get('stale_min') or 0))
            today['holiday'] = cn_workday.holiday(datetime.date.today())
            self.today = today
            self.events.publish('today', self.today)
            if self.airplay:
                await self.airplay.set_device_name(data.get('device_name') or '')

    async def refresh_radio(self):
        """网关后台「外部服务」里的电台清单（设计画布第 56 块）；连不上就照旧。"""
        try:
            data = await self._hub_http('/kiosk/radio')
        except Exception as e:
            log.info('radio list from the hub: %s', e)
            return
        if data and data.get('ok') and media.set_stations(data.get('stations')):
            log.info('radio stations: %s', '、'.join(v[0] for v in media.STATIONS.values()))
            self.events.publish('media', self.media_view())

    async def _today_loop(self):
        last_theme = None
        month = datetime.date.today().replace(day=1)
        while True:
            await self.refresh_today()
            await self.refresh_radio()
            await self.refresh_kids()
            await self.refresh_music()
            for i in range(40):              # 20 minutes; the 'auto' theme is checked every 30 s
                w = (self.today or {}).get('weather')
                if i == 4 and (not w or w.get('stale_min')):
                    break                    # no weather, or only an old one: ask again after 2 minutes
                await asyncio.sleep(30)
                first = datetime.date.today().replace(day=1)
                if first != month:
                    month = first
                    self.events.publish('calendar', recurrence.calendar_view(first))
                theme = looks.theme_now(self.cfg['theme'])
                if theme != last_theme:
                    last_theme = theme
                    self.events.publish('looks', self.looks_view())

    async def make_avatar(self, png):
        """Keep a generated avatar (PNG bytes, or a list: the idle picture then the listening, thinking and
        speaking ones) -> its id. At most looks.PHOTO_MAX: the oldest goes."""
        pngs = png if isinstance(png, list) else [png]
        looks.PHOTO_DIR.mkdir(parents=True, exist_ok=True)
        name = f'a{int(time.time())}'
        (looks.PHOTO_DIR / f'{name}.png').write_bytes(pngs[0])
        if len(pngs) > 1:
            looks.POSE_DIR.mkdir(parents=True, exist_ok=True)
            for i, data in enumerate(pngs[1:looks.POSES], 1):
                (looks.POSE_DIR / f'{name}-{i}.png').write_bytes(data)
        for old in looks.photo_avatars()[looks.PHOTO_MAX:]:
            looks.remove_photo(old['id'][6:])
        self.events.publish('looks', self.looks_view())
        return f'photo:{name}'

    async def delete_avatar(self, avatar_id):
        if not avatar_id.startswith('photo:') or not looks.PHOTO_NAME.match(avatar_id[6:]):
            raise ValueError('只能删用照片生成的形象')
        looks.remove_photo(avatar_id[6:])
        if self.cfg['avatar'] == avatar_id:
            return await self.set_looks(avatar='orb')
        view = self.looks_view()
        self.events.publish('looks', view)
        return view

    # ---- home address and weather broadcasts (broadcast.py) ----

    def broadcast_view(self):
        items = self.broadcast['items']
        return {'items': [{**it, 'about': broadcast.about(it['time']), 'text': broadcast.item_text(it),
                           'day_keys': recurrence.keys_for(it['days']), 'label': broadcast.label(it['time'])} for it in items],
                'home': self.home, 'text': broadcast.describe(self.broadcast), 'max': broadcast.MAX_ITEMS,
                'step': broadcast.STEP_MINUTES, 'what': broadcast.WHAT, 'new': broadcast.NEW_ITEM}

    def publish_broadcast(self):
        self.events.publish('broadcast', self.broadcast_view())

    async def set_broadcast(self, **op):
        """定时播报（设计画布第 82 块）：{'add': 条}、{'update': id, 改的字段…}、{'delete': id}、{'all': 开关}、
        {'shift': {'id', 'minutes'}}（时间提前、推后）。ValueError for anything invalid."""
        move = op.pop('shift', None)
        if move:
            it = broadcast.find(self.broadcast, move.get('id') or move.get('time'))
            if not it:
                raise ValueError('没有这条播报')
            op = {'update': it['id'], 'time': broadcast.shift(it['time'], int(move.get('minutes') or 0))}
        self.broadcast = broadcast.apply(self.broadcast, op)
        config.save(broadcast=self.broadcast)
        log.info('timed broadcasts: %s', broadcast.describe(self.broadcast))
        self.publish_broadcast()
        return self.broadcast_view()

    async def home_record_start(self):
        await self.wake_record_start(seconds=6.0)

    async def home_record_stop(self):
        """Recognise the address said and look it up -> {'heard', 'place'} or {'heard', 'error'}."""
        text = (await self._record_text('home address')).strip().rstrip('。.！!？?，,')
        if not text:
            return {'heard': '', 'error': '没听清，按住再说一次'}
        return await self.find_place(text)

    async def find_place(self, text):
        try:
            data = await self._hub_http('/kiosk/geocode?' + urllib.parse.urlencode({'q': text}))
        except Exception as e:
            log.warning('looking up %r failed: %s', text, e)
            raise ValueError('连不上小麦网关，查不了地名，稍后再试') from e
        if not data or not data.get('ok'):
            return {'heard': text, 'error': (data or {}).get('error') or f'没找到「{text}」这个地方'}
        return {'heard': text, 'place': data['place']}

    # ---- 天气详情页（设计画布第 47 块）：家 + 自己加的城市，数据经网关的 /kiosk/weather ----
    WEATHER_CITIES_MAX = 5

    def weather_cities(self):
        return [str(c) for c in (self.cfg.get('weather_cities') or []) if str(c).strip()][:self.WEATHER_CITIES_MAX]

    async def weather_detail(self, city=''):
        try:
            data = await self._hub_http('/kiosk/weather?' + urllib.parse.urlencode({'device': self.cfg['device_id'],
                                                                                   'city': city or ''}))
        except Exception as e:
            log.warning('weather detail %r: %s', city, e)
            return {'ok': False, 'error': '连不上小麦网关，稍后再试'}
        return data or {'ok': False, 'error': '网关没有回答'}

    async def weather_city(self, add=None, remove=None):
        """加一个城市（先用网关查地名，存查到的名字）或删一个；返回城市列表。"""
        cities = self.weather_cities()
        if remove:
            cities = [c for c in cities if c != remove]
        if add:
            if len(cities) >= self.WEATHER_CITIES_MAX:
                raise ValueError(f'最多 {self.WEATHER_CITIES_MAX} 个城市，先删一个')
            found = await self.find_place(str(add).strip()[:40])
            if found.get('error'):
                raise ValueError(found['error'])
            name = found['place']['name']
            if name not in cities:
                cities.append(name)
        self.cfg['weather_cities'] = cities
        config.save(weather_cities=cities)
        return cities

    async def set_home(self, place):
        """Use this place ({'name', 'latitude', 'longitude'}, None: forget it) as the home address,
        here and on the hub (weather without a place, the model's idea of where the device is)."""
        if place is not None:
            place = {'name': str(place['name']).strip()[:60], 'latitude': round(float(place['latitude']), 4),
                     'longitude': round(float(place['longitude']), 4)}
            if not place['name']:
                raise ValueError('地址不能是空的')
        self.home = place
        if place:
            config.save(home=place)
        else:
            config.unset('home')
        log.info('home address: %s', place and place['name'])
        self.publish_broadcast()
        await self._sync_home()
        bg.spawn(self.refresh_today())
        return self.broadcast_view()

    async def _sync_home(self):
        """Tell the hub this device's home (it keeps a copy: data/device_homes.json). Quietly retried
        at the next start when the hub can't be reached."""
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
                async with s.post(self.cfg['hub_http'] + '/kiosk/home',
                                  json={'device': self.cfg['device_id'], 'place': self.home}) as r:
                    if r.status != 200:
                        log.warning('the hub did not take the home address: %s %s', r.status, await r.text())
                        return False
            return True
        except Exception as e:
            log.warning('could not tell the hub the home address: %s', e)
            return False

    def _busy_for_broadcast(self):
        # 勿扰时也算忙：播报等勿扰结束（最多等 WAIT_MAX，过了算错过）
        return (self.state != 'idle' or self.uploading or self.ring is not None or self.preview is not None
                or self.wake_rec is not None or self.dnd_active())

    def _reminders_today(self, now, day=None):
        """那一天（day，默认今天、从现在起）的闹钟和提醒，几条字。"""
        day = day or now.date()
        out = []
        for item in self.alarms.active():
            if item['kind'] == 'timer':
                continue
            times = {alarms.due(item)}
            # 晚间播报要讲明天，今天还有一次未响时也要包含明天的重复项。
            if item['repeat'] and recurrence.on_day(item['repeat'], day):
                stamp = datetime.datetime.combine(day, datetime.time(*alarms.parse_time(item['time']))).timestamp()
                if stamp >= item['at']:
                    times.add(stamp)
            for stamp in times:
                at = datetime.datetime.fromtimestamp(stamp)
                if at.date() == day and at >= now:
                    out.append(f"{at:%H:%M} {item['label'] or alarms.KINDS[item['kind']]}")
        return sorted(out)

    def _list_lines(self, limit=8):
        """待办和清单里还没做的，一个清单一句：「购物清单：酱油、牛奶」。"""
        lists = (self.lists or {}).get('lists') or {}
        out = []
        for name, items in lists.items():
            left = [x['text'] for x in items if not x.get('done')][:limit]
            if left:
                out.append(f"{name}：{'、'.join(left)}")
        return out

    async def _broadcast_loop(self):
        synced_once = False
        while True:
            await asyncio.sleep(5)
            try:
                if not synced_once and self.home:
                    synced_once = await self._sync_home()
                elif not self.home:
                    synced_once = True
                if not alarms.clock_synced():
                    continue
                now = datetime.datetime.now()
                today = now.date().isoformat()
                self.broadcast_fired = {k for k in self.broadcast_fired if k.startswith(today)}
                for task, key, at in self._due_tasks(now):
                    if self._busy_for_broadcast():
                        if (now - at).total_seconds() >= broadcast.WAIT_MAX - 10:
                            self.broadcast_fired.add(key)
                        break
                    self.broadcast_fired.add(key)
                    await self._run_task(task)
                    break
                for item, key, at in broadcast.due(self.broadcast, now, self.broadcast_fired):
                    if self._busy_for_broadcast():
                        if (now - at).total_seconds() >= broadcast.WAIT_MAX - 10:   # the last tick of the wait
                            self.broadcast_fired.add(key)
                            self._note_missed_broadcast(item, at)
                        break
                    self.broadcast_fired.add(key)
                    await self.play_broadcast(item)
                    break
            except Exception:
                log.exception('weather broadcast')

    def _note_missed_broadcast(self, item, at):
        why = 'dnd' if self.dnd_active() else 'busy'
        log.info('broadcast %s skipped: %s for %d minutes', item['time'], why, broadcast.WAIT_MAX // 60)
        self.alarms.missed.append({'kind': 'broadcast', 'label': broadcast.label(item['time']), 'at': at.timestamp(),
                                   'why': why, 'noted': time.time()})
        self.alarms.save()
        self.publish_alarms()

    async def play_broadcast(self, item=None):
        """请模型现在播一次（到点了，或者页面上「试试」）。item：那一条（或它的 id）；没有就按第一条、再没有就只播天气。"""
        if not isinstance(item, dict):
            item = broadcast.find(self.broadcast, item) if item else None
        now = datetime.datetime.now()
        hhmm = item['time'] if item else now.strftime('%H:%M')
        item = item or (self.broadcast['items'][0] if self.broadcast['items'] else {**broadcast.NEW_ITEM, 'what': ['weather']})
        day = now.date() + datetime.timedelta(days=1) if broadcast.about(hhmm) == 'tomorrow' else now.date()
        text = broadcast.request_text(item, self.home and self.home['name'],
                                      self._reminders_today(now, day) if 'reminders' in item['what'] else None,
                                      self._list_lines() if 'lists' in item['what'] else None, hhmm=hhmm)
        log.info('broadcast %s: %s', hhmm, broadcast.item_text(item))
        self.screen.poke()
        self.play('report')
        await self.say(text)

    # ---- startup ----

    async def start(self):
        self.loop = asyncio.get_running_loop()
        self._send_q = asyncio.Queue(maxsize=200)
        self.audio.start()
        self.keys.start()
        self.screen.release()   # a hold left by a previous run must not keep the screen on
        self.slides.clear_all()
        self._apply_sleep()
        bg.forever(self._sender)
        bg.forever(self._ticker)
        bg.forever(self._model_poller)
        bg.forever(self._report_poller)
        bg.forever(self._alarm_loop)
        bg.forever(self._broadcast_loop)
        bg.forever(self._today_loop)
        bg.forever(self._kids_loop)
        bg.forever(self._cook_loop)
        bg.forever(self._lists_loop)
        bg.forever(self._alert_loop)
        bg.forever(self._integrations_loop)
        bg.forever(self._album_loop)
        bg.forever(self._near_loop)
        bg.forever(self.device_backup.loop)
        bg.forever(self._dark_loop)
        bg.forever(self._offline_clips_loop)
        bg.forever(self._health_loop)
        camera.bridge_idle_at_start()     # 摄像头桥开着又没人用：一分钟后关（用时才开，camera.py）
        await self.bt.start()
        self.hub_node.start()
        bg.forever(self._bluetooth_loop)
        if self.airplay.enabled and self.airplay.installed:
            self.airplay.start()
        self.intercom.start()
        self.door.start()
        await self.appproxy.start()
        await self.mijia.start()
        self.rotation.start()

    # ---- microphone (worker thread) ----

    def _on_block(self, block, wake_block):
        ic = self.intercom
        if ic is not None and ic.wants_mic:       # 视频通话：麦克风给对方，唤醒词停着
            ic.mic_feed(block)
            return
        if self._remote_talking():                # 正用遥控器说：屏幕的麦克风不上传，也不听唤醒词
            self.backlog = None
            return
        rec = self.wake_rec
        if rec is not None:
            # saying a new wake word: it must not wake (it may well be the current one), and nothing
            # is streaming (wake_record_start checks). A page that never lets go stops it here
            if time.monotonic() - self.wake_rec_t > self.rec_seconds + 3:
                self.wake_rec = None
            elif sum(len(b) for b in rec) < self.rec_seconds * 16000:
                rec.append(block.copy())
            return
        # While streaming to the hub the wake word isn't needed (speech already reaches it), and
        # the CPU it would take is better left to the hub's speech recognition. wake_block: what the
        # wake word hears (during a reply, echo-cancelled without suppressing the voice; audio.py)
        # (after the hub's VAD said the user stopped, the wake word interrupts the recognition)
        hit = None if self.uploading and not self.vad_ended else self.kws.feed(wake_block)
        backlog = self.backlog
        if hit:
            log.info('wake word: %s', hit)
            if self.vad_ended:
                self.uploading = False   # keep what follows for the new question, not the old one
            # keep what follows: checking the hit, the chime and connecting take a moment, and
            # "小麦小麦，今天..." is often said in one go
            self.backlog = []
            audio = self.kws.recent()
            self.loop.call_soon_threadsafe(lambda: bg.spawn(self.voice_wake(hit, audio), name='wake'))
        elif backlog is not None and not self.uploading:
            backlog.append(block)
            del backlog[:-200]   # 4 s, what the send queue takes at once
        elif self.uploading:
            self.backlog = None
            for b in (backlog or []) + [block]:
                packet = self.encoder.encode(np.clip(b * 32768, -32768, 32767).astype(np.int16))
                self.loop.call_soon_threadsafe(self._queue_packet, packet)

    def _queue_packet(self, packet):
        if not self._send_q.full():
            self._send_q.put_nowait(packet)

    async def _sender(self):
        while True:
            packet = await self._send_q.get()
            if self.uploading and not self._remote_talking():
                await self.hub.send_audio(packet)

    # ---- state ----

    def set_state(self, state):
        self.audio.aec_hold = self.hub.connected or self.state == 'connecting' or bool(self.intercom and self.intercom.active)
        if state != self.state:
            self.state = state
            self.recognising = False
            log.info('state: %s', state)
            # only on a real change: set_state(self.state) just refreshes the page
            if state == 'idle':
                self.screen.release()
            else:
                self.screen.hold()
        self.events.publish('state', self.status())

    def status(self):
        return {'state': self.state, 'connected': self.hub.connected, 'uploading': self.uploading,
                'recognising': self.recognising or self.awaiting_text,
                'mic': self.keys.mic_on, 'sleep': {**self.sleep, 'active': self.sleeping}, 'quiet': quiet.view(getattr(self, 'quiet', quiet.DEFAULT)),
                'brightness': self.brightness(), 'screen_off': self.screen_off, 'proximity': proximity_status(),
                'reports': self.reports, 'volume': self.volume}

    def mic_off_toast(self):
        if self.keys.mic_on:
            return False
        self.play('miss')
        self.events.publish('toast', {'kind': 'info', 'text': '麦克风已关，拨开机身侧面的开关就能说话'})
        return True

    def _remote_talking(self):
        rm = getattr(self, 'remote_mic', None)
        return rm is not None and rm.capturing

    def _on_mic(self, on):
        log.info('mic switch: %s', 'on' if on else 'off')
        if not on and self._remote_talking():
            self.remote_mic.session.cancel()
        self.events.publish('toast', {'kind': 'info', 'text': '麦克风已打开' if on else '麦克风已关'})
        if not on and self.uploading:
            bg.spawn(self.stop_uploading())
        else:
            self.set_state(self.state)

    def health(self):
        """For the updater's self-test after installing a version (thinksmart-update)."""
        return {'audio': bool(self.audio._streams) and all(s.active for s in self.audio._streams),
                'hub': self.hub_seen > 0 and time.monotonic() - self.hub_seen < 30}

    # ---- 家居的分页：米家、智能中枢、机柜（设计画布第 62 块） ----

    def work_view(self):
        return {**self.cfg['work'], 'urls': {a: appproxy.url(a) for a in appproxy.APPS}}

    async def set_work(self, changes):
        """工作台右上角的设置（设计画布第 75、79、89 块）：order、hidden、first、rack、hub、split（合并）、idle_min、keep。
        老页面发的 idle_close（true/false）当成 3 分钟 / 不回首页。"""
        cur = dict(self.cfg['work'])
        for k in ('order', 'hidden', 'first', 'rack', 'hub', 'idle_min', 'keep', 'usage', 'usage_order', 'usage_hidden'):
            if k in changes:
                cur[k] = changes[k]
        if 'idle_close' in changes and 'idle_min' not in changes:
            cur['idle_min'] = 3 if changes['idle_close'] else 0
        if isinstance(changes.get('split'), dict):
            cur['split'] = {**cur.get('split', {}), **changes['split']}
            cur['split'] = {k: v for k, v in cur['split'].items() if v is not None}
        if changes.get('split') is None and 'split' in changes:
            cur['split'] = {}
        self.cfg['work'] = appproxy.normalize_work(cur)
        config.save(work=self.cfg['work'])
        view = self.work_view()
        self.events.publish('work', view)
        return view

    async def repo_command(self, op, ident, on=None):
        """工作台「仓库同步」里的同步任务操作（设计画布第 75 块），经网关转给 repo-manager。"""
        r = await self._hub_http('/kiosk/repo', {'device': self.cfg['device_id'], 'op': op, 'id': ident, 'on': on})
        if r and r.get('repo_status') is not None and self.integrations:
            self.integrations['repo_status'] = r['repo_status']
            self.events.publish('integrations', self.integrations)
        return r

    def snapshot(self):
        return {'status': self.status(), 'models': self.models, 'alarms': self.alarm_view(), 'bluetooth': self.bt.view(),
                'remote': self.remote_mic.view() if getattr(self, 'remote_mic', None) else None,
                'hub_node': self.hub_node.view(), 'work': self.work_view(),
                'mijia': self.mijia.view(), 'rotation': self.rotation.view(), 'wake_words': self.wake_view(),
                'broadcast': self.broadcast_view(), 'photo': self.photo_view(), 'slides': self.slides_view(),
                'looks': self.looks_view(), 'today': self.today, 'kids': self.kids_view(),
                'calendar': recurrence.calendar_view(datetime.date.today().replace(day=1)),
                'standby': self.standby_view(), 'dark': getattr(self, 'dark', False), 'cook': self.cook_view(), 'media': self.media_view(),
                'gentle': self.gentle.view(time.time()), 'focus': self.focus.view(), 'study': self.study_view(),
                'airplay': self.airplay and self.airplay.view(),
                'intercom': self.intercom and self.intercom.view(),
                'door': (self.door and self.door.view()) or {'open': False},
                'listen': self.listen_view(), 
                'scenes': self.scenes_view(), 'notes': self.notes_view(), 'lists': self.lists,
                'tasks': self.tasks_view(), 'alerts': self.alerts_view(), 'translate': self.translate_view(),
                'integrations': self.integrations,
                'thread': {'entry': self.view_entry(), 'messages': self.threads.get(self.view_entry(), [])}}

    def view_entry(self):
        cur = self.models.get('current')
        return self.entry or (cur['entry'] if cur else None)

    def play(self, name):
        sound = self.sounds.get(name)
        if sound is not None:
            self.audio.player.push(sound)

    # ---- 静音和勿扰（quiet.py，设计画布第 81 块） ----

    def dnd_active(self):
        return quiet.dnd_active(getattr(self, 'quiet', quiet.DEFAULT))

    def _silenced(self):
        """喇叭这会儿该不该没声（混音那一处统一把关，audio.Audio.muted）。"""
        q = getattr(self, 'quiet', quiet.DEFAULT)
        ring = self.ring
        alarm = bool(ring) and any(i.get('kind') != 'reminder' for i in ring.items)
        call = getattr(self, 'intercom', None)
        talking = bool(call) and call.state == 'talking'
        if talking:
            return False                       # 自己接起来的对讲：照常说话
        if q['mute']:
            return not (alarm and q['alarms'])
        if self.dnd_active():
            if ring:
                return not (alarm and q['alarms'])   # 只是提醒：不响
            return bool(call) and call.state == 'ringing'
        return False

    def quiet_view(self):
        return quiet.view(self.quiet)

    async def set_quiet(self, by_voice=False, **changes):
        """页面或语音改静音、勿扰；锁住的静音用语音取消时报 ValueError。"""
        self.quiet = quiet.apply(self.quiet, changes, morning=(self.sleep.get('end') if self.sleep.get('enabled') else None) or quiet.MORNING,
                                 by_voice=by_voice)
        config.save(quiet=self.quiet)
        self._dnd_was = quiet.dnd_active(self.quiet)
        self.audio.muted = self._silenced()
        log.info('quiet: %s', quiet.describe(self.quiet))
        view = self.quiet_view()
        self.events.publish('quiet', view)
        return view

    def _check_dnd_end(self):
        """勿扰到点自己结束：告诉页面。"""
        on = self.dnd_active()
        if on != getattr(self, '_dnd_was', False):
            self._dnd_was = on
            log.info('do not disturb %s', 'on' if on else 'over')
            self.events.publish('quiet', self.quiet_view())

    # ---- actions (from the wake word and the page) ----

    async def ensure_connected(self):
        async with self.connecting:
            return await self._connect()

    async def _connect(self):
        if self.hub.connected:
            return True
        self.set_state('connecting')
        self.tools_listed.clear()
        try:
            await self.hub.connect()
        except Exception as e:
            log.warning('cannot reach the hub: %s', e)
            self.play('error')
            self.events.publish('toast', {'kind': 'error', 'text': '连不上小麦网关，请检查网关是否在运行'})
            self.set_state('idle')
            return False
        self.decoder = None
        # a new connection has no old reply to drop: the hub's own announcements (reports) send no
        # "tts start", so a mute left over from the last abort/end would silence them
        self.mute_audio = False
        return True

    async def voice_wake(self, label, audio):
        if label in offline.WORDS and time.monotonic() < self.offline_until:
            await self.offline_command(label)
            return
        if self.cooking and label in cook.WORDS:
            await self.cook_word(label)   # 做菜模式: a command, not a wake (no second look: speed matters)
            return
        if self.ring is None and not self.in_turn() and await self.kids_refuse():
            return
        # 就近唤醒：没在对话、没在响铃、不是接着听的时候，先问网关该不该我回答（设计画布第 55 块）
        if self.ring is None and not self.in_turn() and not self.uploading and not await self._claim_wake(audio):
            self.backlog = None
            return
        """The wake word model fired. With a second look (wake_verify.py), which takes 1-2 s here,
        the chime still comes at once, but connecting and listening wait for its answer: what is
        said meanwhile is kept (backlog) and sent on, and a false wake ends quietly instead of
        with the hub answering the TV or a "didn't catch that"."""
        # 认人打招呼（设计画布第 57 块）：唤醒词那几秒的声音同时送网关认人，和复核一起进行
        greet = bg.spawn(self._ask_greeting(audio), name='greet') if self.ring is None and not self.in_turn() else None
        if not self.verifier:
            await self.wake('voice', greet=greet)
        elif self.in_turn():
            # don't cut a reply off for what may not be the wake word
            if (await self._check_wake(label, audio))['ok']:
                await self.wake('voice')
        elif not self.mic_off_toast():
            self.screen.poke()
            self.chime('voice')
            self.set_state('connecting')
            if (await self._check_wake(label, audio))['ok']:
                await self.wake('voice', chimed=True, greet=greet)
            else:
                log.info('not the wake word after all: back to idle')
                self.set_state('idle')
        if not self.uploading:
            self.backlog = None

    async def _claim_wake(self, audio):
        """几台小麦都听到时只让最近的那台回答：报听到的音量，网关说 win 才响。网关没回（或很慢）就照常响。"""
        score = wake_loudness(audio)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.0)) as s:
                async with s.post(f"{self.cfg['hub_http']}/kiosk/wake/claim",
                                  json={'device': self.cfg['device_id'], 'score': score}) as r:
                    data = await r.json(content_type=None)
        except Exception as e:
            log.info('wake claim: no answer from the hub (%s), answering anyway', type(e).__name__)
            return True
        if data.get('win', True):
            return True
        log.info('wake: %s heard it louder (here %.0f dB), staying quiet', data.get('winner_name') or data.get('winner'), score)
        return False

    async def _check_wake(self, label, audio):
        return await asyncio.get_running_loop().run_in_executor(None, self.verifier.check, audio, label)

    async def _ask_greeting(self, audio):
        """网关认出是家里的谁、要念哪句（带合成好的 WAV）；家里没录声音、认不出、连不上时 None 或 text 为空。"""
        self.wake_ref = wake_loudness(audio)
        pcm = np.clip(audio * 32768, -32768, 32767).astype('<i2').tobytes()
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.5)) as s:
                async with s.post(f"{self.cfg['hub_http']}/kiosk/wake/greet?" + urllib.parse.urlencode({'device': self.cfg['device_id']}),
                                  data=pcm, headers={'Content-Type': 'audio/L16; rate=16000'}) as r:
                    data = await r.json(content_type=None)
        except Exception as e:
            log.info('wake greeting: no answer from the hub (%s)', type(e).__name__)
            return None
        if data.get('id'):
            log.info('wake greeting: %s %s -> %r', data.get('speaker') or 'nobody', data.get('score'), data.get('text'))
        return data

    def talking_since_wake(self):
        """喊完唤醒词接着就说了（「小麦小麦，明天天气」）：这时不打招呼。看唤醒以后录下的声音，跳过开头 0.6 秒
        （「叮」的回声），有 0.25 秒以上和唤醒词差不多响（差 18 dB 以内）就算在说话。"""
        blocks = list(self.backlog or [])
        if not blocks:
            return False
        n, skip, loud = len(blocks[0]) or 320, 0.6 * 16000, 0
        ref = max(getattr(self, 'wake_ref', -40.0) - 18, -50.0)
        for i, b in enumerate(blocks):
            if i * n < skip:
                continue
            if 20 * np.log10(float(np.sqrt(np.mean(b ** 2))) + 1e-9) > ref:
                loud += len(b)
        return loud >= 0.25 * 16000

    async def _greet(self, greet):
        """等认人的结果（一般复核完它早到了），能念就念完再开始听。返回给网关的 {greet_id, greet_said}。"""
        try:
            g = await asyncio.wait_for(asyncio.shield(greet), 1.0)
        except Exception:
            return {}
        if not g or not g.get('id'):
            return {}
        said = False
        if g.get('text') and g.get('wav') and not self.talking_since_wake():
            try:
                clip = load_wav(io.BytesIO(base64.b64decode(g['wav'])))
            except Exception as e:
                log.warning('wake greeting: bad audio (%s)', e)
                clip = None
            if clip is not None:
                self.audio.player.push(clip)
                self.add_message('bot', g['text'])
                self.set_state('speaking')
                end = time.monotonic() + len(clip) / OUT_RATE + 1.0
                await asyncio.sleep(0.1)
                while self.audio.player.buffered() > 0.05 and time.monotonic() < end:
                    await asyncio.sleep(0.05)
                if self.backlog is not None:
                    self.backlog = []          # 念的时候麦克风听到的是自己：不送去识别
                said = True
        return {'greet_id': g['id'], 'greet_said': said}

    def chime(self, source):
        self.play('wake')
        self.events.publish('woke', {'source': source})

    @cached_property
    def listening(self):
        return Listening()

    @property
    def listen_after_reply(self):
        return self.listening.pending

    @listen_after_reply.setter
    def listen_after_reply(self, value):
        self.listening.replace(ListenPhase.AFTER_REPLY if value else ListenPhase.CLOSED)

    def in_turn(self):
        """The hub is recognising, thinking or speaking: the wake word interrupts it."""
        return (self.state in ('thinking', 'speaking') or self.vad_ended) and self.hub.connected

    async def wake(self, source='button', chimed=False, greet=None):
        self.screen.poke()
        if self.ring:
            await self.stop_alarm()   # the wake word stops a ring (no snooze: "再睡 10 分钟" is said next)
            if source == 'voice' and kids.blocked(self.kids, self.kids_seconds):
                return
        elif not self.in_turn() and await self.kids_refuse():
            return
        if self.preview:
            await self._stop_preview()   # a tone being tried: the answer must not queue behind it
        if self.mic_off_toast():
            return
        if self.in_turn():
            await self.abort('wake_word_detected')
        ticket = self.listening.replace()
        if not chimed:
            self.chime(source)
        if not await self.ensure_connected():
            if ticket == self.listening.generation:
                await self.offline_start()
            return
        extra = await self._greet(greet) if greet is not None else {}
        if ticket != self.listening.generation or not await self.start_listening('realtime', **extra):
            return
        self.heard = False
        self.deadline = time.monotonic() + self.follow_up_seconds()

    async def start_listening(self, mode, follow_up=False, greet_id=None, greet_said=False):
        msg = {'type': 'listen', 'state': 'start', 'mode': mode}
        if follow_up:   # 回答完接着听：网关只认这一轮先问的那个人（开着的话），见 hub 的 turn_filter
            msg.update(follow_up=True, lock=self.cfg.get('follow_lock', True) is not False)
        if greet_id:    # 认人打招呼：念没念（念了的那句网关记进对话）
            msg.update(greet_id=greet_id, greet_said=bool(greet_said))
        gate = self.listening
        ticket = gate.replace(ListenPhase.OPENING)
        try:
            sent = await self.hub.send(msg)
        except BaseException:
            self._listen_failed(ticket)
            raise
        if sent is False or not self.hub.connected or not self.keys.mic_on or self.powering_off:
            self._listen_failed(ticket)
            return False
        if not gate.advance(ticket, ListenPhase.OPENING, ListenPhase.UPLOADING):
            return False
        self.uploading = True
        self.listen_mode = mode
        self.vad_ended = False
        self.listen_since = time.monotonic()
        self.awaiting_text = False
        self.hub_pending = False
        if self.aborted_at is not None:
            log.info('listening again %.0f ms after the abort', (self.listen_since - self.aborted_at) * 1000)
            self.aborted_at = None
        self.set_state('listening')
        return True

    def _listen_failed(self, ticket):
        if self.listening.advance(ticket, ListenPhase.OPENING, ListenPhase.CLOSED):
            self.uploading = False
            self.deadline = None
            self.set_state('idle')

    async def stop_uploading(self, missed=False):
        self.listening.replace()
        self.uploading = False
        self.deadline = None
        self._publish_window()
        if missed:
            self.play('miss')
            self.events.publish('toast', {'kind': 'info', 'text': f'没听清，可以再说一次「{self.wake_label()}」'})
        self.set_state('idle')

    async def abort(self, reason=None):
        now = time.monotonic()
        phase = 'recognising' if self.vad_ended or self.awaiting_text else self.state
        # how much of this reply was actually heard: the hub keeps only that in the context
        played = max(self.reply_samples / OUT_RATE - self.audio.player.buffered(), 0)
        msg = {'type': 'abort', 'played_ms': int(played * 1000)}
        if reason:
            msg['reason'] = reason
        self.audio.player.trim(0)
        self.mute_audio = True
        self.listen_after_reply = False
        if phase == 'recognising':
            # what was just said is dropped (the hub drops it too): stop sending the rest of it
            self.uploading = False
        self.vad_ended = self.recognising = self.awaiting_text = self.hub_pending = False
        self.aborted_at = self.abort_pending = now
        log.info('abort while %s (%s)', phase, reason or 'button')
        # Finish this turn locally before the network can deliver a newer one.
        if self.bot_msg:
            self.bot_msg['interrupted'] = True
            self.publish_message(self.bot_msg)
            self.bot_msg = None
        elif self.question:
            # interrupted before any answer: the hub leaves the question out of the context
            self.question['interrupted'] = True
            self.publish_message(self.question)
        self.question = None
        self.set_state('listening' if self.uploading else 'idle')
        await self.hub.send(msg)

    async def end(self):
        """End the conversation: stop everything and close the channel, which clears the hub's context."""
        self.listening.replace()
        if self.in_turn():
            await self.abort()
        self.uploading = False
        self.listen_after_reply = False
        self.deadline = None
        await self.hub.close()
        self.set_state('idle')

    async def say(self, text):
        """Ask in text instead of voice (the hub answers it like recognised speech)."""
        text = (text or '').strip()
        if not text:
            return
        if self.in_turn():
            await self.abort()
        if not await self.ensure_connected():
            return
        try:
            # a question sent right after connecting reaches the model before our tool list does,
            # and then "关掉睡眠模式" can't call anything; speech takes longer than this anyway
            await asyncio.wait_for(self.tools_listed.wait(), 2)
        except asyncio.TimeoutError:
            pass
        if not self.hub.connected:
            return   # ended (or dropped) while we waited: nothing will answer, stay idle
        await self.hub.send({'type': 'listen', 'state': 'detect', 'text': text})
        self.set_state('thinking')

    async def ptt_start(self):
        if self._remote_talking() or self.mic_off_toast():
            return
        if not self.in_turn() and await self.kids_refuse():
            return
        self.ptt_held = True
        if self.in_turn():
            await self.abort()
        if not await self.ensure_connected():
            return
        if not self.ptt_held:
            # let go while we were connecting: nothing would ever end a manual listen, so take it
            # as a tap (listen with the hub's VAD)
            await self.wake('button')
            return
        if not await self.start_listening('manual'):
            return
        if not self.ptt_held:
            await self.ptt_stop()
            return
        self.heard = False
        self.deadline = None

    async def ptt_stop(self, remote=False):
        if self._remote_talking() and not remote:
            return                      # 页面上的按钮管不着遥控器正在说的这句
        self.ptt_held = False
        if self.uploading:
            ticket = self.listening.replace()
            self.uploading = False
            await self.hub.send({'type': 'listen', 'state': 'stop'})
            if ticket != self.listening.generation:
                return
            self.awaiting_text = True   # the hub's "nothing recognised" ends it at once
            self.set_state('thinking')
            self.deadline = time.monotonic() + 8   # back to idle if nothing comes back

    # ---- from the hub ----

    def _stale(self, msg):
        """Sent by the hub before it handled our abort (it confirms with "tts stop"): the old turn's
        question or the start of its reply, arriving late. 3 s in case the confirmation got lost."""
        if self.abort_pending is None:
            return False
        if time.monotonic() - self.abort_pending > 3:
            self.abort_pending = None
            return False
        kind, state = msg.get('type'), msg.get('state')
        if kind == 'tts' and state == 'stop' and msg.get('interrupted'):
            log.info('the hub confirmed the abort after %.0f ms', (time.monotonic() - self.abort_pending) * 1000)
            self.abort_pending = None
            return True   # our own abort: what comes next was already decided
        if kind == 'stt' or (kind == 'tts' and state in ('start', 'sentence_start')):
            log.info('dropped from the interrupted turn: %s %s', kind, state or msg.get('text'))
            return True
        return False

    async def _on_json(self, msg):
        kind = msg.get('type')
        if self._stale(msg):
            return
        if kind == 'stt':
            text = (msg.get('text') or '').strip()
            if text.startswith('% '):
                # not speech: the hub's note that the model calls a tool (for the screens of ESP32 boards)
                log.info('the model calls %s', text[2:])
            elif text:
                self.asked_at = self.speech_end if self.speech_end > self.listen_since else None
                if self.asked_at:
                    log.info('recognised %.1f s after the user stopped talking: %s',
                             time.monotonic() - self.speech_end, text)
                else:
                    # said before this listening began (right after the wake word, in its backlog):
                    # the last time we heard talking belongs to an earlier turn
                    log.info('recognised: %s', text)
                # a long sentence the client's deadline closed the mic on is still a spoken question:
                # listen again after its reply too (not after push-to-talk, which never does)
                late = self.awaiting_text and self.listen_mode == 'realtime'
                self.heard = True
                self.awaiting_text = False
                self.recognising = self.vad_ended = False
                self.hub_pending = False
                self.deadline = None
                self.recognised += 1
                self.reply_samples = 0    # an abort before this turn's audio has heard nothing of it
                # A new question supersedes a queued or in-flight re-open.
                if late or self.listen_after_reply or self.listening.phase is ListenPhase.OPENING or broadcast.tag_of(text):
                    # a broadcast: "那明天呢" right after it needs no wake word
                    self.listen_after_reply = True
                if self.uploading:
                    # nothing said during the reply counts; the wake word is listened for instead
                    self.uploading = False
                    self.listen_after_reply = True
                # on the page right away: asking the hub for its models first took 0.7-2 s
                m = self.question = self.add_message('user', text)
                if self.photo_card and (broadcast.tag_of(text) or '').startswith('拍照问'):
                    title, answer, images = self.photo_card
                    self.photo_card = None
                    self.show_card(title, answer, images)
                self.set_state('thinking')
                bg.spawn(self._refresh_after_question(m))
        elif kind == 'vad':
            # VAD events, a feature asked for in our hello. end: the hub decided the user finished and
            # is recognising; empty: it recognised nothing (a cough, too short, only echo)
            state = msg.get('state')
            if state == 'end':
                self.hub_pending = True
                if self.uploading and not self.recognising:
                    self.recognising = self.vad_ended = True
                    self.set_state(self.state)
            elif state == 'empty' and msg.get('reason') in ('wake', 'filler', 'close', 'other_speaker'):
                await self._filtered(msg['reason'])
            elif state == 'empty':
                self.hub_pending = self.vad_ended = False
                log.info('the hub recognised nothing')
                if self.awaiting_text:
                    # the mic is closed and this was all we were waiting for ("didn't catch that"
                    # after a wake; a follow-up window ends quietly, as when nobody talks in it)
                    self.awaiting_text = False
                    await self.stop_uploading(missed=not self.heard)
                elif self.recognising:
                    # the mic is still open: back to listening
                    self.recognising = False
                    self.set_state(self.state)
        elif kind == 'tts':
            state = msg.get('state')
            if state != 'sentence_start':
                log.info('reply %s (%.1f s queued)', state, self.audio.player.buffered())
            if state == 'stop':
                player = self.audio.player
                log.info('reply audio: %d packets (%d dropped muted), %.2f s; buffer ran dry %d times (last sample %s); '
                         'speaker callback flags %s', self.reply_packets, self.muted_packets, self.reply_samples / OUT_RATE,
                         len(player.ran_out), ' '.join(f'{v:.3f}' for v in player.ran_out[-8:]),
                         player.late[-8:])
                levels = self.audio.take_echo_levels()
                if levels:
                    log.info('echo while it played: mic %s dBFS, cancelled %s, for the wake word %s', *levels)
            if state == 'start':
                if self.listen_after_reply or self.listening.phase is ListenPhase.OPENING:
                    self.listen_after_reply = True
                # The hub says "start" as soon as it has the question; the model is still
                # thinking until the first sentence arrives
                self.mute_audio = False
                self.decoder = None
                self.bot_msg = None
                self.reply_samples = self.reply_packets = self.muted_packets = 0
                self.audio.player.ran_out.clear()
                self.audio.player.late.clear()
                self.deadline = None
                self.set_state('thinking')
            elif state == 'sentence_start':
                text = (msg.get('text') or '').strip()
                if self.mute_audio and self.abort_pending is None:
                    # the hub confirmed our abort, so this is something new it says on its own: a
                    # report (e.g. the interrupted Grok Bot turn finished) sends no "tts start" to unmute
                    self.mute_audio = False
                if self.uploading and self.listen_mode == 'realtime' and not self.mute_audio:
                    # the hub speaks on its own while we listen (a pending report: no stt, no
                    # "tts start" before it). Like any reply, only the wake word interrupts it,
                    # and the follow-up window opens after it
                    self.uploading = False
                    self.listen_after_reply = True
                    self.recognising = self.vad_ended = self.hub_pending = False
                    self.deadline = None
                if not self.mute_audio:
                    self.set_state('speaking')
                if text and not self.mute_audio:
                    if self.bot_msg is None:
                        self.bot_msg = self.add_message('bot', text)
                        self.question = None
                    else:
                        # the hub sends sentences with their trailing punctuation stripped
                        prev = self.bot_msg['text']
                        self.bot_msg['text'] = prev + ('' if prev[-1:] in PUNCT else '，') + text
                        self.publish_message(self.bot_msg)
            elif state == 'stop':
                # the hub cut the reply off (a newer question); an older hub doesn't say so, but then
                # more than the usual tail is still queued
                if msg.get('interrupted', self.audio.player.buffered() > NORMAL_STOP_TAIL):
                    self.audio.player.trim(0)
                    if self.bot_msg:
                        self.bot_msg['interrupted'] = True
                        self.publish_message(self.bot_msg)
                elif self.question is not None and self.bot_msg is None and not self.mute_audio:
                    # over without a word: the model and the hub's spoken apology both failed to reach
                    # their servers (no network yet after a boot, an outage); say so on the page
                    log.warning('the turn ended without a reply')
                    self.events.publish('toast', {'kind': 'error', 'text': '网络还没连上，稍后再试' if not has_default_route()
                                                  else '没收到回答，可能是网络或模型服务连不上，稍后再试'})
                said = self.bot_msg['text'] if self.bot_msg else None
                self.bot_msg = self.question = None
                if self.reconnect_after_reply:
                    # 翻译模式 changed in this turn: the new prompt needs a new connection
                    self.listen_after_reply = False
                    bg.spawn(self._after_playback(self._reconnect_for_translate))
                elif self.listen_after_reply and not msg.get('interrupted') and not self.wants_follow_up(said):
                    # an answer that asks nothing back: what is said next isn't for us unless the wake
                    # word comes first. The connection stays, so waking again keeps the conversation
                    self.listen_after_reply = False
                    self.set_state('idle')
                elif self.listen_after_reply:
                    if self.listening.phase is ListenPhase.AFTER_REPLY:
                        bg.spawn(self._listen_after_reply(self.listening.generation))
                elif self.uploading:
                    self.heard = True
                    self.deadline = time.monotonic() + self.follow_up_seconds()
                    self.set_state('listening')
                else:
                    self.set_state('idle')
        elif kind == 'mcp':
            payload = msg.get('payload') or {}
            reply = await mcp.handle(payload, client=self)
            if reply:
                await self.hub.send({'type': 'mcp', 'payload': reply})
            if payload.get('method') == 'tools/list':
                self.tools_listed.set()
        elif kind == 'chat_history' and msg.get('state') == 'cleared':
            # said "清除聊天记录" and confirmed: the hub has forgotten everything
            self.threads = {}
            self.cards = []
            self._save_cards()
            self.bot_msg = self.question = None
            self.events.publish('thread', {'entry': self.view_entry(), 'messages': [], 'reset': True})
        elif kind == 'server':
            log.info('server message: %s', msg)

    async def _refresh_after_question(self, m):
        """The hub may have switched models for this question (called one by name, or changed in its
        admin page): move the question, and anything said after it, to that model's thread."""
        old = m['entry']
        await self.refresh_models()
        thread = self.threads.get(old, [])
        if self.entry == old or m not in thread:
            return
        moved = thread[thread.index(m):]
        del thread[thread.index(m):]
        for x in moved:
            x['entry'] = self.entry
        self.threads.setdefault(self.entry, []).extend(moved)
        self.events.publish('thread', {'entry': self.entry, 'messages': self.threads[self.entry]})

    async def _filtered(self, reason):
        """网关没把这句交给大模型（core/utils/turn_filter.py，设计画布第 52 块）：
        wake 又喊了一遍唤醒词 → 叮一声，重新开始听；filler 只是「嗯」「好的」、other_speaker 接着听时别人说的
        → 不算，窗口照开；close「谢谢」「好了」→ 收尾、关麦。"""
        self.hub_pending = self.vad_ended = False
        log.info('the hub kept this one from the model: %s', reason)
        if reason == 'close':
            self.awaiting_text = self.recognising = False
            await self.stop_uploading(missed=False)
            self._publish_window()
            return
        if reason == 'wake':
            self.chime('voice')
            if self.awaiting_text or not self.uploading:
                self.awaiting_text = False
                if not await self.start_listening('realtime'):
                    return
            self.recognising = False
            self.heard = False
            self.deadline = time.monotonic() + self.follow_up_seconds()
            self.set_state('listening')
            return
        # filler / other_speaker
        if self.awaiting_text:
            self.awaiting_text = False
            await self.stop_uploading(missed=False)
        elif self.recognising:
            self.recognising = False
            self.set_state(self.state)

    def wants_follow_up(self, said):
        """Open the mic after this reply? (said: its text; None when nothing was shown, e.g. the turn
        failed, and then the user may want to say it again at once.)"""
        if self.cfg.get('translate', {}).get('enabled'):
            return True   # 翻译模式: the replies are translations; the next sentence is for it too
        mode = self.cfg.get('follow_up', 'question')
        if mode not in FOLLOW_UPS:
            mode = 'question'
        scene = self.listen_scene()
        if scene in ('cook', 'study'):
            mode = 'always'       # 手上有事、在写作业：不用每句都喊
        elif scene == 'sleep':
            mode = 'never'        # 夜里说梦话、翻身不该接着听
        if mode != 'question' or said is None:
            ok = mode != 'never'
        else:
            ok = asks_back(said)
        log.info('after the reply: %s', 'listening for a follow-up' if ok else 'mic closed until the wake word')
        return ok

    async def _listen_after_reply(self, ticket=None):
        """One owner can drain this reply and reopen the mic. Late tasks lose ownership."""
        gate = self.listening
        ticket = gate.generation if ticket is None else ticket
        if not gate.advance(ticket, ListenPhase.AFTER_REPLY, ListenPhase.DRAINING):
            return
        try:
            give_up = time.monotonic() + 3
            while self.audio.player.buffered() > 0.02 and time.monotonic() < give_up:
                await asyncio.sleep(0.05)
                if ticket != gate.generation:
                    return
            if not self.hub.connected or not self.keys.mic_on or self.ring or self.powering_off:
                gate.replace()
                self.set_state('idle')
                return
            if not await self.start_listening('realtime', follow_up=True):
                return
        finally:
            if gate.advance(ticket, ListenPhase.DRAINING, ListenPhase.CLOSED):
                self.set_state('idle')
        self.heard = True
        self.deadline = time.monotonic() + self.follow_up_seconds()
        self._publish_window()

    def _publish_window(self):
        """页面顶栏的「还在听 · N 秒」（设计画布第 52 块）：到什么时候（墙上时间）、一共多少秒。"""
        left = max(0.0, self.deadline - time.monotonic()) if self.deadline else 0
        self.events.publish('window', {'until': time.time() + left if left else None, 'seconds': self.follow_up_seconds(),
                                       'lock': self.cfg.get('follow_lock', True) is not False})

    def _on_audio(self, packet):
        if self.mute_audio:
            self.muted_packets += 1
            return
        if self.decoder is None:
            # Opus decodes to any rate whatever it was encoded at: straight to the output rate
            self.decoder = Decoder(OUT_RATE, 1)
        try:
            mono = self.decoder.decode(packet)
            self.reply_samples += len(mono)
            self.reply_packets += 1
            if self.asked_at is not None:   # 这一轮的第一段声音：排在它前面的放完、再过声卡的延迟就出声
                ahead = self.audio.player.buffered() + getattr(self.audio, 'out_latency', 0.0)
                health.replied(time.monotonic() - self.asked_at + ahead)
                self.asked_at = None
            self.audio.player.push(np.repeat(mono[:, None], 2, axis=1))
        except Exception:
            log.exception('cannot decode reply audio')

    async def _on_closed(self):
        # the conversation is over (the hub's idle timeout, an exit word, the end button)
        self.play('bye')
        self.uploading = False
        self.vad_ended = False
        self.abort_pending = self.question = None
        self.listen_after_reply = False
        self.deadline = None
        self.awaiting_text = False
        self.mute_audio = False
        self.bot_msg = None
        self.entry = None
        self.set_state('idle')
        self.events.publish('thread', {'entry': self.view_entry(), 'messages': self.threads.get(self.view_entry(), [])})
        # the hub's copy has interrupted replies cut to what was heard: show that one
        bg.spawn(self.load_history())

    # ---- conversation threads (one per model, like the hub keeps them) ----

    def add_message(self, role, text, id=None, **extra):
        entry = self.view_entry()
        if entry != self.entry:
            self.entry = entry
            self.events.publish('thread', {'entry': entry, 'messages': self.threads.get(entry, [])})
        self._seq += 1
        m = {'id': id or self._seq, 'role': role, 'text': text, 'time': time.time(), 'entry': entry, **extra}
        self.threads.setdefault(entry, []).append(m)
        del self.threads[entry][:-200]
        self.publish_message(m)
        return m

    def publish_message(self, m):
        self.events.publish('message', m)

    async def load_history(self):
        """Show the recent part of the conversations the hub saved. Not while connected: this
        connection's messages are being added then (it reloads once the connection closes)."""
        if self.hub.connected:
            return
        try:
            data = await self._hub_http('/kiosk/chat/history?' + urllib.parse.urlencode(
                {'device': self.cfg['device_id'], 'limit': HISTORY_LIMIT}))
        except Exception:
            return   # the hub is down or too old to keep conversations
        if not data.get('ok') or self.hub.connected:
            return
        self.threads = {entry: [{'id': f"h{m['id']}", 'role': m['role'], 'text': m['text'], 'time': m['time'],
                                 'entry': entry, **({'interrupted': True} if m.get('interrupted') else {})}
                                for m in items]
                        for entry, items in (data.get('models') or {}).items()}
        self._merge_cards()
        self.history_loaded = True
        self.events.publish('thread', {'entry': self.view_entry(), 'messages': self.threads.get(self.view_entry(), []),
                                       'reset': True})

    @cached_property
    def maintenance(self):
        return update.Maintenance()

    def update_request(self, action, version='', system=''):
        if action == 'install':
            if self.state != 'idle' or self.uploading or self.listen_after_reply or self.listening.phase == ListenPhase.OPENING:
                return {'ok': False, 'error': '对话结束后再更新'}
            if self.ring or (self.intercom and self.intercom.active) or (self.door and self.door.view()):
                return {'ok': False, 'error': '请在响铃、通话或门口画面结束后更新'}
        return self.maintenance.submit(action, version, system)

    @cached_property
    def remote_control(self):
        return RemoteControl(self)

    async def power_off(self, *, reboot=False, remote=False):
        # A second tap shares the result, including a refusal. HTTP cancellation cannot strand the cover.
        m = self.maintenance
        if m.phase in (update.Phase.CHECKING_POWER, update.Phase.HALTING) and m.reboot != reboot:
            return {'ok': False, 'error': '正在处理另一项电源操作'}
        if m.power_task and not m.power_task.done():
            return await asyncio.shield(m.power_task)
        if m.phase == update.Phase.HALTING:
            return {'ok': True}
        if m.pending(update.read()):
            return {'ok': False, 'error': '已请求安装，更新完再操作'}
        m.reboot = reboot
        m.phase = update.Phase.CHECKING_POWER
        m.power_task = asyncio.create_task(self._begin_halt(remote))
        return await asyncio.shield(m.power_task)

    async def _begin_halt(self, remote=False):
        m = self.maintenance
        try:
            # Also check the units after a restart: the request may have been consumed
            # before the updater published its first status.
            job = update.read().get('job') or {}
            if (job.get('state') in update.BUSY or update.REQUESTS.is_dir()) and await self._update_running():
                return {'ok': False, 'error': '正在更新，更新完再操作'}
            if m.pending(update.read()):
                return {'ok': False, 'error': '已请求安装，更新完再操作'}
            if self.ring or (self.intercom and self.intercom.active):
                return {'ok': False, 'error': '请先结束响铃或通话'}
            if remote and (self.remote_control.busy() or self.listening.phase == ListenPhase.OPENING):
                return {'ok': False, 'error': '设备正在使用，请在空闲时重试'}
            self.powering_off = True
            self.events.publish('power', {'state': 'reboot' if m.reboot else 'off'})
            if self.hub.connected:
                await self.end()
            bg.spawn(self._halt())
            m.phase = update.Phase.HALTING
            return {'ok': True}
        except Exception:
            log.exception('cannot prepare shutdown')
            return {'ok': False, 'error': '暂时无法执行电源操作，请稍后再试'}
        finally:
            if m.phase == update.Phase.CHECKING_POWER:
                m.phase = update.Phase.READY
                if self.powering_off:
                    self.powering_off = False
                    self.events.publish('power', {'state': 'failed'})

    async def _update_running(self):
        """The status file can be left saying "downloading" when the updater was killed (its 3 h limit).
        Both units are oneshot: while they run they are "activating", which is-active's exit code
        doesn't count as running, so read the states it prints."""
        try:
            p = await asyncio.create_subprocess_exec('systemctl', 'is-active', *UPDATE_UNITS,
                                                     stdout=asyncio.subprocess.PIPE)
            out, _ = await p.communicate()
        except OSError:
            return True
        return any(s in ('active', 'activating', 'reloading', 'deactivating') for s in out.decode().split())

    async def _halt(self):
        await asyncio.sleep(HALT_AFTER)
        command = REBOOT if self.maintenance.reboot else HALT
        log.info('power action: %s', command[-1])
        try:
            p = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.DEVNULL,
                                                     stderr=asyncio.subprocess.PIPE)
            _, err = await p.communicate()
            failed = p.returncode != 0 and (err.decode(errors='replace').strip() or f'exit {p.returncode}')
        except OSError as e:
            failed = str(e)
        if failed:
            log.error('cannot %s: %s', command[-1], failed)
            self.powering_off = False
            self.maintenance.phase = update.Phase.READY
            self.events.publish('power', {'state': 'failed'})
            action = '重启' if self.maintenance.reboot else '关机'
            self.events.publish('toast', {'kind': 'error', 'text': f'没能{action}，请稍后再试'})
            if self.remote_control.power:
                key, self.remote_control.power = self.remote_control.power, None
                await self.remote_control.acknowledge(key, 'failed', f'没能{action}，请稍后再试')

    # ---- content cards (self.screen.show_card): rich messages in the conversation ----

    def show_card(self, title, markdown=None, images=None):
        """A recipe / list / table / pictures as a message of its own in the current conversation (role
        'card'; the page renders the markdown escaped, no raw HTML). The hub doesn't keep these, so the
        client does (CARDS, last CARDS_MAX) and puts them back among the hub's history by time."""
        title = str(title or '').strip()[:CARD_TITLE_MAX]
        if not title:
            raise ValueError('title 不能为空')
        imgs = []
        for u in images or []:
            u = str(u).strip()
            local = u.startswith('/api/photos/') and re.fullmatch(r'/api/photos/[0-9A-Za-z_-]+\.jpg', u)
            if (u.startswith('https://') or local) and len(u) <= 2000 and len(imgs) < CARD_IMAGES_MAX:
                imgs.append(u)
        card = {'title': title, 'markdown': str(markdown or '')[:CARD_TEXT_MAX], 'images': imgs}
        self._card_seq += 1
        m = self.add_message('card', title, id=f'c{int(time.time())}-{self._card_seq}', card=card)
        self.cards = (self.cards + [m])[-CARDS_MAX:]
        self._save_cards()
        self.screen.poke()
        return m

    def _load_cards(self):
        try:
            data = json.loads(CARDS.read_text())
            self.cards = [m for m in data if isinstance(m, dict) and m.get('role') == 'card'][-CARDS_MAX:]
        except FileNotFoundError:
            self.cards = []
        except (OSError, ValueError):
            log.warning('%s unreadable, starting without cards', CARDS)
            self.cards = []

    def _save_cards(self):
        try:
            CARDS.parent.mkdir(parents=True, exist_ok=True)
            alarms.write_atomic(CARDS, json.dumps(self.cards, ensure_ascii=False).encode())
        except OSError as e:
            log.warning('cannot save cards: %s', e)

    def _merge_cards(self):
        """After the hub's history replaced the threads: put the saved cards back, by time."""
        for m in getattr(self, 'cards', ()):
            thread = self.threads.setdefault(m['entry'], [])
            if not any(x['id'] == m['id'] for x in thread):
                thread.append(m)
        for thread in self.threads.values():
            thread.sort(key=lambda x: x.get('time') or 0)

    async def clear_history(self, memory_only=False):
        """Clear every model's conversation on the hub (and the page). memory_only: just the summary
        the hub made of the older part, the messages stay."""
        try:
            result = await self._hub_http('/kiosk/chat/clear', {'device': self.cfg['device_id'],
                                                                'memory_only': bool(memory_only)})
        except Exception as e:
            log.warning('cannot clear the chat history: %s', e)
            return {'ok': False, 'error': '连不上小麦网关'}
        if result.get('ok') and not memory_only:
            self.threads = {}
            self.cards = []
            shutil.rmtree(PHOTOS, ignore_errors=True)   # the hub deletes its copies too
            self._save_cards()
            self.bot_msg = self.question = None
            self.events.publish('thread', {'entry': self.view_entry(), 'messages': [], 'reset': True})
        return result

    # ---- sleep hours ----

    def _apply_sleep(self):
        was = getattr(self, 'sleeping', False)
        saved = getattr(self, 'cfg', {}).get('sleep_saved_volume')
        synced = alarms.clock_synced()
        if synced:
            self.sleeping = sleep.active(self.sleep)
        else:
            # 没有电池时钟：断电重启后约一分钟系统时间还是断电那会儿的。这时不按钟点判断，接着断电前的样子
            # （记着睡前音量 = 那时在睡眠时段），也不动音量；对上时间后 _report_poller 再按钟点来
            self.sleeping = bool(self.sleep.get('enabled')) and saved is not None
        if not self.sleeping:
            self.bright_in_sleep = False
        self.screen.sleep_level = self.sleep.get('brightness', sleep.BRIGHTNESS)
        self.screen.dim(self.sleeping and not self.bright_in_sleep)
        self.screen._write(activity=False)   # the sleep brightness may have changed while dimmed
        # 进出睡眠时段时；客户端在时段里重启（还没记音量）或跨过结束时间重启（记的音量还没还）时也要补上
        if synced and (self.sleeping != was or (self.sleeping and saved is None) or (not self.sleeping and saved is not None)):
            try:
                bg.spawn(self._sleep_volume(self.sleeping), name='sleep-volume')
            except RuntimeError:
                pass   # no loop yet (start() applies it again)

    async def _sleep_volume(self, entering):
        """睡眠时段开始：记下现在的音量，调到睡眠音量；结束：恢复记下的（客户端中途重启也记得，存在设置里）。"""
        saved = self.cfg.get('sleep_saved_volume')
        try:
            if entering:
                if saved is None:
                    now = await self.device_volume()
                    if now is not None:
                        self.cfg['sleep_saved_volume'] = now
                        config.save(sleep_saved_volume=now)
                quiet = self.sleep.get('volume', sleep.VOLUME)
                await self.set_volume(quiet, source='sleep')
                log.info('sleep hours: volume %s (was %s)', quiet, self.cfg.get('sleep_saved_volume'))
                back = self.cfg.get('sleep_saved_volume')
                # 悄悄调了音量，用户会以为设置丢了（2026-11-19：断电后开机正好过了 22:00）：说一声
                self.events.publish('toast', {'kind': 'info', 'text': f"睡眠时段：音量调到 {quiet}" + (
                    f"，{self.sleep.get('end', '07:00')} 回到 {back}" if back is not None and back != quiet else '')})
            elif saved is not None:
                await self.set_volume(saved, source='sleep')
                self.cfg.pop('sleep_saved_volume', None)
                config.unset('sleep_saved_volume')
                log.info('sleep hours over: volume back to %s', saved)
                self.events.publish('toast', {'kind': 'info', 'text': f'睡眠时段结束：音量回到 {saved}'})
        except Exception as e:  # noqa: BLE001
            log.warning('sleep volume: %s', e)

    async def set_sleep(self, **changes):
        """Change the sleep setting (page or voice); raises ValueError for a bad time."""
        self.sleep = sleep.normalize(self.sleep, changes)
        config.save(sleep=self.sleep)
        log.info('sleep setting: %s', self.sleep)
        self._apply_sleep()
        if self.sleeping and changes.get('volume') is not None:
            await self.set_volume(self.sleep['volume'], source='sleep')   # 正在睡眠时段里改了睡眠音量：马上用上
        self.set_state(self.state)
        await self.poll_reports()     # tell the hub now, not at the next poll
        return {**self.sleep, 'active': self.sleeping}

    # ---- screen brightness (the blanker sets the backlight: device.Screen, idle-blanker.py) ----

    def brightness(self):
        """level: the screen's 0-100 now (the dim level while the sleep hours dim it, unless the
        user's is darker); dimmed: held dim for the sleep hours."""
        level, dimmed = self.screen.level, self.screen.dimmed
        return {'level': min(level, DIM_LEVEL) if dimmed else level, 'dimmed': dimmed}

    async def set_brightness(self, level=None, change=None):
        """Page or voice: level (0-100) or change (relative, from the level now). A level set in
        the sleep hours is kept until they end."""
        if level is None:
            if change is None:
                raise ValueError('level or change is needed')
            level = self.brightness()['level'] + int(change)
        self.screen.brightness(max(0, min(100, int(level))))
        self.bright_in_sleep = self.sleeping
        config.save(brightness=self.screen.level)
        self._apply_sleep()
        log.info('brightness: %s', self.screen.level)
        self.set_state(self.state)
        return self.brightness()

    # ---- auto screen-off (the blanker blanks: device.Screen, idle-blanker.py) ----

    def _screen_off_seconds(self):
        return self.screen_off['minutes'] * 60 if self.screen_off['enabled'] else 0

    async def set_screen_off(self, preview=False, **changes):
        """Page: enabled and/or minutes (one of device.SCREEN_OFF_MINUTES), proximity, blank (0-4: 熄屏后的亮度);
        preview: show the screen-off level for a few seconds now (设计画布第 69 块). Raises ValueError."""
        self.screen_off = normalize_screen_off(self.screen_off, changes)
        self.screen.blank_level(BLANK_LEVELS[self.screen_off['blank']])
        if preview:
            self.screen.preview(BLANK_LEVELS[self.screen_off['blank']])
        config.save(screen_off=self.screen_off)
        self.screen.blank_after(self._screen_off_seconds())
        self.screen.proximity_wake(self.screen_off['proximity'])
        self.screen.dark_at(DARK_LUX[self.screen_off['dark_level']] if self.screen_off['dark'] else None)
        log.info('screen-off: %s', self.screen_off)
        self.set_state(self.state)
        return self.screen_off

    # ---- photo slideshow (photos.py: POST /api/photos from programs on the device; upstream PR #3) ----

    def slides_view(self):
        show = self.slides.current if self.slides else None
        return show.view() if show else None

    def show_photos(self, show):
        """A show was committed (web.py): put it on the page, keep the screen on, close it after its minutes."""
        if self._slides_timer:
            self._slides_timer.cancel()
        self._slides_timer = asyncio.get_running_loop().call_later(
            show.minutes * 60, lambda: bg.spawn(self.close_photos(show.id), name='photos-close'))
        self.screen.photos(True)
        self.events.publish('slides', show.view())

    async def close_photos(self, show_id=None):
        """Page, voice (mcp) or the timer. show_id: only if that show is still the open one (a timer of a
        replaced show does nothing). True if a show was open."""
        show = self.slides.current if self.slides else None
        if show is None or (show_id is not None and show.id != show_id):
            return False
        if self._slides_timer:
            self._slides_timer.cancel()
            self._slides_timer = None
        self.slides.close()
        self.screen.photos(False)
        self.events.publish('slides', None)
        return True

    # ---- reports (the hub's local-only /kiosk/reports endpoint) ----

    async def poll_reports(self, play=False):
        started = time.monotonic()
        try:
            # version: 网关后台按这个心跳显示设备 待机/对话中/离线 和客户端版本
            live = await self._live_state()
            data = await self._hub_http('/kiosk/reports', {'device': self.cfg['device_id'], 'version': __version__,
                                                           'control': self.remote_control.capability,
                                                           'update': update.brief(update.read()),
                                                           'quiet': self.sleeping or self.dnd_active(), 'play': play,
                                                           'live': live})
        except Exception:
            return None
        self.hub_seen = time.monotonic()
        if data.get('live'):
            await self._apply_live(data['live'])
        if data.get('control'):
            await self.remote_control.receive(data['control'], started)
        if data.get('screenshot'):   # 网关后台点了「截一张」（设计画布第 83 块）
            bg.spawn(self._send_screenshot(), name='screenshot')
        if data.get('admin'):
            self.hub_admin = str(data['admin'])   # 设置页「本机 IP」那里写网关后台的地址（网关不在设备上）
        count = int(data.get('count') or 0)
        new = count > self.reports
        if count != self.reports:
            self.reports = count
            self.set_state(self.state)
        if new:
            self._on_new_report()
        return data

    async def _live_state(self):
        """网关后台「设备」页的音量、亮度滑块显示的值（拖了就在回复的 live 里带回来）。取不到就是 None：不能让心跳断掉。"""
        try:
            if self.volume is None:
                await self.device_volume()
            return {'volume': self.volume, 'brightness': self.brightness()['level'], 'dark': bool(getattr(self, 'dark', False))}
        except Exception:
            log.exception('live state')
            return None

    async def _apply_live(self, live):
        """网关后台拖了音量或亮度（想法来自 fubin0478/thinksmart-view 后台的即时滑块）：和设置页的滑块一样设，屏幕熄着也不点亮。"""
        try:
            if isinstance(live.get('volume'), int):
                await self.set_volume(live['volume'], 'admin')
            if isinstance(live.get('brightness'), int):
                await self.set_brightness(level=live['brightness'])
        except Exception:
            log.exception('admin volume/brightness')

    def _on_new_report(self):
        if self.dnd_active():
            return   # 勿扰：首页的「有一条待汇报」等着，点了再念
        if self.sleeping:
            # just light the screen with the notice; it blanks again after the user's screen-off
            self.screen.poke()
        elif self.state == 'idle' and not self.hub.connected and not self.ring:
            # connected and idle, the hub reads it by itself
            self.play('report')
            bg.spawn(self.play_reports())

    async def play_reports(self):
        """Have the hub read the pending reports now (also in the sleep hours: the user asked)."""
        self.screen.poke()
        if not await self.ensure_connected():
            return
        if self.state == 'connecting':
            self.set_state('idle')
        # a fresh connection gets them from the hub itself after its greeting delay (~6 s)
        await self.poll_reports(play=True)

    async def _report_poller(self):
        while True:
            self._check_dnd_end()
            if alarms.clock_synced() and sleep.active(self.sleep) != self.sleeping:
                self._apply_sleep()
                log.info('sleep hours %s', 'begin' if self.sleeping else 'end')
                self.set_state(self.state)
            data = await self.poll_reports()
            # fast：网关后台正开着这台的音量、亮度滑块，这一分钟每秒查一次，拖完一秒内生效
            await asyncio.sleep(1 if data and data.get('fast') else REPORT_POLL)

    # ---- volume: the device's (keys, voice, the page) and the alarms' own ----

    async def device_volume(self):
        """The device volume, also while a ring has the speaker at the alarm volume."""
        if self.held_volume is not None:
            return self.held_volume
        volume = await mcp.get_volume()
        if volume is not None:
            self.volume = volume
        return volume

    async def set_volume(self, volume, source='page'):
        """The device volume (page, voice, keys). While a ring or a preview has the speaker, it is what
        comes back afterwards."""
        async with self.volume_lock:
            volume = await self._apply_volume(volume)
        self.events.publish('volume', {'volume': volume, 'source': source})
        return volume

    async def _apply_volume(self, volume):
        """set_volume under volume_lock."""
        volume = max(0, min(100, int(volume)))
        if self.held_volume is not None:
            self.held_volume = volume
            self._write_ring_state()
        else:
            await mcp.set_volume(volume)
        self.volume = volume
        return volume

    async def volume_step(self, delta):
        """A volume key. Key repeat fires every ~100 ms: one change at a time, each from the current
        volume. While an alarm rings only that ring is louder or quieter: the alarm volume setting and
        the device volume (put back when it stops) stay."""
        ring = self.ring
        if ring:
            async with self.volume_lock:
                if self.ring is not ring or not ring.accepting:
                    return
                ring.volume = max(0, min(100, ring.volume + delta))
                if self.held_volume is not None:
                    await mcp.set_volume(ring.volume)
                # else the ring hasn't switched the speaker yet: it will, to this volume (_hold_speaker)
            self.events.publish('volume', {'volume': ring.volume, 'source': 'key', 'ring': True})
            return
        async with self.volume_lock:   # read and write as one step, or two quick presses make one
            current = self.held_volume if self.held_volume is not None else await mcp.get_volume()
            if current is None:
                return
            volume = await self._apply_volume(current + delta)
        self.events.publish('volume', {'volume': volume, 'source': 'key'})

    def _ring_state_path(self):
        return self.alarms.dir / 'ring.json'

    def _write_ring_state(self):
        try:
            alarms.write_atomic(self._ring_state_path(), json.dumps({'volume': self.held_volume}).encode())
        except OSError as e:
            log.warning('cannot save the volume to put back: %s', e)

    async def _hold_speaker(self, level):
        """Switch the speaker to `level` (or level() read under the lock: a ring's volume the keys may
        have changed meanwhile) for a ring or a preview; the device volume is saved first, so that a
        crash or a power cut in between still gets it back (_restore_volume)."""
        async with self.volume_lock:
            level = level() if callable(level) else level
            if self.held_volume is None:
                before = await mcp.get_volume()
                self.held_volume = before if before is not None else self.volume
                if self.held_volume is not None:
                    self._write_ring_state()
            await mcp.set_volume(level)

    async def _release_speaker(self):
        async with self.volume_lock:
            if self.held_volume is None:
                return
            volume, self.held_volume = self.held_volume, None
            await mcp.set_volume(volume)
            self.volume = volume
            try:
                self._ring_state_path().unlink()
            except FileNotFoundError:
                pass

    async def _restore_volume(self):
        """At start: a ring that never ended (the client crashed, the power was cut) left the speaker at
        the alarm volume. Put the device volume back."""
        path = self._ring_state_path()
        try:
            before = json.loads(path.read_text())['volume']
        except FileNotFoundError:
            before = None
        except (ValueError, KeyError, TypeError):
            log.warning('%s is unreadable', path)
            before = None
        if isinstance(before, (int, float)) and not isinstance(before, bool):
            log.info('the last ring did not end: volume back to %d', before)
            await mcp.set_volume(before)
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        await self.device_volume()

    async def set_alarm_volume(self, volume=None, change=None):
        """Page or voice: volume (0-100) or change (from the alarm volume now)."""
        if volume is None:
            if change is None:
                raise ValueError('volume or change is needed')
            volume = self.alarm_volume + int(change)
        self.alarm_volume = max(0, min(100, int(volume)))
        config.save(alarm_volume=self.alarm_volume)
        log.info('alarm volume: %d', self.alarm_volume)
        self.publish_alarms()
        return self.alarm_volume

    def set_alarm_tone(self, name):
        if name not in alarms.TONES:
            raise ValueError(f'tone must be one of {list(alarms.TONES)}')
        self.alarm_tone = name
        config.save(alarm_tone=name)
        self.publish_alarms()
        return name

    async def preview_tone(self, name):
        """The settings' 试听: one phrase of the tone at the alarm volume."""
        if name not in alarms.TONES:
            raise ValueError(f'tone must be one of {list(alarms.TONES)}')
        if self.ring:
            return
        # cancel the old one now (a task cancelled before it first runs never would) and let the new
        # one wait for it to put the volume back
        previous = self.preview
        if previous:
            previous.cancel()
        self.preview = asyncio.create_task(self._play_preview(name, previous))

    async def _play_preview(self, name, previous=None):
        if previous and not previous.done():
            await asyncio.wait([previous])   # not `await previous`: a cancel of this one must still stop it
        sound = alarms.tone(name)
        n = min(len(sound) - int(OUT_RATE * alarms.TONE_GAP), int(OUT_RATE * PREVIEW_SECONDS))
        sound = sound[:n].copy()                       # a piece: only its first seconds, faded out
        fade = min(n, int(OUT_RATE * 0.6))
        sound[n - fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
        try:
            await self._hold_speaker(self.alarm_volume)
            self.audio.player.push(sound)
            await asyncio.sleep(n / OUT_RATE + 0.1)
        finally:
            self.audio.player.trim(0)
            # cancelled (another tap, the settings closed, a ring) halfway through putting the volume
            # back would leave the speaker at the alarm volume: let it finish
            await asyncio.shield(self._release_speaker())

    async def _stop_preview(self):
        task, self.preview = self.preview, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            async with self.volume_lock:
                pass   # its shielded _release_speaker has put the volume back

    # ---- countdowns, alarms and reminders (alarms.py) ----

    # ---- Bluetooth speaker (bt.py) ----

    def background_target(self):
        """How loud a phone's music plays: muted while an alarm rings or a tone is tried, lowered while
        talking (from the wake to the end of the reply) or a local sound plays, else full."""
        # a preview that played to its end stays in self.preview (finished) until the next one:
        # only one still playing mutes the phone
        if self.ring or (self.preview and not self.preview.done()) or (self.intercom and self.intercom.active):
            return 0.0
        if self.state != 'idle' or self.audio.player.buffered() > 0:
            return BACKGROUND_DUCKED
        return 1.0

    async def _bluetooth_loop(self):
        paused_for = None   # the ring the phones were asked to pause for
        while True:
            await on_beat(0.1)
            target = self.background_target()
            self.audio.background.target = target
            self.audio.muted = self._silenced()
            if self.airplay:
                self.audio.airplay.target = target
            if self.ring is None:
                paused_for = None
            elif self.ring.accepting and self.ring is not paused_for:
                paused_for = self.ring
                if self.bt.streaming():
                    log.info('alarm: asking the phone to pause')
                    await self.bt.pause()   # it doesn't resume by itself: the user plays on from the phone

    # ---- 视频对讲（intercom.py，设计画布第 51 块） ----

    def _call_active(self, active):
        """来电、通话开始或结束：回声消除、背景音乐（_bluetooth_loop 每 0.1 秒按 background_target 调）、电台。"""
        self.audio.aec_hold = active or self.hub.connected or self.state == 'connecting'
        self.screen.poke()
        if active:
            if self.media:
                bg.spawn(self.media.stop(), name='call-media-stop')
            if self.in_turn():
                bg.spawn(self.abort(), name='call-abort')

    def _call_ring(self):
        self.screen.poke()
        if not self.ring:
            try:
                self.audio.player.push(alarms.reminder_chime())
            except Exception:
                log.exception('call ring')

    # ---- 门口来人（door.py，设计画布第 86 块） ----

    async def door_event(self, e):
        """网关送来一条：睡眠时段、勿扰时只在后台开了「睡觉时也弹」才弹；弹了就亮屏，平常「叮咚」一声。
        静音、正在对话或对讲、同一个触发又来、后台点的测试：不出声。"""
        night = bool(self.sleeping) or self.dnd_active()
        if night and not e.get('night') and not e.get('test'):
            log.info('door: %s (%s), sleeping or DND: not shown', e.get('why'), e.get('name'))
            return
        fresh = self.door.show(e)
        log.info('door: %s (%s)%s', e.get('why'), e.get('name'), '' if fresh else ' again')
        self.screen.poke()
        busy = self.in_turn() or bool(self.intercom and self.intercom.active) or bool(self.ring)
        if fresh and not (night or busy or e.get('test') or self._silenced()):
            try:
                self.audio.player.push(alarms.doorbell_chime())
            except Exception:
                log.exception('door chime')

    async def door_action(self, action):
        """页面上的按钮：close 收起、more 再看一分钟、show 打开（「看看门口」，没人按门铃也能看）。"""
        if action == 'close':
            self.door.close()
        elif action == 'more':
            self.door.more()
        elif action == 'show':
            await self.door_show()
        else:
            raise ValueError('不认识的操作')
        return self.door.view() or {'open': False}

    async def door_show(self):
        try:
            info = await self.door.info()
        except Exception as e:
            raise ValueError('连不上小麦网关，看不了门口') from e
        if not info.get('available'):
            raise ValueError('这台还没接 Home Assistant：在网关后台「外部服务 › 家里的系统」里填好，再选门口摄像头')
        if not info.get('camera'):
            raise ValueError('网关后台还没选门口摄像头（外部服务 › 家里的系统 › Home Assistant › 设置）')
        self.door.show({'id': f'ask-{int(time.time())}', 'why': '门口', 'name': '你要看的', 'camera': True}, asked=True)
        self.screen.poke()

    async def call_action(self, action, value=None):
        ic = self.intercom
        if action == 'accept':
            await ic.accept()
        elif action == 'decline':
            await ic.decline()
        elif action == 'hangup':
            await ic.hangup()
        elif action == 'mute':
            ic.set_muted(value)
        elif action == 'camera':
            ic.set_camera_off(value)
        elif action == 'auto_answer':
            config.save(intercom=ic.set_auto_answer(value))
        else:
            raise ValueError('不认识的操作')
        return ic.view()

    async def call_info(self):
        try:
            return await self._hub_http('/kiosk/call/info')
        except Exception:
            return {'ok': False, 'url': None, 'reason': '连不上小麦网关'}

    async def airplay_set(self, install=False, enabled=None, name=None, mirror=None, mirror_install=False):
        """设置 › 网络 › AirPlay（设计画布第 49 块）：安装、开关、名字；屏幕镜像的安装和开关。"""
        if install:
            await self.airplay.install()
        if mirror_install:
            await self.airplay.mirror.install()
            mirror = True if mirror is None else mirror
        view = await self.airplay.set(enabled, name, mirror)
        config.save(airplay=self.airplay.saved())
        self.cfg['airplay'] = self.airplay.saved()
        return view

    async def set_hub_node(self, on):
        """「接入的服务」里的「当智能中枢的蓝牙节点」开关（设计画布第 73 块）：存下来，开了就去连智能中枢。"""
        config.save(hub_node=bool(on))
        self.cfg['hub_node'] = bool(on)
        return await self.hub_node.set_enabled(on)

    async def bluetooth(self, enabled=None, window=None, remove=None, disconnect=None):
        """The page's Bluetooth controls: the switch (stored), the "add a phone" window, forgetting a phone."""
        ok = True
        if enabled is not None:
            ok = await self.bt.set_enabled(bool(enabled))
            config.save(bluetooth=bool(enabled))
        if window is not None:
            ok = await self.bt.open_window(bool(window))
        if remove:
            ok = await self.bt.remove(remove)
        if disconnect:
            ok = await self.bt.disconnect(disconnect)
        return ok

    def alarm_view(self):
        now = time.time()
        ring = self.ring
        return {'synced': self.clock_ok, 'items': [self.alarms.view(i, now) for i in self.alarms.active()],
                'missed': self.alarms.missed[::-1],
                'ringing': ring and {'items': [self.alarms.view(i, now) for i in ring.items],
                                     'notes': ring.notes, 'started': ring.started},
                'volume': self.alarm_volume, 'tone': self.alarm_tone, 'tones': alarms.TONES}

    # ---- 温柔叫醒（gentle.py，设计画布第 46 块） ----

    async def _gentle_tick(self, now):
        step = self.gentle.tick(self.alarms.active(), now, ringing=bool(self.ring))
        if not step:
            return
        what, level = step
        if what == 'start':
            a = self.gentle.active
            log.info('gentle wake: alarm %s at %s, %d min ahead', a['id'], time.strftime('%H:%M', time.localtime(a['at'])),
                     round((a['at'] - now) / 60))
            self.screen.sunrise(0)
            if self.gentle.settings['birds'] and self.media:
                await self.media.gentle_birds(a['at'])
        elif what == 'step':
            self.screen.sunrise(level)
        else:
            await self._gentle_end()
        self.events.publish('gentle', self.gentle.view(now))

    async def _gentle_end(self, touched=False):
        """叫醒结束：响铃接手、闹钟没了、或者用户碰了屏幕。屏幕回到用户的亮度（碰了就是活动，照常亮着）。"""
        self.screen.sunrise(None)
        if touched:
            self.screen.poke()
        if self.media and self.media.now and self.media.now.get('kind') == 'gentle':
            await self.media.stop()

    async def gentle_stop(self):
        if self.gentle.stop():
            log.info('gentle wake stopped by a touch')
            await self._gentle_end(touched=True)
            self.events.publish('gentle', self.gentle.view(time.time()))
        return self.gentle.view(time.time())

    def set_gentle(self, **changes):
        self.gentle.settings = gentle.normalize({**self.gentle.settings, **changes})
        config.save(gentle_wake=self.gentle.settings)
        view = self.gentle.view(time.time())
        self.events.publish('gentle', view)
        return view

    # ---- 专注计时（focus.py，设计画布第 47 块） ----

    def _focus_publish(self):
        config.save(focus=self.focus.saved())
        view = self.focus.view()
        self.events.publish('focus', view)
        return view

    async def _focus_sounds(self, on):
        if not self.media:
            return
        if on and self.focus.sounds and self.focus.ends:
            await self.media.play_mix(self.focus.sounds, self.focus.ends)
        elif not on and self.media.now and self.media.now.get('kind') == 'focus':
            await self.media.stop()

    async def focus_action(self, action, minutes=None, sounds=None, with_study=None):
        if with_study is not None and action in (None, 'start'):      # 专注页的「学习陪伴」那一行
            if with_study and camera.available():
                if self.study.start(time.time(), source='focus' if action == 'start' or self.focus.phase else None):
                    await self._study_switched('on')
            elif not with_study and self.study.stop():
                await self._study_switched('off')
        if sounds is not None:
            self.focus.set_sounds(sounds)
            if self.focus.phase and self.focus.ends:      # 正在专注：换声音马上生效
                await self._focus_sounds(bool(self.focus.sounds))
        if action is None and minutes in focus.MINUTES and not self.focus.phase:   # 只是选时长
            self.focus.minutes = minutes
        if action == 'start':
            self.focus.start(minutes)
            await self._focus_sounds(True)
        elif action == 'break':
            self.focus.start(phase='break')
            await self._focus_sounds(True)
        elif action == 'pause':
            self.focus.pause()
            await self._focus_sounds(False)
        elif action == 'resume':
            self.focus.resume()
            await self._focus_sounds(True)
        elif action == 'stop':
            self.focus.stop()
            await self._focus_sounds(False)
            if self.study.source == 'focus' and self.study.stop():
                await self._study_switched(None)
        return self._focus_publish()

    async def _focus_tick(self, now):
        ended = self.focus.tick(now)
        if not ended:
            return
        log.info('focus: %s ended', ended)
        await self._focus_sounds(False)
        if ended == 'focus' and self.study.source == 'focus' and self.study.stop():   # 跟着专注开的，跟着关
            await self._study_switched(None)
        if not self.ring:
            try:
                self.audio.player.push(alarms.reminder_chime())   # 响一声，不用闹钟铃声
            except Exception:
                log.exception('focus chime')
        self.screen.poke()
        self._focus_publish()

    # ---- 学习陪伴（study.py，设计画布第 48 块） ----

    def study_view(self):
        return {**self.study.view(time.time()), 'camera': camera.available()}

    def _study_publish(self, said=None):
        on = self.study.saved()
        if on != self.cfg.get('study_on'):     # 开着、关了都记下：客户端重启后照旧（以前只在内存里，一重启就关了）
            self.cfg['study_on'] = on
            if on:
                config.save(study_on=on)
            else:
                config.unset('study_on')
        view = self.study_view()
        self.events.publish('study', {**view, 'said': said})
        return view

    async def _study_switched(self, how):
        """开了、关了：发给页面；how 是 'on' / 'off' / 'auto_off' 时说一句（跟着专注关的不说）。"""
        log.info('study companion %s', 'on' if self.study.enabled else 'off')
        if not self.study.enabled:          # 关上了：今天的摘要报给网关「孩子和学习」
            try:
                day = self.study.day(datetime.date.today().isoformat())
                self.kid_report('study', minutes=day['minutes'], present_minutes=day['present_minutes'],
                                focus_pct=day['focused_pct'] or 0, reminders=day['reminder_total'])
            except Exception:
                log.exception('study summary')
        if not self.study.enabled and self.study_task and not self.study_task.done():
            self.study_task.cancel()
        self._study_publish()
        if how and not self.in_turn() and self.ring is None:
            bg.spawn(self._say_local(study.SWITCH[how]), name='study-switch')

    async def study_control(self, enabled=None, settings=None, speak=True):
        """页面、语音：开关，或改设置（多久看一次、开多久自动关、提醒哪些）。"""
        if settings is not None:
            self.study.settings = study.normalize({**self.study.settings, **settings})
            config.save(study=self.study.settings)
        if enabled is True:
            if not camera.available():
                raise ValueError('这台设备没有能用的摄像头')
            if self.study.start(time.time()):
                await self._study_switched('on' if speak else None)
        elif enabled is False and self.study.stop():
            await self._study_switched('off' if speak else None)
        return self._study_publish()

    async def _study_tick(self, now):
        s = self.study
        if s.auto_off_due(now):
            s.stop()
            await self._study_switched('auto_off')
            return
        if not s.due(now) or (self.study_task and not self.study_task.done()):
            return
        s.scheduled(now)
        # 对话、闹钟在响、正在用摄像头拍照时这一次不看
        if self.in_turn() or self.ring is not None or (self.photo and self.photo.get('camera')):
            return
        self.study_task = bg.spawn(self._study_check(), name='study-check')

    async def _study_check(self):
        """连拍 BURST 张 → 网关的看图模型 → 要不要提醒。照片只在内存里。"""
        shots = []
        await self.camera.acquire()          # 连拍期间摄像头一直开着（不然每张都要重开）
        try:
            for i in range(study.BURST):
                if i:
                    await asyncio.sleep(study.GAP)
                shots.append(await self.camera.shoot())
        except Exception as e:
            log.warning('study: camera: %s', e)
            self.study.failed('摄像头没拍成', time.time())
            self._study_publish()
            return
        finally:
            self.camera.release()
        form = aiohttp.FormData()
        for i, jpeg in enumerate(shots):
            form.add_field('photo', jpeg, filename=f'{i}.jpg', content_type='image/jpeg')
        url = (f"{self.cfg['hub_http']}/kiosk/study/check?"
               + urllib.parse.urlencode({'device': self.cfg['device_id'], 'gap': study.GAP}))
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
                async with s.post(url, data=form) as r:
                    data = await r.json(content_type=None)
        except Exception as e:
            log.warning('study: hub: %s', e)
            data = {'ok': False, 'error': '连不上小麦网关'}
        del shots, form
        if not self.study.enabled:
            return                            # 看的时候被关了
        if not data.get('ok'):
            self.study.failed(data.get('error') or '没看成', time.time())
            self._study_publish()
            return
        say, issue = self.study.judge(data['result'], time.time())
        log.info('study: %s%s', study.describe(data['result']) or data['result'].get('activity'),
                 f' -> remind {issue}' if issue else '')
        if say and not self.in_turn() and self.ring is None:
            self._study_publish(said={'text': say, 'issue': study.NAMES.get(issue, '')})
            self.screen.poke()
            await self._say_local(say)
        else:
            self._study_publish()

    def _usb_changed(self, view):
        self.events.publish('usb', view)
        if not view.get('importing'):
            self.events.publish('standby', self.standby_view())   # 导入完：相册变了

    def publish_alarms(self):
        self.events.publish('alarms', self.alarm_view())

    async def create_alarm(self, kind, label='', say='', repeat=None, **when):
        """From the model (mcp.py). Raises ValueError with a sentence for it."""
        if not alarms.clock_synced():
            raise ValueError('设备时间还没和网络对上（刚开机或没联网），现在设不准，请过一会儿再试')
        item = self.alarms.create(kind, label, say, repeat, **when)
        if kind == 'reminder':
            bg.spawn(self._make_clip(item))
        self.publish_alarms()
        return self.alarms.view(item)

    async def delete_alarm(self, item_id):
        """Page or voice. A ringing entry stops ringing first."""
        if self.ring and any(i['id'] == item_id for i in self.ring.items):
            if len(self.ring.items) == 1:
                await self.stop_alarm()
            else:
                self.ring.items = [i for i in self.ring.items if i['id'] != item_id]
        item = self.alarms.remove(item_id)
        self.publish_alarms()
        return item and self.alarms.view(item)

    async def snooze_alarm(self, minutes=alarms.SNOOZE_MINUTES):
        """再睡: the entry ringing now, or rung in the last 15 minutes, rings again in `minutes`
        (hung on that entry: its repeat and words stay). [] when there is none."""
        ring = self.ring
        if ring:
            ring.request_stop(minutes)
            await asyncio.shield(ring.task)
            found = ring.snoozed if ring.snooze_minutes == minutes else []
        else:
            found = self.alarms.snooze(minutes)
            self.publish_alarms()
        return [self.alarms.view(i) for i in found]

    def clear_missed(self):
        self.alarms.clear_missed()
        self.publish_alarms()

    async def _make_clip(self, item):
        """A reminder's words, synthesised by the hub now and kept with it: when it is due it is
        played without the hub. If that fails it only rings, and the screen shows the words."""
        text = item['say'] or (f"提醒你，{item['label']}" if item['label'] else '提醒时间到了')
        wav = await self._speech(text)
        if self.alarms.set_clip(item['id'], wav):
            self.publish_alarms()

    async def _speech(self, text):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TTS_TIMEOUT)) as s:
                async with s.post(self.cfg['hub_http'] + '/kiosk/tts', json={'text': text}) as r:
                    if r.status == 200:
                        return await r.read()
                    log.warning('the hub did not synthesise %r: %s %s', text, r.status, await r.text())
        except Exception as e:
            log.warning('the hub did not synthesise %r: %s', text, e)
        return None

    async def _alarm_loop(self):
        await self._restore_volume()
        last_tidy = 0.0
        while True:
            try:
                now = time.time()
                if self.clock_ok and now - last_tidy > 60:   # by a clock that is right
                    last_tidy = now
                    before = (len(self.alarms.items), len(self.alarms.missed))
                    self.alarms.tidy(now)
                    if (len(self.alarms.items), len(self.alarms.missed)) != before:
                        self.publish_alarms()
                    self._auto_update_tick(now)
                await self._alarm_tick(now)
            except Exception:
                log.exception('alarm scheduler')
            await asyncio.sleep(1)

    def _auto_update_tick(self, now):
        """凌晨自动更新（设置 → 系统 → 软件更新）：每晚最多请求一次。"""
        if not self.cfg.get('auto_update'):
            return
        t = datetime.datetime.fromtimestamp(now)
        minute = t.hour * 60 + t.minute
        if not update.NIGHT[0] <= minute < update.NIGHT[1]:
            return
        day = t.date().isoformat()
        if self.cfg.get('auto_update_day') == day or self.powering_off:
            return
        if self.media and (self.media.view() or {}).get('playing'):
            return
        if any(now - 60 <= due <= now + 180 for item in self.alarms.items
               if (due := alarms.due(item)) is not None):
            return
        want = update.nightly_request(update.read(), minute, self.state == 'idle')
        if want and self.update_request('install', *want)['ok']:
            self.cfg['auto_update_day'] = day
            config.save(auto_update_day=day)
            log.info('auto update at night: client %s system %s', *want)

    async def countdown_tool(self, body):
        """倒数日的语音工具：转给本机工具箱的 /api/home/countdowns/tool（toolbox.py），回 {success, text}。"""
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
                async with s.post(f"http://127.0.0.1:{self.cfg.get('port') or 8090}/api/home/countdowns/tool", json=body) as r:
                    data = await r.json(content_type=None)
        except Exception as e:  # noqa: BLE001
            return {'success': False, 'reason': f'倒数日暂时用不了（{type(e).__name__}）'}
        if body.get('action') not in ('open',):
            self.events.publish('countdowns', {'changed': time.time()})
        return {'success': bool(data.get('ok', True)), 'text': data.get('text') or ''}

    def set_auto_update(self, enabled):
        self.cfg['auto_update'] = bool(enabled)
        config.save(auto_update=bool(enabled))
        self.events.publish('auto_update', {'enabled': bool(enabled)})
        return bool(enabled)

    async def _alarm_tick(self, now):
        synced = alarms.clock_synced()
        if synced != self.clock_ok:
            self.clock_ok = synced
            log.info('system clock %s', 'synchronised: alarms on' if synced else 'not synchronised: alarms paused')
            self.publish_alarms()
        if not synced:
            return
        await self._gentle_tick(now)
        await self._focus_tick(now)
        await self._study_tick(now)
        if self.ring and not self.ring.accepting:
            return   # the ring is ending: what is due now rings on its own once it has
        before = len(self.alarms.missed)
        items, notes = self.alarms.take_due(now, self.ring.items if self.ring else ())
        if items and self.ring:
            # due while another rings: they ring together, and the ring lasts its full time from now
            self.ring.join(items, notes, now, time.monotonic())
            log.info('joined the ring: %s', [(i['id'], i['kind'], i['label']) for i in items])
            self.publish_alarms()
        elif items:
            self.ring = Ring(items, notes, now, self.alarm_volume)
            self.ring.task = asyncio.create_task(self._ringing(self.ring))
        elif len(self.alarms.missed) != before:
            self.publish_alarms()

    async def _ringing(self, ring):
        note = None
        log.info('ringing: %s%s', [(i['id'], i['kind'], i['label']) for i in ring.items],
                 f" ({'；'.join(ring.notes)})" if ring.notes else '')
        try:
            await self._stop_preview()
            if not ring.accepting:
                return
            if self.in_turn():
                await self.abort()
            self.uploading = self.listen_after_reply = False
            self.deadline = None
            self.set_state('idle')
            self.screen.alarm(True)
            self.publish_alarms()
            if not ring.accepting:
                return
            await self._hold_speaker(lambda: ring.volume)
            if not ring.play():
                return
            note = asyncio.create_task(self._speech('，'.join(ring.notes))) if ring.notes else None
            clips, phrase, chime = {}, None, None
            start = time.monotonic()
            round_over = 0.0
            while ring.accepting:
                now = time.monotonic()
                end = max(start, ring.last_alarm) + alarms.RING_SECONDS
                reminder_end = max(start, ring.last_reminder) + alarms.REMINDER_SECONDS
                # only reminders: the chime and their words a few times; an alarm or countdown among
                # them: the tone over and over, up to RING_SECONDS
                reminders = all(i['kind'] == 'reminder' for i in ring.items)
                if reminders and now >= reminder_end and now >= round_over:   # its words finished, not cut off
                    break
                if not reminders and now >= end:
                    break
                if self.audio.player.buffered() < 0.3 and not (reminders and now >= reminder_end):
                    words = []
                    if note and note.done():
                        words += self._clip_sound(note.result())   # once, in the first round it is ready for
                        note = None
                    for item in ring.items:
                        if item['kind'] == 'reminder' and item.get('clip'):
                            if item['id'] not in clips:
                                clips[item['id']] = self._clip_sound(self.alarms.clip_path(item))
                            words += clips[item['id']]
                    if reminders:
                        chime = alarms.reminder_chime() if chime is None else chime
                        sound = overlay(chime, np.concatenate(words), alarms.CHIME_SPEECH_AT) if words else chime
                        round_over = now + self.audio.player.buffered() + len(sound) / OUT_RATE
                        sound = np.concatenate([sound, np.zeros((int(OUT_RATE * alarms.REMINDER_PAUSE), 2), np.float32)])
                    else:
                        phrase = alarms.tone(self.alarm_tone) if phrase is None else phrase
                        sound = np.concatenate([phrase] + words)
                    self.audio.player.push(sound)
                try:
                    await asyncio.wait_for(ring.stop.wait(), 0.1)
                    break
                except asyncio.TimeoutError:
                    pass
            if ring.accepting:
                log.info('nobody stopped the ring in %.0f s: noted as missed', time.monotonic() - start)
        except Exception:
            # whoever awaits this (stop_alarm from the wake word) must not fail with it
            log.exception('the ring failed')
        finally:
            ring.release()
            if note:
                note.cancel()
                await asyncio.gather(note, return_exceptions=True)
            try:
                self.audio.player.trim(0)
            except Exception:
                log.exception('cannot drain ring audio')
            try:
                self.screen.alarm(False)
            except Exception:
                log.exception('cannot reset alarm display')
            try:
                await self._release_speaker()
            except Exception:
                log.exception('cannot restore speaker after ring')
            try:
                ring.snoozed = self.alarms.finish(ring.items, ring.started, ring.stop.is_set(),
                                                  fired=ring.fired, snooze_minutes=ring.snooze_minutes)
            except Exception:
                log.exception('cannot save finished alarms')
            finally:
                ring.finish()
                self.ring = None
            self.publish_alarms()
            self.set_state(self.state)

    @staticmethod
    def _clip_sound(source):
        """A spoken clip (a wav file, or the hub's wav bytes) and a pause after it, as a list to concatenate."""
        if not source:
            return []
        try:
            x = load_wav(io.BytesIO(source) if isinstance(source, bytes) else source)
        except Exception as e:
            log.warning('cannot play a reminder clip: %s', e)
            return []
        return [x, np.zeros((int(OUT_RATE * CLIP_GAP), 2), np.float32)]

    async def stop_alarm(self):
        """停止 on the page, or the wake word: the ring ends (a one-off is done, a repeating one waits
        for its next time)."""
        ring = self.ring
        if not ring:
            return False
        ring.request_stop()
        await asyncio.shield(ring.task)
        return True

    # ---- models (the hub's local-only /kiosk/llm endpoints) ----

    # ---- 设备健康上报、后台截图（health.py、kiosk_shot.py，设计画布第 83 块） ----

    async def _health_loop(self):
        """每分钟报一次健康状况给网关；网关没回就下一分钟再报。"""
        self.health_reporter = health.Health()   # 不能叫 self.health：那是 /api/health 用的方法
        hub_ms = None
        while True:
            await asyncio.sleep(HEALTH_EVERY)
            try:
                system = (update.read().get('system') or {}).get('current')
            except Exception:  # noqa: BLE001
                system = None
            report = await asyncio.get_running_loop().run_in_executor(None, lambda: self.health_reporter.report(
                device=self.cfg['device_id'], version=__version__, system=system, state=self.state, hub_ms=hub_ms,
                view=self.screens.current, quiet=self.quiet_view()))
            t0 = time.monotonic()
            try:
                await self._hub_http('/kiosk/health', report)
                hub_ms = round((time.monotonic() - t0) * 1000)
            except Exception as e:  # noqa: BLE001
                hub_ms = None
                log.info('health report: the hub did not take it (%s)', type(e).__name__)

    async def _send_screenshot(self):
        """屏幕浏览器把现在的页面画成图，传给网关（只留最新一张）。"""
        try:
            png = await kiosk_shot.take()
        except kiosk_shot.ShotError as e:
            log.warning('screenshot: %s', e)
            png, why = None, str(e)
        url = f"{self.cfg['hub_http']}/kiosk/screenshot?" + urllib.parse.urlencode({'device': self.cfg['device_id']})
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
                if png:
                    async with s.post(url, data=png, headers={'Content-Type': 'image/png'}) as r:
                        log.info('screenshot sent (%d KB, hub %s)', len(png) // 1024, r.status)
                else:
                    async with s.post(url, json={'error': why}) as r:
                        pass
        except Exception as e:  # noqa: BLE001
            log.warning('screenshot: could not send it (%s)', type(e).__name__)

    async def _hub_http(self, path, body=None):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
            if body is None:
                async with s.get(self.cfg['hub_http'] + path) as r:
                    return await r.json(content_type=None)
            async with s.post(self.cfg['hub_http'] + path, json=body) as r:
                return await r.json(content_type=None)

    async def refresh_models(self):
        """Ask the hub for its models; False when it didn't answer (down, or still starting)."""
        try:
            data = await self._hub_http('/kiosk/llm?' + urllib.parse.urlencode({'device': self.cfg['device_id']}))
        except Exception:
            return False
        self._apply_models(data)
        return True

    def _apply_models(self, data):
        options = [describe(o) for o in data.get('options', [])]
        models = {'current': next((o for o in options if o['entry'] == data.get('selected')), None),
                  'options': options}
        if models != self.models:
            self.models = models
            self.events.publish('model', models)
            if self.hub.connected and self.entry and models['current'] and models['current']['entry'] != self.entry:
                self.entry = models['current']['entry']
                self.events.publish('thread', {'entry': self.entry, 'messages': self.threads.get(self.entry, [])})
            elif not self.entry:
                # also while connected with nothing said yet (e.g. just after an interrupt reconnected)
                self.events.publish('thread', {'entry': self.view_entry(), 'messages': self.threads.get(self.view_entry(), [])})

    async def set_model(self, kind, vendor, entry=None):
        # entry names the model on the hub; a Grok Bot is only identified by it (its vendor is shared)
        if self.in_turn():
            # the answer in flight belongs to the old model: stop it rather than file it under the new one
            await self.abort()
        try:
            result = await self._hub_http('/kiosk/llm/use', {'kind': kind, 'vendor': vendor, 'entry': entry,
                                                             'device': self.cfg['device_id']})
        except Exception as e:
            result = {'ok': False, 'error': str(e)}
        if result.get('ok') and 'options' in result:
            self._apply_models(result)   # the hub answers with the new list (an older hub doesn't)
        else:
            await self.refresh_models()
        return {k: v for k, v in result.items() if k not in ('options', 'selected', 'default', 'kind', 'vendor')}

    async def _model_poller(self):
        # often while the hub is down (after a boot the page would show no models for over a minute),
        # then only to notice changes made in the hub's admin page
        while True:
            up = await self.refresh_models()
            if up and not self.history_loaded:
                await self.load_history()   # at start, or once the hub is up
            await asyncio.sleep(MODEL_POLL if up else MODEL_RETRY)

    # ---- timers ----

    async def _ticker(self):
        last_level = 0.0
        while True:
            await on_beat(0.1)
            now = time.monotonic()
            stalled = self.audio.stalled()
            if stalled:
                # PipeWire restarted (or died): the streams won't come back by themselves. systemd
                # restarts the service, which waits for PipeWire's socket and opens them again.
                log.error('audio is dead (%s): exiting to be restarted', stalled)
                os._exit(1)
            if self.uploading and self.audio.mic_level > SPEECH_RMS:
                self.speech_end = now
                if self.recognising:   # talking again: the hub listens on
                    self.recognising = False
                    self.set_state(self.state)
                if self.deadline:   # still talking
                    self.deadline = min(max(self.deadline, now + 2.5), self.listen_since + MAX_LISTEN)
            if self.uploading and self.listen_mode == 'manual' and now > self.listen_since + MAX_LISTEN:
                # push-to-talk held (or a release lost) for too long: the hub buffers all of it
                log.info('push-to-talk open for %d s: stopping it', MAX_LISTEN)
                await self.ptt_stop()
            if self.deadline and now > self.deadline:
                if self.state == 'listening' and self.uploading:
                    # a hub that sends VAD events has answered everything it heard unless one is pending.
                    # In a follow-up window (heard) only that counts: an older hub would make any noise
                    # after a reply wait 15 s
                    waiting = self.hub_pending or (not self.heard and not self.hub.features.get('vad_end'))
                    if self.speech_end > self.listen_since and waiting:
                        # they did talk; a long sentence takes the hub a while to recognise, so
                        # close the mic but wait for its text before saying "didn't catch that"
                        # (or, in a follow-up window, before going idle: its answer would be lost)
                        self.uploading = False
                        self.awaiting_text = True
                        self.deadline = now + RECOGNITION_WAIT
                        self.set_state('thinking')
                    else:
                        await self.stop_uploading(missed=not self.heard)
                elif self.state == 'thinking' and not self.uploading:
                    missed, self.awaiting_text = self.awaiting_text and not self.heard, False
                    await self.stop_uploading(missed=missed)
            if (self.state in ('listening', 'speaking') or self.wake_rec is not None) and now - last_level >= 0.1:
                last_level = now
                self.events.publish('level', {'mic': round(self.audio.mic_level, 4),
                                              'out': round(self.audio.player.level, 4)})


def dumps(data):
    return json.dumps(data, ensure_ascii=False)
