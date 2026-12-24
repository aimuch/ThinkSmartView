"""管理后台的 HTTP 接口。

安全约定：
- 首次打开后台时设置密码，从哪台设备访问都可以（部署到云端服务器时也能直接设置）。
- 登录后用 HttpOnly + SameSite=Strict 的 cookie 保持会话；写操作只接受 JSON 请求。
- API Key 只写不读：接口永远不返回完整的 Key。

页面使用的接口（/admin/api/llm、asr、tts、intent 等）只暴露后台要管理的内容，并做取值校验。

本机设备接口（/kiosk/*）给和网关装在同一台机器上的设备客户端用（例如带屏幕的语音终端），不用登录，
只接受本机直接发来的请求，见 _from_this_machine。
"""

import asyncio
import copy
import functools
import io
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aiohttp import web

from config.config_loader import get_project_dir
from config.logger import setup_logging
from core.admin import assets, auth, backup, brand, catalog, config_store, connections, pages, pipeline, plugin_settings, presence, updater
from core.admin.grokbot import GrokBotAdmin
from core.admin.status import _claude_version, collect_status
from core import billing
from core.admin.device_actions import DeviceActions
from core.admin.device_live import DeviceLive
from core.agent import album, chat_history, device_health, family, health, llm_router, media, photo_ask, reports
from core.utils import local_voiceprint  # noqa: F401  导入时会初始化日志（asyncio.run），不能放到请求里再导入
from core.agent.agent_session import ErrorKind
from core.agent.grokbot_client import GrokBotError
from core.utils.modules_initialize import initialize_modules
from core.utils.textUtils import EMOJI_MAP
from core.utils.atomic_file import write_json

TAG = __name__

# 后台的同步操作（读写配置、测试连接、查 Claude 版本）用自己的线程：默认线程池和语音识别等共用，
# 被卡住的操作（如连不上的测试连接）占满它时，保存要排队十几秒，识别也跟着变慢
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="admin")

# 测试连接最多等这么久：连不上（地址被墙时连接不报错、一直没回应）就尽快告诉用户，也不占着线程。
# connect 只管建立连接（TCP + TLS，走代理、连国外也就一两秒）；模型想多久算在 read 里，
# 它是两段数据之间最多等多久。测试用流式请求、收到第一个字就停，推理型模型（如 deepseek-reasoner）
# 先想十几秒再出字也等得到
TEST_TIMEOUT = {"connect": 10.0, "read": 60.0, "write": 5.0, "pool": 2.0}
logger = setup_logging()
COOKIE_NAME = "xz_admin"
STATIC_DIR = Path(__file__).parent / "static"
LOGO_NAME = re.compile(r"[a-z0-9-]+\.svg")
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
EMOTION_EMOJI = {name: emoji for emoji, name in EMOJI_MAP.items()}
KIOSK_ASR_MAX_BYTES = 16000 * 2 * 10  # /kiosk/asr 最多 10 秒音频
KIOSK_TTS_MAX_CHARS = 200  # /kiosk/tts 一次最多合成这么多字（提醒的内容，一两句话）
KIOSK_TTS_RATE = 24000     # /kiosk/tts 返回的采样率：Edge TTS 原本就是 24 kHz


def _wav(pcm: bytes, rate: int) -> bytes:
    """16 位单声道 PCM 加上 WAV 文件头。"""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()



def _lan_ip() -> str:
    """网关这台机器的局域网地址（设备直连智能中枢的节点端口用）：问一下去局域网网关的路由走哪个地址，不真发包。"""
    import socket

    for target in ("10.255.255.255", "192.168.255.255", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 9))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    return ip
        except OSError:
            continue
    return "127.0.0.1"

TODAY_STALE_MAX = 12 * 3600   # 天气服务连不上时，上一次的天气最多再用多久

class AdminHandler:
    def __init__(self, config: dict, ws_server=None, config_path: Path = None, grokbot_credentials: Path = None,
                 gateway_updater: "updater.Updater" = None):
        self.config = config
        self.ws_server = ws_server
        self.config_path = config_path
        billing.configure(config)   # [xiaozhi-hub] 费用统计读单价、额度用的配置
        # 后台点了更新网关、网关重启后，接着用重启前的登录（文件在 data/ 下，和配置放在一起）
        data_dir = Path(config_path).parent if config_path else updater.SERVER_DIR / "data"
        self.data_dir = data_dir
        self.started_at = time.time()
        self.sessions = auth.SessionStore(kept_path=data_dir / ".admin-sessions-kept.json")
        from core.agent.intercom import Intercom
        from core.agent.wake_arbiter import Arbiter
        self.intercom = Intercom()        # 视频对讲（设计画布第 51 块）
        self.wake_arbiter = Arbiter()
        self._greet_wavs = {}       # 认人打招呼：念的那句 → WAV（设计画布第 57 块）     # 就近唤醒（设计画布第 55 块）
        self.sessions_handover = data_dir / ".admin-sessions.json"
        if self.sessions.restore(self.sessions_handover):
            logger.bind(tag=TAG).info("更新网关后沿用了更新前的后台登录")
        self.updater = gateway_updater or updater.Updater()
        # 网关备份（设计画布第 87 块）：每天的那次在 register_admin_routes 里排上
        # 门口来人（设计画布第 86 块）：Home Assistant 的门铃、人体、门磁 → 设备弹出门口的画面
        from core.integrations import doorbell
        self.door = doorbell.DoorWatch(self._merged)
        doorbell.WATCH = self.door
        self.backups = backup.Backups(data_dir, version=self._backup_version,
                                      restart=lambda: getattr(self.updater, "restart_detached", lambda: False)())
        self._emotion_runs = {}  # session_id -> {"task", "index", "total", "emotion"}
        self._voice_samples = {}  # 音色 -> mp3 字节（试听缓存）
        self._today_cache = None  # 设备首页的天气（/kiosk/today）：地点 -> (时间, 数据)；存在 data/.today-weather.json，
        # 网关重启（部署）以后第一次碰上天气服务超时，也还有上一次的天气给设备
        self._today_lock = threading.Lock()   # 首页天气存盘：按先后写，旧的不盖新的
        self._today_seq = self._today_written = 0
        self._detail_cache = {}   # 设备天气详情页（/kiosk/weather）：只在内存里
        self.logger = logger
        self.grokbot = GrokBotAdmin(grokbot_credentials, logger=logger.bind(tag=TAG))
        self.device_actions = DeviceActions()
        self.device_live = DeviceLive()   # 后台直接拖设备的音量、亮度

    def register(self, app: web.Application) -> None:
        app.add_routes(
            [
                web.get("/admin", self.handle_index),
                web.get("/admin/", self.handle_index),
                web.get("/admin/api/state", self.handle_state),
                web.post("/admin/api/setup", self.handle_setup),
                web.post("/admin/api/login", self.handle_login),
                web.post("/admin/api/logout", self.handle_logout),
                web.post("/admin/api/password", self.handle_password),
                web.get("/admin/favicon", self.handle_favicon),
                web.get("/admin/ui/{name}", self.handle_ui_script),
                web.get("/admin/logos/{name}", self.handle_logo),
                web.get("/admin/api/brand", self.handle_brand),
                web.post("/admin/api/brand", self.handle_brand_save),
                web.get("/admin/api/status", self.handle_status),
                web.get("/admin/api/replay", self.handle_replay),
                web.get("/admin/api/update", self.handle_update),
                web.post("/admin/api/update/check", self.handle_update_check),
                web.post("/admin/api/update/start", self.handle_update_start),
                web.get("/admin/api/backup", self.handle_backup),
                web.post("/admin/api/backup/settings", self.handle_backup_settings),
                web.post("/admin/api/backup/test", self.handle_backup_test),
                web.post("/admin/api/backup/run", self.handle_backup_run),
                web.get("/admin/api/backup/download", self.handle_backup_download),
                web.post("/admin/api/backup/restore", self.handle_backup_restore),
                web.get("/admin/api/device-backups", self.handle_device_backups),
                web.get("/admin/api/device-backups/download", self.handle_device_backup_download),
                web.post("/admin/api/device-backups/restore", self.handle_device_backup_restore),
                web.post("/kiosk/device-backup", self.handle_kiosk_device_backup),
                web.get("/kiosk/device-backup/pending", self.handle_kiosk_device_backup_pending),
                web.get("/kiosk/device-backup/file", self.handle_kiosk_device_backup_file),
                web.post("/kiosk/device-backup/done", self.handle_kiosk_device_backup_done),
                web.get("/admin/api/devices", self.handle_devices),
                # 设备健康上报、后台看屏幕（设计画布第 83 块，core/agent/device_health.py）
                web.get("/admin/api/device-health", self.handle_device_health),
                web.get("/admin/api/device-actions", self.handle_device_actions),
                web.post("/admin/api/device-actions", self.handle_device_action),
                web.get("/admin/api/device-live", self.handle_device_live),
                web.post("/admin/api/device-live", self.handle_device_live_set),
                web.post("/kiosk/device-action", self.handle_device_ack),
                web.post("/admin/api/device-health/screenshot", self.handle_device_screenshot_request),
                web.get("/admin/api/device-health/screenshot/{device}", self.handle_device_screenshot),
                web.post("/kiosk/health", self.handle_kiosk_health),
                web.post("/kiosk/screenshot", self.handle_kiosk_screenshot),
                web.get("/admin/api/memory", self.handle_memory),
                web.get("/admin/api/billing", self.handle_billing),
                web.post("/admin/api/asr/provider", self.handle_asr_provider_save),
                web.post("/admin/api/asr/xasr", self.handle_asr_xasr),
                web.post("/admin/api/asr/download", self.handle_asr_download),
                web.post("/admin/api/billing", self.handle_billing_save),
                web.post("/admin/api/billing/clear", self.handle_billing_clear),
                web.get("/admin/api/billing/analytics", self.handle_billing_analytics),
                web.post("/admin/api/billing/prices/sync", self.handle_prices_sync),
                web.post("/admin/api/billing/prices/accept", self.handle_prices_accept),
                web.get("/kiosk/billing", self.handle_kiosk_billing),
                web.post("/admin/api/memory/save", self.handle_memory_save),
                web.post("/admin/api/devices/{session_id}/emotion", self.handle_emotion_one),
                web.post("/admin/api/devices/{session_id}/emotion-test", self.handle_emotion_test),
                web.post("/admin/api/devices/{session_id}/emotion-test/stop", self.handle_emotion_stop),
                web.get("/admin/api/llm", self.handle_llm),
                web.post("/admin/api/llm/claude", self.handle_llm_claude),
                web.post("/admin/api/llm/dsh", self.handle_llm_dsh),
                web.get("/admin/api/agents", self.handle_agents),
                web.get("/admin/api/device-settings", self.handle_device_settings),
                web.post("/admin/api/device-settings", self.handle_device_settings_save),
                web.post("/admin/api/device-settings/forget", self.handle_device_forget),
                web.post("/admin/api/agents", self.handle_agent_save),
                web.post("/admin/api/agents/delete", self.handle_agent_delete),
                web.post("/admin/api/agents/test", self.handle_agent_test),
                web.post("/admin/api/llm/vendors/{vendor}", self.handle_llm_vendor),
                web.post("/admin/api/llm/vendors/{vendor}/test", self.handle_llm_vendor_test),
                web.post("/admin/api/llm/use", self.handle_llm_use),
                web.get("/admin/api/pipeline", self.handle_pipeline),
                web.get("/admin/api/asr", self.handle_asr),
                web.post("/admin/api/vad", self.handle_vad_save),
                web.post("/admin/api/asr/use", self.handle_asr_use),
                web.post("/admin/api/asr/doubao", self.handle_doubao_save),
                web.post("/admin/api/asr/doubao/test", self.handle_doubao_test),
                web.post("/admin/api/asr/hotwords", self.handle_hotwords_save),
                web.post("/admin/api/asr/corrections", self.handle_corrections_save),
                web.get("/admin/api/tts", self.handle_tts),
                web.post("/admin/api/tts", self.handle_tts_save),
                web.get("/admin/api/tts/preview", self.handle_tts_preview),
                web.get("/admin/api/intent", self.handle_intent),
                web.post("/admin/api/intent", self.handle_intent_save),
                web.get("/admin/api/plugin-settings/{id}", self.handle_plugin_settings),
                web.post("/admin/api/plugin-settings/{id}", self.handle_plugin_settings_save),
                web.post("/admin/api/plugin-settings/{id}/test", self.handle_plugin_settings_test),
                web.get("/admin/api/call-names", self.handle_call_names),
                web.post("/admin/api/call-names", self.handle_call_names_save),
                web.post("/admin/api/call-names/learn", self.handle_call_names_learn),
                web.post("/admin/api/call-names/learn/stop", self.handle_call_names_learn_stop),
                web.get("/admin/api/grokbot", self.handle_grokbot),
                web.post("/admin/api/grokbot/login", self.handle_grokbot_login),
                web.post("/admin/api/grokbot/login/cancel", self.handle_grokbot_login_cancel),
                web.post("/admin/api/grokbot/logout", self.handle_grokbot_logout),
                web.post("/admin/api/grokbot/bots/refresh", self.handle_grokbot_refresh),
                web.post("/admin/api/grokbot/bots", self.handle_grokbot_bots),
                web.get("/kiosk/llm", self.handle_kiosk_llm),
                web.post("/kiosk/llm/use", self.handle_kiosk_llm_use),
                web.post("/kiosk/reports", self.handle_kiosk_reports),
                web.post("/kiosk/asr", self.handle_kiosk_asr),
                web.post("/kiosk/tts", self.handle_kiosk_tts),
                web.get("/kiosk/voice", self.handle_kiosk_voice),
                web.post("/kiosk/voice", self.handle_kiosk_voice_set),
                web.get("/kiosk/chat/history", self.handle_kiosk_chat_history),
                web.post("/kiosk/chat/clear", self.handle_kiosk_chat_clear),
                web.get("/kiosk/geocode", self.handle_kiosk_geocode),
                web.post("/kiosk/home", self.handle_kiosk_home),
                web.get("/kiosk/today", self.handle_kiosk_today),
                web.get("/kiosk/weather", self.handle_kiosk_weather),
                web.post("/kiosk/study/check", self.handle_kiosk_study),
                web.get("/kiosk/integrations", self.handle_kiosk_integrations),
                web.get("/kiosk/hubnode", self.handle_kiosk_hubnode),
                web.post("/kiosk/smarthub", self.handle_kiosk_smarthub),
                web.get("/kiosk/hass", self.handle_kiosk_hass),             # 家居里的 Home Assistant（设计画布第 84 块）
                web.post("/kiosk/hass/control", self.handle_kiosk_hass_control),
                web.get("/kiosk/door/wait", self.handle_kiosk_door_wait),     # 门口来人（设计画布第 86 块）
                web.get("/kiosk/door", self.handle_kiosk_door),
                web.get("/kiosk/hass/camera", self.handle_kiosk_hass_camera),
                web.post("/kiosk/deskhub", self.handle_kiosk_deskhub),
                web.post("/kiosk/repo", self.handle_kiosk_repo),
                web.post("/kiosk/plugin", self.handle_kiosk_plugin),
                # Mac 上的 DeskHub App 连进来：局域网能到，连接口令就是凭证（core/integrations/deskhub.py）
                web.post("/deskhub/push", self.handle_deskhub_push),
                web.get("/deskhub/wait", self.handle_deskhub_wait),
                web.post("/deskhub/result", self.handle_deskhub_result),
                web.post("/kiosk/prefs", self.handle_kiosk_prefs),
                web.get("/kiosk/voiceprint", self.handle_kiosk_voiceprint),
                web.post("/kiosk/voiceprint/enroll", self.handle_kiosk_voiceprint_enroll),
                web.post("/kiosk/voiceprint/remove", self.handle_kiosk_voiceprint_remove),
                web.get("/kiosk/lists", self.handle_kiosk_lists),
                web.post("/kiosk/lists", self.handle_kiosk_lists_change),
                web.get("/lists/{secret}", self.handle_lists_page),
                # 手机给屏幕留言（core/agent/msg_board.py，想法来自 fubin0478/thinksmart-view）
                web.get("/msg/{secret}", self.handle_msg_page),
                web.get("/msg/{secret}/data", self.handle_msg_data),
                web.post("/msg/{secret}/send", self.handle_msg_send),
                web.get("/kiosk/msgboard", self.handle_kiosk_msgboard),
                web.get("/kiosk/msgboard/audio/{id}", self.handle_kiosk_msgboard_audio),
                web.post("/kiosk/msgboard/seen", self.handle_kiosk_msgboard_seen),
                web.get("/lists/{secret}/data", self.handle_lists_data),
                web.post("/lists/{secret}/data", self.handle_lists_data_change),
                web.get("/admin/api/memory/history", self.handle_memory_history),
                web.post("/kiosk/photo/start", self.handle_kiosk_photo_start),
                web.get("/kiosk/photo/{token}", self.handle_kiosk_photo),
                web.get("/kiosk/photo/{token}/image", self.handle_kiosk_photo_image),
                web.post("/kiosk/photo/{token}/cancel", self.handle_kiosk_photo_cancel),
                web.post("/kiosk/photo/{token}/avatar", self.handle_kiosk_avatar_generate),
                web.get("/kiosk/photo/{token}/avatar", self.handle_kiosk_avatar_image),
                web.get("/kiosk/photo/{token}/album/{index}", self.handle_kiosk_album_image),
                # 手机上的拍照页：局域网里谁都能打开，令牌（一次性、5 分钟）就是凭证
                web.get("/photo/{token}", self.handle_photo_page),
                web.get("/photo/{token}/status", self.handle_photo_status),
                web.post("/photo/{token}", self.handle_photo_upload),
                web.get("/admin/api/vision", self.handle_vision),
                # 常用口令不走大模型（core/agent/commands.py，设计画布第 53 块）
                web.get("/admin/api/commands", self.handle_commands),
                # 就近唤醒（core/agent/wake_arbiter.py，设计画布第 55 块）
                web.post("/kiosk/wake/claim", self.handle_kiosk_wake_claim),
                web.get("/admin/api/wake-arbiter", self.handle_wake_arbiter),
                web.post("/admin/api/wake-arbiter", self.handle_wake_arbiter_save),
                web.get("/admin/api/services", self.handle_services),
                web.post("/admin/api/services", self.handle_services_save),
                web.post("/admin/api/services/test", self.handle_services_test),
                web.get("/kiosk/radio", self.handle_kiosk_radio),
                # 媒体（core/agent/media.py，设计画布第 58、60 块）
                web.get("/admin/api/media", self.handle_media),
                web.post("/admin/api/media", self.handle_media_save),
                web.post("/admin/api/media/test", self.handle_media_test),
                web.get("/admin/api/media/browse", self.handle_media_browse),
                web.get("/admin/api/media/stream/{id}", self.handle_media_stream),
                web.get("/admin/api/media/cover/{id}", self.handle_media_cover),
                web.post("/admin/api/media/upload", self.handle_media_upload),
                web.post("/admin/api/media/local", self.handle_media_local),
                web.get("/kiosk/media", self.handle_kiosk_media),
                web.get("/kiosk/media/find", self.handle_kiosk_media_find),
                web.get("/kiosk/media/section/{section}", self.handle_kiosk_media_section),
                web.get("/kiosk/media/info/{id}", self.handle_kiosk_media_info),
                web.post("/kiosk/media/progress", self.handle_kiosk_media_progress),
                web.get("/kiosk/media/stream/{id}", self.handle_media_stream),
                web.get("/kiosk/media/cover/{id}", self.handle_media_cover),
                web.get("/kiosk/media/lyrics/{id}", self.handle_media_lyrics),
                web.post("/admin/api/media/qq", self.handle_media_qq),
                # AI 讲题（tutor/，来自 fubin0478/thinksmart-view）：设备经隧道打开；手机经局域网 /tutor/ 传作业
                web.post("/kiosk/vision", self.handle_kiosk_vision),
                web.route("*", r"/kiosk/proxy/tutor/{tail:.*}", self.handle_kiosk_tutor),
                web.get("/tutor", self.handle_tutor_phone_redirect),
                web.route("*", r"/tutor/{tail:.*}", self.handle_tutor_phone),
                # 孩子和学习（core/agent/family.py，设计画布第 61 块）
                web.get("/admin/api/kids", self.handle_kids),
                web.post("/admin/api/kids", self.handle_kids_save),
                # 家庭相册（core/agent/album.py，设计画布第 66 块）
                web.get("/admin/api/album", self.handle_album),
                web.post("/admin/api/album", self.handle_album_save),
                web.post("/admin/api/album/upload", self.handle_album_upload),
                web.post("/admin/api/album/immich-albums", self.handle_album_immich),
                web.get("/admin/api/album/photo/{id}", self.handle_album_photo),
                web.get("/kiosk/album", self.handle_kiosk_album),
                web.post("/kiosk/album/settings", self.handle_kiosk_album_settings),
                web.post("/kiosk/album/upload", self.handle_kiosk_album_upload),
                web.post("/kiosk/album/hide", self.handle_kiosk_album_hide),
                web.post("/kiosk/album/collected", self.handle_kiosk_album_collected),
                web.get("/kiosk/album/photo/{id}", self.handle_kiosk_album_photo),
                web.get("/kiosk/kids", self.handle_kiosk_kids),
                web.get("/kiosk/kids/learn", self.handle_kiosk_kids_learn),
                web.post("/kiosk/kids/report", self.handle_kiosk_kids_report),
                # 设备说「放点歌」「放儿歌」「放睡前故事」时还走这条（kids|bedtime|any）
                web.get("/kiosk/music/tag/{tag}", self.handle_kiosk_music_tag),
                web.post("/kiosk/wake/greet", self.handle_kiosk_wake_greet),
                web.get("/admin/api/greetings", self.handle_greetings),
                web.post("/admin/api/greetings", self.handle_greetings_save),
                web.post("/admin/api/greetings/preview", self.handle_greetings_preview),
                web.post("/admin/api/greetings/forget-voice", self.handle_greetings_forget_voice),
                web.post("/admin/api/commands", self.handle_commands_save),
                web.post("/admin/api/commands/test", self.handle_commands_test),
                # 声音复刻（core/agent/voice_clone.py，设计画布第 50 块）
                web.get("/admin/api/voice-clones", self.handle_clones),
                web.post("/admin/api/voice-clones", self.handle_clone_create),
                web.post("/admin/api/voice-clones/delete", self.handle_clone_delete),
                web.post("/admin/api/voice-clones/test", self.handle_clone_test),
                web.post("/admin/api/voice-clones/apply", self.handle_clone_apply),
                web.post("/kiosk/voice/clone", self.handle_kiosk_voice_clone),
                # 视频对讲（core/agent/intercom.py，设计画布第 51 块）：手机页只认 Tailscale 转来、带登录身份的请求
                web.get("/call", self.handle_call_page),
                web.get("/call/devices", self.handle_call_devices),
                web.get("/call/ws", self.handle_call_ws),
                web.get("/kiosk/call/wait", self.handle_kiosk_call_wait),
                web.post("/kiosk/call/event", self.handle_kiosk_call_event),
                web.get("/kiosk/call/info", self.handle_kiosk_call_info),
                web.post("/admin/api/vision", self.handle_vision_save),
                web.post("/admin/api/vision/test", self.handle_vision_test),
                web.post("/admin/api/models/list", self.handle_models_list),
            ]
        )

    # ---------- 工具方法 ----------

    @staticmethod
    def _json(data, status=200):
        return web.json_response(data, status=status, headers=SECURITY_HEADERS)

    def _error(self, message, status):
        return self._json({"ok": False, "error": message}, status)

    @staticmethod
    async def _blocking(func, *args, **kwargs):
        """在后台自己的线程里执行同步操作（配置文件读写、密码哈希），不阻塞负责音频下发的主事件循环。"""
        return await asyncio.get_running_loop().run_in_executor(_POOL, functools.partial(func, *args, **kwargs))

    def _logged_in(self, request: web.Request) -> bool:
        return self.sessions.valid(request.cookies.get(COOKIE_NAME))

    @staticmethod
    async def _read_json(request: web.Request):
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType(text="需要 application/json")
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="JSON 格式错误")
        if not isinstance(body, dict):
            raise web.HTTPBadRequest(text="JSON 格式错误")
        return body

    def _login_response(self, request: web.Request, data: dict, remember: bool = False):
        """remember（勾了「保持登录」）：30 天，网关重启后也有效；不勾：关掉浏览器就失效（服务端最多 12 小时）。"""
        response = self._json(data)
        response.set_cookie(
            COOKIE_NAME,
            self.sessions.create(remember),
            httponly=True,
            samesite="Strict",
            path="/admin",
            max_age=auth.REMEMBER_SECONDS if remember else None,
        )
        return response

    def _require_login(self, request: web.Request):
        if not self._logged_in(request):
            raise web.HTTPUnauthorized(
                text='{"ok": false, "error": "未登录"}', content_type="application/json"
            )

    # ---------- 页面与登录 ----------

    async def handle_index(self, request: web.Request):
        a = await self._blocking(assets.page, STATIC_DIR / "index.html")
        return self._static(request, a, "text/html", "no-cache")

    @staticmethod
    def _static(request: web.Request, a: assets.Asset, kind: str, cache: str):
        """后台页面、脚本、样式：能压缩就给压缩好的；浏览器手里的还是这一版就只回 304。"""
        headers = {**SECURITY_HEADERS, "Cache-Control": cache, "ETag": f'W/"{a.tag}"', "Vary": "Accept-Encoding"}
        if any(t.value == a.tag for t in request.if_none_match or ()):
            return web.Response(status=304, headers=headers)
        body = a.body
        if assets.takes_gzip(request.headers.get("Accept-Encoding", "")):
            body, headers["Content-Encoding"] = a.packed, "gzip"
        return web.Response(body=body, content_type=kind, charset="utf-8", headers=headers)

    def _connected_ids(self):
        return [d["device_id"] for d in connections.snapshot() if d.get("device_id")]

    async def handle_state(self, request: web.Request):
        """登录前也能看的：要不要先设密码、名称图标、几台设备在线（登录页底部那行）、地址。"""
        token = request.cookies.get(COOKIE_NAME)
        expiry = self.sessions.expiry(token)
        return self._json(
            {
                "needs_setup": not config_store.get_password_hash(self.config_path),
                "logged_in": expiry is not None,
                "session_expires": int(expiry) if expiry else None,
                "brand": await self._blocking(brand.load, self.data_dir),
                "online": presence.online_count(self._connected_ids()),
                "host": request.host,
            }
        )

    async def handle_ui_script(self, request: web.Request):
        """与登录页一起加载。版本更新后使用与页面匹配的脚本。"""
        name = request.match_info["name"]
        path = STATIC_DIR / "ui" / name
        if not re.fullmatch(r"[a-z-]+\.(js|css)", name) or not path.is_file():
            raise web.HTTPNotFound()
        a = await self._blocking(assets.load, path)
        kind = "text/css" if name.endswith(".css") else "application/javascript"
        return self._static(request, a, kind, assets.FOREVER if request.query.get("v") == a.tag else "no-store")

    async def handle_favicon(self, request: web.Request):
        body, ctype = await self._blocking(brand.favicon, self.data_dir)
        return web.Response(body=body, content_type=ctype, headers={"Cache-Control": "no-cache"})

    async def handle_logo(self, request: web.Request):
        """[xiaozhi-hub] 模型厂商图标（LobeHub icons，MIT；设计画布第 42 块）。公开的静态图，不用登录。"""
        name = request.match_info["name"]
        path = STATIC_DIR / "logos" / name
        if not LOGO_NAME.fullmatch(name) or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Content-Type": "image/svg+xml", "Cache-Control": "max-age=86400"})

    async def handle_brand(self, request: web.Request):
        return self._json({"ok": True, **await self._blocking(brand.load, self.data_dir)})

    async def handle_brand_save(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            saved = await self._blocking(brand.save, self.data_dir, body)
        except ValueError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True, **saved})

    async def handle_password(self, request: web.Request):
        """{"old", "new"}：改密码。其他浏览器的登录全部失效，改密码的这个留着。"""
        self._require_login(request)
        body = await self._read_json(request)
        stored = await self._blocking(config_store.get_password_hash, self.config_path)
        if not await self._blocking(auth.verify_password, str(body.get("old") or ""), stored or ""):
            await asyncio.sleep(1)
            return self._error("原密码不对", 400)
        new = str(body.get("new") or "")
        if len(new) < auth.MIN_PASSWORD_LENGTH:
            return self._error(f"新密码至少 {auth.MIN_PASSWORD_LENGTH} 位", 400)
        password_hash = await self._blocking(auth.hash_password, new)
        await self._blocking(config_store.set_password_hash, password_hash, self.config_path)
        self.sessions.revoke_all(keep=request.cookies.get(COOKIE_NAME))
        self.logger.bind(tag=TAG).info("管理后台密码已修改，其他登录已失效")
        return self._json({"ok": True})

    async def handle_setup(self, request: web.Request):
        if config_store.get_password_hash(self.config_path):
            return self._error("密码已设置，请直接登录", 409)
        body = await self._read_json(request)
        password = str(body.get("password") or "")
        if len(password) < auth.MIN_PASSWORD_LENGTH:
            return self._error(f"密码至少 {auth.MIN_PASSWORD_LENGTH} 位", 400)
        password_hash = await self._blocking(auth.hash_password, password)
        await self._blocking(config_store.set_password_hash, password_hash, self.config_path)
        self.logger.bind(tag=TAG).info("管理后台密码已设置")
        return self._login_response(request, {"ok": True}, remember=bool(body.get("remember")))

    async def handle_login(self, request: web.Request):
        body = await self._read_json(request)
        stored = await self._blocking(config_store.get_password_hash, self.config_path)
        if not stored:
            return self._error("尚未设置密码", 409)
        if not await self._blocking(auth.verify_password, str(body.get("password") or ""), stored):
            await asyncio.sleep(1)  # 减缓暴力尝试
            self.logger.bind(tag=TAG).warning(f"管理后台登录失败，来源 {request.remote}")
            return self._error("密码错误", 401)
        return self._login_response(request, {"ok": True}, remember=bool(body.get("remember")))

    async def handle_logout(self, request: web.Request):
        self.sessions.revoke(request.cookies.get(COOKIE_NAME))
        response = self._json({"ok": True})
        response.del_cookie(COOKIE_NAME, path="/admin")
        return response

    # ---------- 配置读取、切换与热加载 ----------

    def _merged(self) -> dict:
        if self.config_path:
            return config_store.load_merged(custom_path=self.config_path)
        return config_store.load_merged()

    def _running(self, section: str):
        return (self.config.get("selected_module") or {}).get(section)

    async def _apply_if_selected(self, section: str, name: str, changed: list) -> dict:
        """保存条目后：改的是正在使用的条目才热加载，否则只保存。

        不是默认的条目也要同步进运行中的配置（同 /kiosk/llm/use）：呼名切模型照运行中的配置判断是否配好、
        创建实例，不同步的话新填好 Key 的厂商叫不动，改过的设置要重启才生效。"""
        if not changed:
            return {"applied": True, "note": "没有修改"}
        merged = await self._blocking(self._merged)
        if (merged.get("selected_module") or {}).get(section) != name:
            if name in (merged.get(section) or {}):
                self.config.setdefault(section, {})[name] = copy.deepcopy(merged[section][name])
            return {"applied": True, "note": "已保存"}
        return await self._apply(section)

    async def _switch(self, section: str, name: str) -> dict:
        """切换模块：先写配置再热加载；加载失败时把配置恢复成原来的选择，避免下次启动出问题。

        返回 {"ok": bool, "applied": bool, "note": str}。
        """
        merged = await self._blocking(self._merged)
        if name not in (merged.get(section) or {}):
            raise KeyError(name)
        old = (merged.get("selected_module") or {}).get(section)
        if old == name and self._running(section) == name and \
                (self.config.get(section) or {}).get(name) == merged[section][name]:
            return {"ok": True, "applied": True, "note": "已经在使用"}
        await self._blocking(config_store.select_entry, section, name, merged, self.config_path)
        result = await self._apply(section)
        if result.get("failed"):
            if old and old != name:
                await self._blocking(config_store.select_entry, section, old, merged, self.config_path)
            result["note"] = f"切换失败：{result['error']}。已恢复为原来的 {old or '配置'}"
            self.logger.bind(tag=TAG).warning(f"管理后台切换 {section} 为 {name} 失败，已恢复为 {old}")
            return {"ok": False, **result}
        self.logger.bind(tag=TAG).info(f"管理后台切换 {section} 为: {name}")
        return {"ok": True, **result}

    async def _apply(self, section: str) -> dict:
        """把磁盘上的配置热加载到运行中的服务。

        直接修改共享的 config 字典，再按模块重建实例：
        - LLM、Intent：立即重建；
        - ASR：后台重新加载（本地模型需要几秒）；
        - TTS：每个连接各自创建，不用重建。
        已建立的设备连接继续使用旧实例，设备重新连接后才会用上新配置。
        """
        merged = await self._blocking(self._merged)
        new_section = merged.get(section, {})
        new_selected = merged["selected_module"][section]

        def commit():
            self.config[section] = new_section
            self.config.setdefault("selected_module", {})[section] = new_selected

        if section == "TTS" or self.ws_server is None:
            commit()
            if section == "TTS":
                return {"applied": True, "note": "已保存，设备重新连接后生效"}
            return {"applied": False, "note": "已保存，重启服务后生效"}
        flags = {"LLM": "init_llm", "Intent": "init_intent", "ASR": "init_asr"}
        attr = {"LLM": "_llm", "Intent": "_intent", "ASR": "_asr"}[section]
        key = {"LLM": "llm", "Intent": "intent", "ASR": "asr"}[section]
        # 先用"新配置"创建实例；成功后才写入运行中的配置并替换实例，失败时服务保持原来的状态
        candidate = {**self.config, section: new_section,
                     "selected_module": {**self.config.get("selected_module", {}), section: new_selected}}
        try:
            async with self.ws_server.config_lock:
                modules = await self._blocking(initialize_modules, self.logger, candidate, **{flags[section]: True})
                commit()
                old = getattr(self.ws_server, attr, None)
                setattr(self.ws_server, attr, modules[key])
            self._retire(old, modules[key])
            return {"applied": True, "note": "已生效，设备重新连接后使用新配置"}
        except Exception as e:
            self.logger.bind(tag=TAG).error(f"热加载 {section} 失败: {e}")
            error = str(e).strip().rstrip("。.") or type(e).__name__
            return {"applied": False, "failed": True, "error": error,
                    "note": f"已保存，但加载失败：{error}。服务仍在使用原来的配置，请检查后重试"}

    def _retire(self, old, new) -> None:
        """通知被替换的旧实例退役（如 claude_cli 在连接都关闭后结束后台线程）。
        已连接的设备仍在用旧实例，所以不能直接关掉；出错也不影响这次切换。"""
        if old is None or old is new or not callable(getattr(old, "shutdown", None)):
            return
        try:
            old.shutdown()
        except Exception as e:
            self.logger.bind(tag=TAG).warning(f"旧实例退役出错: {e}")

    # ---------- 呼名 ----------

    async def handle_call_names(self, request: web.Request):
        self._require_login(request)
        from core.agent.call_names import learner

        merged = await self._blocking(self._merged)
        return self._json({"ok": True, **pages.describe_call_names(merged), "learning": learner.status(),
                           "devices": connections.snapshot()})

    async def handle_call_names_save(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_call_names, body, merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        note = "已保存，马上生效" if changed else "没有修改"
        if changed:
            new_merged = await self._blocking(self._merged)
            self._push_config("call_names", new_merged.get("call_names") or {})
            self.logger.bind(tag=TAG).info(f"管理后台更新了呼名设置: {', '.join(changed)}")
            # 呼名里模型的名字会自动并入热词，模型或开关变了要重新加载语音识别（只改回复语不用）
            if {"models", "enabled"} & set(changed) and pages.describe_hotwords(new_merged)["supported"] \
                    and self._running("ASR") == \
                    (new_merged.get("selected_module") or {}).get("ASR"):
                result = await self._apply("ASR")
                if result.get("failed"):
                    note += f"；热词重新加载失败：{result['error']}"
        return self._json({"ok": True, "changed": changed, "note": note})

    def _push_config(self, key: str, value) -> None:
        """设置马上生效：服务的配置和每个在线连接各自的配置副本都要更新。"""
        self.config[key] = copy.deepcopy(value)
        for item in connections.snapshot():
            conn = connections.get(item["session_id"])
            if conn is not None:
                conn.config[key] = copy.deepcopy(value)

    # ---------- Grok Bot ----------

    async def handle_grokbot(self, request: web.Request):
        self._require_login(request)
        merged = await self._blocking(self._merged)
        return self._json({"ok": True, **pages.describe_grok_bot(merged), **self.grokbot.status()})

    async def handle_grokbot_login(self, request: web.Request):
        self._require_login(request)
        url = await self.grokbot.start_login()
        return self._json({"ok": True, "url": url, **self.grokbot.status()})

    async def handle_grokbot_login_cancel(self, request: web.Request):
        self._require_login(request)
        await self.grokbot.cancel_login()
        return self._json({"ok": True, **self.grokbot.status()})

    async def handle_grokbot_logout(self, request: web.Request):
        self._require_login(request)
        await self.grokbot.logout()
        return self._json({"ok": True, **self.grokbot.status()})

    async def handle_grokbot_refresh(self, request: web.Request):
        self._require_login(request)
        try:
            bots = await self.grokbot.fetch_bots()
        except GrokBotError as e:
            return self._error(f"读取 Bot 列表失败：{e.detail}", 400 if e.kind == ErrorKind.AUTH else 502)
        return self._json({"ok": True, "bots": bots, **self.grokbot.status()})

    async def handle_grokbot_bots(self, request: web.Request):
        """同步勾选的 Bot：每个 Bot 一个 LLM 条目，呼名页据此列出可配称呼的模型。"""
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_grok_bots, body, merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        note = "已保存，马上生效" if changed else "没有修改"
        if changed:
            new_merged = await self._blocking(self._merged)
            # 新条目马上可用（呼名时按条目名创建实例），不用重启；被取消的 Bot 的称呼也一并去掉
            self._push_config("LLM", new_merged.get("LLM") or {})
            self._push_config("call_names", new_merged.get("call_names") or {})
            self.logger.bind(tag=TAG).info(f"管理后台更新了 Grok Bot 条目: {', '.join(changed)}")
            # Bot 的名字会自动并入热词（和呼名页保存时一样），要重新加载语音识别才生效
            if pages.describe_hotwords(new_merged)["supported"] and self._running("ASR") == \
                    (new_merged.get("selected_module") or {}).get("ASR"):
                result = await self._apply("ASR")
                if result.get("failed"):
                    note += f"；热词重新加载失败：{result['error']}"
        if changed and any(c not in (new_merged.get("LLM") or {}) for c in changed):
            note += "；取消的 Bot 对正连着的设备要等它重新连接才生效"
        return self._json({"ok": True, "changed": changed, "note": note})

    async def handle_call_names_learn(self, request: web.Request):
        self._require_login(request)
        from core.agent.call_names import learner

        body = await self._read_json(request)
        session_id = str(body.get("session_id") or "") or None
        online = [d["session_id"] for d in connections.snapshot()]
        if not online:
            return self._error("没有设备在线，请先唤醒设备", 400)
        if session_id and session_id not in online:
            return self._error("这台设备已经离线", 400)
        target = str(body.get("target") or "") or None
        learner.start(session_id or (online[0] if len(online) == 1 else None), target=target)
        self.logger.bind(tag=TAG).info("管理后台开始录入呼名")
        return self._json({"ok": True, "learning": learner.status()})

    async def handle_call_names_learn_stop(self, request: web.Request):
        self._require_login(request)
        from core.agent.call_names import learner

        learner.stop()
        return self._json({"ok": True, "learning": learner.status()})

    # ---------- 状态 ----------

    async def handle_replay(self, request: web.Request):
        self._require_login(request)
        from core.admin import replay

        return self._json(await self._blocking(replay.collect, self._connected_ids()))

    async def handle_status(self, request: web.Request):
        self._require_login(request)
        merged = await self._blocking(self._merged)
        status = await self._blocking(collect_status, self.config, merged)
        return self._json({"ok": True, **status, **await self._blocking(self._activity, merged)})

    def _activity(self, merged: dict) -> dict:
        """状态页顶部：运行时长、最近 24 小时每小时说了几句、今天几句、今天和本月的费用。"""
        now = time.time()
        since = (int(now // 3600) - 23) * 3600
        try:
            hours = chat_history.db().hourly_turns(since)
        except Exception:  # noqa: BLE001 —— 聊天记录关着或库坏了，不影响状态页
            hours = []
        midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        try:
            today = chat_history.db().hourly_turns(midnight, 24)
        except Exception:  # noqa: BLE001
            today = []
        try:
            cost = billing.brief(merged)
        except Exception:  # noqa: BLE001
            cost = {}
        try:
            stages = pipeline.describe_stages(merged)
        except Exception:  # noqa: BLE001
            stages = []
        try:
            intent = pages.describe_intent(merged)
            on = [p["label"] for p in intent["plugins"] if p["enabled"]]
            plugins = {"mode": intent["mode"], "count": len(on), "names": on[:4]}
        except Exception:  # noqa: BLE001
            plugins = None
        # [xiaozhi-hub] 设计画布第 68 块：最近 24 小时各服务成败、回话耗时、在线台数、最近发生的、每台今天几句、每小时花的钱
        try:
            llm_rows = billing.db().rows(since, now + 1)
        except Exception:  # noqa: BLE001
            llm_rows = []
        seen = presence.snapshot(self._connected_ids())
        presence.note_offline(seen)
        h = health.view(since, 24, llm_rows)
        spend = [0.0] * 24
        for r in llm_rows:
            i = int((r["ts"] - since) // 3600)
            if 0 <= i < 24 and r.get("cost"):
                spend[i] += float(r["cost"])
        try:
            per_device = chat_history.db().device_turns(midnight)
        except Exception:  # noqa: BLE001
            per_device = {}
        return {"stages": stages, "plugins": plugins, "uptime": int(now - self.started_at), "hours": hours, "hours_since": since,
                "turns_today": sum(today), "cost": {k: cost.get(k) for k in ("today", "month", "currencies")},
                "health": h, "spend_hours": [round(x, 4) for x in spend], "device_turns": per_device,
                "latest_client": self._latest_client(), "attention": self._attention(merged, seen)}

    @staticmethod
    def _latest_client() -> str:
        """网关这台上发布过的最新客户端版本（scripts/publish-release.sh 放的），没有就空。"""
        try:
            with open(os.path.expanduser("~/thinksmart-releases/latest/download/latest.json"), encoding="utf-8") as f:
                return str(json.load(f).get("version") or "")
        except (OSError, ValueError, AttributeError):
            return ""

    def _attention(self, merged: dict, seen: list) -> list:
        """「要处理」（设计画布第 68 块）：离线的设备、连不上的外部服务、开了没填的家里的系统、没过的环境自检。
        每条 {level: bad|warn, text, sub, page, action}。"""
        out = []
        try:
            from core.utils import device_settings

            names = {k: v.get("name", "") for k, v in device_settings.all_devices().items()}
        except Exception:  # noqa: BLE001
            names = {}
        now = time.time()
        for d in seen:
            if d["state"] == "offline" and 600 < now - d["last_seen"] < 3 * 86400:   # 断了 10 分钟以上、3 天以内
                gone = now - d["last_seen"]
                ago = f"{int(gone // 3600)} 小时" if gone >= 3600 else f"{max(1, int(gone // 60))} 分钟"
                out.append({"level": "warn", "text": f"{names.get(d['device_id']) or d['device_id']}离线 {ago}",
                            "sub": "可能断电、网络断了，或者客户端没在跑", "page": "devices", "action": "看设备"})
            target = self.device_actions.view(d["device_id"])["update"] or {}
            if d["state"] != "offline" and any(target.values()):
                out.append({"level": "warn", "text": f"{names.get(d['device_id']) or d['device_id']}可以更新",
                            "sub": "、".join(f"{label} {target[k]}" for k, label in (("client", "客户端"), ("system", "系统层")) if target[k]),
                            "page": "devices", "action": "去更新"})
        try:
            from core.agent import services

            for sid, st in list(services.STATUS.items()):
                if st.get("at") and not st.get("ok") and now - st["at"] < 86400:
                    out.append({"level": "bad", "text": f"{services._name(sid)}连不上", "sub": str(st.get("err") or "")[:80],
                                "page": "services", "action": "去看看"})
        except Exception:  # noqa: BLE001
            pass
        try:
            out.extend(self.backups.attention(now))
        except Exception:  # noqa: BLE001
            pass
        try:
            for p in pages.home_plugins(merged):
                if p["enabled"] and p["needs_config"]:
                    out.append({"level": "warn", "text": f"{p['label']}开着但还没填", "sub": "外部服务 › 家里的系统",
                                "page": "services/home", "action": "去填"})
        except Exception:  # noqa: BLE001
            pass
        return out

    # ---------- 备份（core/admin/backup.py，设计画布第 87 块） ----------

    def _backup_version(self) -> str:
        head = getattr(self.updater, "_head", None)
        try:
            return (head() or "")[:12] if head else ""
        except Exception:  # noqa: BLE001
            return ""

    async def handle_backup(self, request: web.Request):
        self._require_login(request)
        return self._json({"ok": True, **await self.backups.view()})

    async def handle_backup_settings(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            return self._json({"ok": True, "settings": await self._blocking(self.backups.save_settings, body)})
        except backup.BackupError as e:
            return self._error(str(e), 400)

    async def handle_backup_test(self, request: web.Request):
        """拿表单上的（还没保存的）试一下：密码留空用存着的。"""
        self._require_login(request)
        body = await self._read_json(request)
        saved = await self._blocking(self.backups.settings)
        s = {**saved, **{k: body[k] for k in ("target", "local_dir", "webdav_url", "webdav_user") if k in body}}
        if str(body.get("webdav_password") or ""):
            s["webdav_password"] = str(body["webdav_password"])
        try:
            return self._json({"ok": True, "message": await self.backups.target(s).test()})
        except backup.BackupError as e:
            return self._error(str(e), 400)

    async def handle_backup_run(self, request: web.Request):
        self._require_login(request)
        entry = await self.backups.run("手动")
        if not entry.get("ok"):
            return self._json({"ok": False, "error": entry.get("error") or "备份没成功", "entry": entry}, 400)
        return self._json({"ok": True, "entry": entry})

    # ---- 设备自己的设置备份和换机（core/agent/device_backup.py；想法来自 fubin0478/thinksmart-view） ----

    async def handle_device_backups(self, request: web.Request):
        self._require_login(request)
        from core.agent import device_backup
        names = await self._blocking(self._device_names)
        return self._json({"ok": True, "devices": await self._blocking(device_backup.listing, names),
                           "names": names})

    async def handle_device_backup_download(self, request: web.Request):
        self._require_login(request)
        from core.agent import device_backup
        try:
            p = device_backup.path(request.query.get("device") or "", request.query.get("name") or "")
        except device_backup.BackupError as e:
            return self._error(str(e), 404)
        dev = re.sub(r"[^0-9A-Za-z]", "", request.query.get("device") or "")[-6:]
        return web.FileResponse(p, headers={**SECURITY_HEADERS, "Content-Type": "application/gzip",
                                            "Content-Disposition": f'attachment; filename="xiaomai-device-{dev}-{os.path.basename(p)}"'})

    async def handle_device_backup_restore(self, request: web.Request):
        """{target, source, name}：把 source 设备的那份记成 target 待恢复；cancel: true 取消 target 待恢复的。"""
        self._require_login(request)
        from core.agent import device_backup
        body = await self._read_json(request)
        try:
            if body.get("cancel"):
                await self._blocking(device_backup.cancel, str(body.get("target") or ""))
                return self._json({"ok": True})
            item = await self._blocking(device_backup.restore_to, str(body.get("target") or ""),
                                        str(body.get("source") or ""), str(body.get("name") or ""))
        except device_backup.BackupError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True, "pending": item})

    async def handle_kiosk_device_backup(self, request: web.Request):
        """?device=，正文是设备交上来的 .tar.gz。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import device_backup
        buf = bytearray()           # 不用 request.read()：它有 1 MB 的上限
        async for chunk in request.content.iter_chunked(65536):
            buf.extend(chunk)
            if len(buf) > device_backup.MAX_BYTES:
                return self._error("备份太大了", 413)
        blob = bytes(buf)
        try:
            return self._json({"ok": True, **await self._blocking(device_backup.save, request.query.get("device") or "", blob)})
        except device_backup.BackupError as e:
            return self._error(str(e), 400)

    async def handle_kiosk_device_backup_pending(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import device_backup
        return self._json({"ok": True, "pending": await self._blocking(device_backup.pending, request.query.get("device") or "")})

    async def handle_kiosk_device_backup_file(self, request: web.Request):
        """?device=：取走记给这台设备的那份（可能是另一台设备的备份）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import device_backup
        p = await self._blocking(device_backup.pending, request.query.get("device") or "")
        if not p:
            return self._error("没有待恢复的", 404)
        try:
            return web.FileResponse(device_backup.path(p["source"], p["name"]), headers={"Content-Type": "application/gzip"})
        except device_backup.BackupError as e:
            return self._error(str(e), 404)

    async def handle_kiosk_device_backup_done(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import device_backup
        await self._blocking(device_backup.done, request.query.get("device") or "")
        return self._json({"ok": True})

    async def handle_backup_download(self, request: web.Request):
        """?name=：下载已有的一份；不带 name：现在打一份直接下载（不放到定期备份的地方）。"""
        self._require_login(request)
        name = str(request.query.get("name") or "")
        tmp_dir = Path(tempfile.mkdtemp(prefix="hub-backup-dl-", dir=str(self.data_dir.parent)))
        try:
            if name:
                if not backup.NAME_RE.fullmatch(name):
                    return self._error("没有这份备份", 404)
                path = tmp_dir / name
                await self.backups.fetch(name, path)
            else:
                name = backup._now_name()
                path = tmp_dir / name
                await self._blocking(backup.build, self.data_dir, path, await self._blocking(self._backup_version))
            resp = web.StreamResponse(headers={**SECURITY_HEADERS, "Content-Type": "application/gzip",
                                               "Content-Disposition": f'attachment; filename="{name}"',
                                               "Content-Length": str(path.stat().st_size), "Cache-Control": "no-store"})
            await resp.prepare(request)
            with open(path, "rb") as f:
                while True:
                    chunk = await self._blocking(f.read, 1024 * 1024)
                    if not chunk:
                        break
                    await resp.write(chunk)
            await resp.write_eof()
            return resp
        except backup.BackupError as e:
            return self._error(str(e), 404)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    async def handle_backup_restore(self, request: web.Request):
        """?name=<已有的一份>，或者请求体就是 .tar.gz（「从文件恢复」）。恢复好了网关自己重启。"""
        self._require_login(request)
        name = str(request.query.get("name") or "")
        tmp_dir = Path(tempfile.mkdtemp(prefix="hub-restore-", dir=str(self.data_dir.parent)))
        try:
            path = tmp_dir / "restore.tar.gz"
            if name:
                await self.backups.fetch(name, path)
            else:
                size = 0
                with open(path, "wb") as f:
                    async for chunk in request.content.iter_chunked(1024 * 1024):
                        size += len(chunk)
                        if size > backup.MAX_RESTORE:
                            raise backup.BackupError("文件太大了（超过 8 GB）")
                        await self._blocking(f.write, chunk)
                if not size:
                    raise backup.BackupError("文件是空的")
            r = await self.backups.restore(path)
            health.event("update", "从备份恢复，网关重启")
            return self._json({"ok": True, **r})
        except backup.BackupError as e:
            return self._error(str(e), 400)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ---------- 更新网关 ----------

    async def handle_update(self, request: web.Request):
        """当前版本、最近一次检查的结果、最近一次更新的进度（页面在更新期间轮询它）。"""
        self._require_login(request)
        version = await self._blocking(self.updater.version)
        status = await self._blocking(self.updater.status)
        # 检查之后代码变了（更新过）的话，那次的结果就不算数了，页面会重新检查
        check = self.updater.last_check
        if check and check.get("current", {}).get("commit") != version["current"].get("commit"):
            check = None
        return self._json({"ok": True, **version, "check": check, "update": status})

    async def handle_update_check(self, request: web.Request):
        """和远端比较有没有新版本，只取不改；连不上时 check.state 为 error，message 说明原因。"""
        self._require_login(request)
        await self._read_json(request)
        result = await self._blocking(self.updater.check)
        return self._json({"ok": True, "check": result})

    async def handle_update_start(self, request: web.Request):
        """在后台运行 scripts/update.sh：快进代码、按需补装依赖、重启网关；失败时退回原来的版本。"""
        self._require_login(request)
        await self._read_json(request)
        # 开始前把登录交接出去：网关重启后页面不用重新登录
        await self._blocking(self.sessions.save, self.sessions_handover)
        try:
            status = await self._blocking(self.updater.start)
        except updater.UpdateError as e:
            self.sessions_handover.unlink(missing_ok=True)
            return self._error(str(e), 409)
        except OSError as e:
            self.sessions_handover.unlink(missing_ok=True)
            return self._error(f"启动更新失败：{e}", 500)
        self.logger.bind(tag=TAG).info(f"管理后台开始更新网关（来源 {request.remote}）")
        return self._json({"ok": True, "update": status})

    # ---------- 大模型 ----------

    def _claude_install(self, merged: dict, version: bool = True) -> dict:
        """version=False 只看装没装：查版本要运行一次 claude --version（设备上约半秒）。"""
        from core.providers.llm.claude_cli.claude_cli import find_claude_cli

        entry = (merged.get("LLM") or {}).get(pages.CLAUDE_CLI_ENTRY) or {}
        cli = find_claude_cli(entry.get("cli_path") or None)
        return {"installed": bool(cli), "path": cli or "", "version": _claude_version(cli) if cli and version else ""}

    _dsh_version_cache = {}

    def _dsh_install(self, merged: dict, version: bool = True) -> dict:
        """网关上有没有 dsh 和 Node 24；版本要启动一次 node（约 1 秒），按路径缓存。"""
        from core.agent.dsh_session import dsh_version, find_dsh, find_node_dir

        entry = (merged.get("LLM") or {}).get(pages.DSH_ENTRY) or {}
        dsh, node = find_dsh(entry.get("dsh_path") or None), find_node_dir(entry.get("node_dir") or None)
        ver = ""
        if dsh and version:
            ver = self._dsh_version_cache.get(dsh)
            if ver is None:
                try:
                    ver = dsh_version(dsh, node)
                except Exception:  # noqa: BLE001
                    ver = ""
                self._dsh_version_cache[dsh] = ver
        return {"installed": bool(dsh), "path": dsh or "", "node": node or "", "version": ver}

    async def handle_llm_dsh(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_dsh, body, merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        self.logger.bind(tag=TAG).info(f"管理后台更新了 DSH 设置: {', '.join(changed) or '无变化'}")
        return self._json({"ok": True, "changed": changed, **await self._apply_if_selected("LLM", pages.DSH_ENTRY, changed)})

    # ---------- [xiaozhi-hub] 设备页（设计画布第 19 块）：每台设备分别配置 ----------

    def _device_summary(self, device: str, merged: dict) -> dict:
        """这台设备在网关上的数据：住宅地址、儿童模式、家人声音、聊天记录。"""
        from core.utils import device_homes, device_lists, device_prefs

        home = device_homes.get(device)
        kids = device_prefs.kids(device)
        try:
            count = chat_history.db().message_count(device)
            memory = len((chat_history.db().memory(device) or {}).get("summary") or "")
        except Exception:  # noqa: BLE001
            count, memory = 0, 0
        try:
            people = len(local_voiceprint.people(device))
        except Exception:  # noqa: BLE001
            people = 0
        return {"home": home["name"] if home else "", "kids": f"开 · {kids['age']} 岁" if kids else "关",
                "voices": people, "messages": count, "memory_chars": memory,
                "lists": device_lists.count(device)}

    async def handle_device_settings(self, request: web.Request):
        """设备页：见过的每台设备（心跳、连过、存过设置或记录的），各自单独设了什么，以及可选的模型、音色、人设、插件。"""
        self._require_login(request)
        from core.utils import device_settings

        merged = await self._blocking(self._merged)
        connected = {d["device_id"]: d for d in connections.snapshot() if d.get("device_id")}
        seen = {d["device_id"]: d for d in presence.snapshot(list(connected))}
        settings = device_settings.all_devices()
        try:
            stored = await self._blocking(chat_history.db().memory_devices)
        except Exception:  # noqa: BLE001
            stored = []
        ids = list(seen) + [d for d in list(settings) + list(stored) if d not in seen]
        models = (await self._kiosk_models(merged))["options"]
        label_of = {o["entry"]: o["label"] + (f" · {o['model']}" if o.get("model") and o["kind"] == "api" else "") for o in models}
        tts = pages.describe_tts(merged)
        intent = pages.describe_intent(merged)
        global_voice = next((v["name"] for v in tts["voices"] if v["value"] == tts["voice"]), tts["voice"])
        glob = device_settings.global_plugins(merged)
        out = []
        for d in ids:
            s = settings.get(d, {})
            remembered = (llm_router.store().get(d) or {}).get("model")
            p = seen.get(d) or {"state": "offline", "last_seen": 0, "version": ""}
            out.append({"device_id": d, "name": s.get("name", ""), "state": p["state"], "last_seen": p["last_seen"],
                        "version": p.get("version", ""), "model": s.get("model"), "remembered": remembered,
                        "remembered_label": llm_router.model_label(remembered) if remembered else "",
                        "tts": s.get("tts"), "prompt": s.get("prompt"),
                        "plugins": device_settings.overrides(s.get("plugins"), glob) or None,
                        "data": await self._blocking(self._device_summary, d, merged)})
        engines = [{"entry": e["entry"], "label": e["label"], "custom": bool(e.get("custom")),
                    "voices": [{"value": v["value"], "name": v["name"], "group": v.get("group", "")} for v in
                               next(c for c in catalog.TTS_ENGINES if c["id"] == e["id"])["voices"]]}
                   for e in tts["engines"] if e["configured"]]
        return self._json({
            "ok": True, "devices": out, "now": int(time.time()),
            "global": {"model": llm_router.model_label((merged.get("selected_module") or {}).get("LLM") or ""), "voice": global_voice,
                       "tts_label": next((e["label"] for e in tts["engines"] if e.get("using")), tts["selected"]),
                       "plugins": [p["name"] for p in intent["plugins"] if p["enabled"]], "prompt": str(merged.get("prompt") or "")},
            "options": {"models": [{"entry": o["entry"], "label": label_of[o["entry"]]} for o in models],
                        "tts": engines, "personas": device_settings.PERSONAS,
                        "plugins": [{"name": p["name"], "label": p["label"], "needs_config": p["needs_config"]} for p in intent["plugins"]]},
        })

    async def handle_device_settings_save(self, request: web.Request):
        """{"device", "name"?, "model"?, "tts"?, "prompt"?, "plugins"?, "plugin"?}：给了的项才改，null 是改回跟着全局。
        plugins 是这台改过的插件 {插件: true/false}；plugin 只改一个 {"name", "state": "on"|"off"|null}（意图识别页的小框）。
        默认模型：写进这台设备记住的模型，在线的连接马上换过去（和叫名字换模型同一个机制）。"""
        self._require_login(request)
        from core.utils import device_settings

        body = await self._read_json(request)
        device = str(body.get("device") or "")
        merged = await self._blocking(self._merged)
        values = {k: body[k] for k in ("name", "model", "tts", "prompt", "plugins", "plugin") if k in body}
        try:
            saved = await self._blocking(device_settings.put, device, values, merged)
        except ValueError as e:
            return self._error(str(e), 400)
        note = "已保存，这台设备下一次对话就用上"
        if "model" in values:
            if values["model"]:
                name = str(values["model"])
                running = self.config.setdefault("LLM", {})
                if running.get(name) != merged["LLM"][name]:
                    running[name] = copy.deepcopy(merged["LLM"][name])
                await self._blocking(llm_router.store().put, device, {"model": name})
                for item in connections.snapshot():
                    conn = connections.get(item["session_id"])
                    if conn is not None and item["device_id"] == device:
                        try:
                            await self._blocking(llm_router.switch, conn, name, remember=False)
                        except Exception as e:  # noqa: BLE001
                            self.logger.bind(tag=TAG).warning(f"设备 {device} 在线切模型失败: {e}")
            else:
                await self._blocking(llm_router.store().forget, device)
        self.logger.bind(tag=TAG).info(f"管理后台改了设备 {device} 的设置：{', '.join(values) or '无'}")
        return self._json({"ok": True, "settings": saved, "note": note})

    def _device_online(self, device: str) -> bool:
        """连着网关，或者心跳还新鲜（设备页显示「待机」「对话中」的那些）。"""
        connected = self._connected_ids()
        if device in connected:
            return True
        return any(d["device_id"] == device and d["state"] != "offline" for d in presence.snapshot(connected))

    async def handle_device_forget(self, request: web.Request):
        """删除设备（设计画布第 37 块）：{"device", "chat"?: 默认 true, "data"?: 默认 true, "password"?}。
        名字、单独设置、记住的模型、心跳一定删；chat 连聊天记录、记忆、拍照问答的照片一起删；
        data 连住宅地址、儿童/翻译模式和音色偏好、家人声音、清单一起删。费用统计不删。
        设备在线时必须带管理员密码，这里校验（不只靠页面），错了等 1 秒、什么都不删。"""
        self._require_login(request)
        from core.utils import device_homes, device_lists, device_prefs, device_settings

        body = await self._read_json(request)
        device = str(body.get("device") or "")
        if not device:
            return self._error("缺少设备", 400)
        if self._device_online(device):
            stored = await self._blocking(config_store.get_password_hash, self.config_path)
            if not stored or not await self._blocking(auth.verify_password, str(body.get("password") or ""), stored):
                await asyncio.sleep(1)
                self.logger.bind(tag=TAG).warning(f"删除在线设备 {device}：管理员密码不对，没有删除")
                return self._error("密码错误，没有删除", 403)   # 不用 401：页面见 401 会当成登录过期
        await self._blocking(device_settings.forget, device)
        await self._blocking(llm_router.store().forget, device)
        presence.forget(device)
        deleted = 0
        if body.get("chat", True):
            online = [c for c in (connections.get(i["session_id"]) for i in connections.snapshot()
                                  if i["device_id"] == device) if c is not None]
            merged = await self._blocking(self._merged)
            deleted = (await self._blocking(chat_history.clear, device, merged, False, online))["deleted"]
            await self._blocking(photo_ask.clear, device)
        if body.get("data", True):
            await self._blocking(device_homes.put, device, None)
            for mod in (device_prefs, local_voiceprint, device_lists):
                await self._blocking(mod.forget, device)
        self.logger.bind(tag=TAG).info(f"管理后台删除了设备 {device}（聊天记录 {deleted} 条"
                                       f"{'，其它数据' if body.get('data', True) else ''}）")
        return self._json({"ok": True, "deleted": deleted})

    # ---------- [xiaozhi-hub] 智能体页（设计画布第 18 块） ----------

    async def handle_agents(self, request: web.Request):
        """一页列出所有能派活的：本机（DSH、Claude Code）、云端（Grok Bot）、自己加的（OpenAI 兼容、Dify、Coze）。"""
        self._require_login(request)
        merged = await self._blocking(self._merged)
        llm = pages.describe_llm(merged)
        calls = llm["callable"]
        dsh_inst = await self._blocking(self._dsh_install, merged)
        claude_inst = await self._blocking(self._claude_install, merged, False)
        grok = self.grokbot.status()["account"]
        return self._json({
            "ok": True, "default": llm["selected"],
            "local": [
                {"id": "dsh", "name": "DSH", "sub": "DeepSeek Harness", "entry": pages.DSH_ENTRY, "logo": catalog.LOGOS["dsh"],
                 "state": "ready" if llm["dsh"]["exists"] and dsh_inst["installed"] else "missing" if not dsh_inst["installed"] else "setup",
                 "version": dsh_inst.get("version", ""), "aliases": calls.get(pages.DSH_ENTRY, [])},
                {"id": "claude", "name": "Claude Code", "sub": "Anthropic", "entry": pages.CLAUDE_CLI_ENTRY,
                 "logo": catalog.LOGOS["claude_cli"],
                 "state": "ready" if claude_inst["installed"] and llm["claude"]["exists"] else "missing",
                 "aliases": calls.get(pages.CLAUDE_CLI_ENTRY, [])},
            ],
            "cloud": {"bots": [{**b, "aliases": calls.get(b["entry"], [])} for b in llm["grok"]["bots"]],
                      "logged_in": bool(grok.get("logged_in")), "needs_login": bool(grok.get("needs_login"))},
            "custom": [{**a, "logo": pages.agent_logo(a)} for a in pages.custom_agents(merged)],
            "logos": {k: catalog.LOGOS[k] for k in ("codex", "grok")},
            "kinds": catalog.AGENT_KINDS, "dify_modes": catalog.DIFY_MODES,
        })

    async def handle_agent_save(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            entry = await self._blocking(pages.save_agent, body, merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        self.logger.bind(tag=TAG).info(f"管理后台保存了智能体 {entry}")
        applied = await self._apply_if_selected("LLM", entry, ["saved"])
        return self._json({"ok": True, "entry": entry, **applied})

    async def handle_agent_delete(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            await self._blocking(pages.delete_agent, str(body.get("entry") or ""), merged, self.config_path)
        except KeyError:
            return self._error("没有这个智能体", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        (self.config.get("LLM") or {}).pop(str(body.get("entry") or ""), None)
        return self._json({"ok": True})

    async def handle_agent_test(self, request: web.Request):
        """{"entry"}：用保存的设置问一句「你好」，返回回答和用时（不记费用、不进聊天记录）。"""
        self._require_login(request)
        body = await self._read_json(request)
        merged = await self._blocking(self._merged)
        entry = str(body.get("entry") or "")
        cfg = (merged.get("LLM") or {}).get(entry)
        if not (entry.startswith(pages.AGENT_PREFIX) and isinstance(cfg, dict)):
            return self._error("没有这个智能体", 404)
        started = time.monotonic()
        question = "你好，用一句话介绍一下你自己。"
        try:
            if cfg.get("type") == "agent_api":
                from core.agent.api_agent_session import ApiAgentConfig, ApiAgentSession

                s = ApiAgentSession(ApiAgentConfig(name=str(cfg.get("name") or entry), base_url=str(cfg.get("base_url") or ""),
                                                   api_key=str(cfg.get("api_key") or ""), model=str(cfg.get("model") or "")))
                await s.start()
                parts, err = [], None
                async def run_agent():
                    nonlocal err
                    async for ev in s.send(question):
                        if hasattr(ev, "text"):
                            parts.append(ev.text)
                        elif hasattr(ev, "kind"):
                            err = ev.detail or ev.kind.value
                await asyncio.wait_for(run_agent(), 60)
                if err:
                    return self._json({"ok": False, "error": err[:300]})
                text = "".join(parts).strip()
            else:
                from core.utils import llm as llm_factory

                def run():
                    inst = llm_factory.create_instance(cfg["type"], cfg)
                    return "".join(t for t in inst.response("admin-test", [{"role": "user", "content": question}])
                                   if isinstance(t, str))
                text = (await asyncio.wait_for(self._blocking(run), 60)).strip()
        except asyncio.TimeoutError:
            return self._json({"ok": False, "error": "60 秒没回应"})
        except Exception as e:  # noqa: BLE001 —— 各家的报错都原样告诉用户
            return self._json({"ok": False, "error": f"{e.__class__.__name__}: {str(e)[:200]}"})
        if not text:
            return self._json({"ok": False, "error": "连上了，但它没有回答"})
        return self._json({"ok": True, "reply": text[:300], "seconds": round(time.monotonic() - started, 1)})

    async def handle_llm(self, request: web.Request):
        self._require_login(request)
        merged = await self._blocking(self._merged)
        data = pages.describe_llm(merged)
        data["claude"]["install"] = await self._blocking(self._claude_install, merged)
        data["dsh"]["install"] = await self._blocking(self._dsh_install, merged)
        data["running"] = self._running("LLM")
        data["logos"] = catalog.LOGOS   # 设计画布第 42 块：本机 CLI、Grok Bot 的图标
        return self._json({"ok": True, **data})

    async def handle_llm_claude(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_claude_cli, body, merged, self.config_path)
        except KeyError:
            return self._error("配置里没有 ClaudeCLI 条目", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        self.logger.bind(tag=TAG).info(f"管理后台更新了 Claude CLI 设置: {', '.join(changed) or '无变化'}")
        return self._json({"ok": True, "changed": changed,
                           **await self._apply_if_selected("LLM", pages.CLAUDE_CLI_ENTRY, changed)})

    async def handle_llm_vendor(self, request: web.Request):
        self._require_login(request)
        vendor = request.match_info["vendor"]
        body = await self._read_json(request)
        started = time.monotonic()
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_vendor, vendor, body, merged, self.config_path)
        except KeyError:
            return self._error("不支持这个厂商", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        entry = catalog.VENDOR_BY_ID[vendor]["entry"]
        applied = await self._apply_if_selected("LLM", entry, changed)
        # 用时记进日志：保存曾经要等十几秒，原因没能复现
        self.logger.bind(tag=TAG).info(f"管理后台更新了 {vendor} 的 API 设置: {', '.join(changed) or '无变化'}"
                                       f"（用时 {time.monotonic() - started:.1f} 秒）")
        return self._json({"ok": True, "changed": changed, **applied})

    @staticmethod
    def _test_llm(config: dict) -> dict:
        with billing.unbilled():   # [xiaozhi-hub] 测试连接只问一个字，不记费用
            return AdminHandler._test_llm_once(config)

    @staticmethod
    def _test_llm_once(config: dict) -> dict:
        import httpx
        import openai
        from core.providers.llm.openai.openai import LLMProvider

        started = time.time()
        reply = ""
        try:
            provider = LLMProvider({**config, "timeout": TEST_TIMEOUT})
            provider.client.max_retries = 0   # 默认失败后再试 2 次
            parts = provider.response("", [{"role": "system", "content": "你是语音助手，回答尽量简短。"},
                                           {"role": "user", "content": "只回复一个字：好"}])
            try:
                for part in parts:   # 收到第一个字就够了：地址、Key、模型都没问题
                    if part.strip():
                        reply = part
                        break
            finally:
                parts.close()   # 断开没读完的流
        except openai.AuthenticationError:
            return {"ok": False, "error": "API Key 不对或已失效"}
        except openai.NotFoundError:
            return {"ok": False, "error": "找不到这个模型或接口地址，请检查模型名称和接口地址"}
        except openai.RateLimitError:
            return {"ok": False, "error": "请求太频繁或额度用完了"}
        except (openai.APIConnectionError, httpx.TransportError) as e:
            # 读超时：连接建立了、请求也发出去了，是模型那边迟迟不出字，不是网络不通
            if isinstance(e, httpx.ReadTimeout) or isinstance(e.__cause__, httpx.ReadTimeout):
                return {"ok": False, "error": f"接口连上了，但模型 {TEST_TIMEOUT['read']:.0f} 秒都没有回应。"
                                              "可能是模型想得太久或服务太忙，稍后再试；一直这样就换个模型"}
            return {"ok": False, "error": "连不上接口地址，请检查地址和网络；国外的服务在国内可能要走代理，或者换国内的服务"}
        except openai.APIStatusError as e:
            return {"ok": False, "error": f"接口返回错误 {e.status_code}：{str(e.message)[:200]}"}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
        return {"ok": True, "seconds": round(time.time() - started, 1), "reply": reply.strip()[:60]}

    async def handle_llm_vendor_test(self, request: web.Request):
        self._require_login(request)
        vendor = request.match_info["vendor"]
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            config = pages.vendor_test_config(vendor, body, merged)
        except KeyError:
            return self._error("不支持这个厂商", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        result = await self._blocking(self._test_llm, config)
        return self._json(result) if result["ok"] else self._error(result["error"], 400)

    async def handle_llm_use(self, request: web.Request):
        """切换到本地 CLI 或某个 API 厂商；意图识别自动跟着切。"""
        self._require_login(request)
        body = await self._read_json(request)
        name, result = await self._use_llm(body)
        if name is None:
            return result
        return self._json(result)

    async def _use_llm(self, body: dict):
        """把默认模型切到 body 指定的（{"kind": "cli"} 或 {"kind": "api", "vendor": ...}）。

        成功返回 (条目名, 结果)；失败返回 (None, 错误响应)。
        """
        merged = await self._blocking(self._merged)
        if body.get("kind") == "cli":
            name = pages.CLAUDE_CLI_ENTRY
        elif body.get("kind") == "dsh":
            name = pages.DSH_ENTRY
            if name not in (merged.get("LLM") or {}):
                return None, self._error("先保存一次 DSH 的设置", 400)
        else:
            vendor = catalog.VENDOR_BY_ID.get(str(body.get("vendor") or ""))
            if vendor is None:
                return None, self._error("不支持这个厂商", 404)
            name = vendor["entry"]
            if not pages.describe_vendor(vendor, merged)["configured"]:
                return None, self._error(
                    f"{vendor['label']} 还没配置好，请先填写接口地址、模型和 API Key 并保存", 400)
        try:
            result = await self._switch("LLM", name)
        except KeyError:
            return None, self._error(f"配置里没有 {name}", 404)
        if not result["ok"]:
            return None, self._error(result["note"], 400)

        merged = await self._blocking(self._merged)
        intent = await self._blocking(pages.desired_intent, merged, name, self.config_path)
        if config_store.entry_type(merged, "Intent") != intent:
            try:
                intent_result = await self._switch("Intent", pages.intent_entry_name(merged, intent))
                note = "意图识别已自动改为" + ("“不用插件”" if intent == "nointent" else "“用插件”")
                result["note"] += "；" + (note if intent_result["ok"] else intent_result["note"])
            except KeyError:
                result["note"] += f"；配置里没有 {intent}，请检查意图识别"
        return name, result

    # ---------- 本机设备接口 ----------

    @staticmethod
    def _from_this_machine(request: web.Request) -> bool:
        """请求直接来自本机。经过反向代理转发来的（带 X-Forwarded-For / Forwarded）不算：
        代理和网关在同一台机器上时来源地址也是 127.0.0.1，但发起请求的可能是任何人。"""
        if "X-Forwarded-For" in request.headers or "Forwarded" in request.headers:
            return False
        return request.remote in ("127.0.0.1", "::1")

    async def handle_kiosk_llm(self, request: web.Request):
        """可选的模型（装了 Claude Code 的话排第一个，然后是配好的 API 厂商、勾选的 Grok Bot）和当前选中的。

        带 ?device=<device-id> 时，selected 是这台设备实际会用的模型：它上次切到的（呼名或在这里切换），
        还可用的话；default 始终是后台默认模型。
        """
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        merged = await self._blocking(self._merged)
        return self._json({"ok": True, **await self._kiosk_models(merged, request.query.get("device"))})

    async def _kiosk_models(self, merged: dict, device: str = None) -> dict:
        data = pages.describe_llm(merged)
        options = [
            {"kind": "api", "vendor": v["id"], "label": v["label"], "entry": v["entry"], "model": v["model"]}
            for v in data["vendors"] if v.get("configured")
        ]
        install = await self._blocking(self._claude_install, merged, version=False)
        if install.get("installed"):
            options.insert(0, {"kind": "cli", "vendor": "claude-code", "label": "Claude Code",
                               "entry": pages.CLAUDE_CLI_ENTRY, "model": data["claude"]["values"].get("model", "")})
        if data["dsh"]["exists"] and (await self._blocking(self._dsh_install, merged, False))["installed"]:
            options.insert(1 if install.get("installed") else 0,
                           {"kind": "dsh", "vendor": "dsh", "label": "DSH", "entry": pages.DSH_ENTRY,
                            "model": data["dsh"]["values"].get("model", "")})
        options += [{"kind": "agent", "vendor": "agent", "label": a["name"], "entry": a["entry"], "model": "智能体"}
                    for a in pages.custom_agents(merged) if a["ready"]]
        options += [{"kind": "grok", "vendor": "grok_bot", "label": b["bot_name"], "entry": b["entry"], "model": "Grok Bot"}
                    for b in data["grok"]["bots"] if llm_router.model_ready(merged, b["entry"])]
        # 每个能用的模型带上它的称呼（「嗨 + 称呼」临时叫它，设备设置页「智能体 → 可以叫的」显示）
        from core.agent import call_names
        names = (merged.get("call_names") or {}).get("models") or call_names.DEFAULT_MODELS
        for o in options:
            o["calls"] = [str(a) for a in (names.get(o["entry"]) or [])][:3]
            o["logo"] = pages.entry_logo(merged, o["entry"])   # 设计画布第 42 块：设备上没有的图标会用自己猜的
        selected = data["selected"]
        if device:
            name = (llm_router.store().get(device) or {}).get("model")
            if name and llm_router.model_ready(merged, name) and any(o["entry"] == name for o in options):
                selected = name
        return {"selected": selected, "default": data["selected"], "kind": data["kind"], "vendor": data["vendor"],
                "options": options}

    async def handle_kiosk_llm_use(self, request: web.Request):
        """把这台设备切到 body 指定的模型（{"kind": "cli"}、{"kind": "api", "vendor": …}、{"kind": "grok", "entry": …}，
        都带 "device"），同呼名切换：只这台设备切过去并记住，在线的连接马上跟着切（新模型从新对话开始），
        意图识别跟着这台设备的模型走（llm_router.intent_mode）。后台默认模型和全局意图识别不变，
        不写配置、不重建默认实例；默认模型只在管理后台改。

        返回切换后的模型列表（同 GET /kiosk/llm?device=…），设备不用再查一次。
        """
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        device = str(body.get("device") or "")
        if not device:
            return self._error("缺少 device", 400)
        merged = await self._blocking(self._merged)
        kind = body.get("kind")
        if kind == "grok":
            name = str(body.get("entry") or "")
            if name not in {b["entry"] for b in pages.grok_entries(merged)} or not llm_router.model_ready(merged, name):
                return self._error("没有这个 Grok Bot，请先在管理后台的 Grok Bot 页勾选", 404)
        elif kind == "dsh":
            name = pages.DSH_ENTRY
            if name not in (merged.get("LLM") or {}):
                return self._error("还没在管理后台设置 DSH", 404)
        elif kind == "agent":
            name = str(body.get("entry") or "")
            if name not in {a["entry"] for a in pages.custom_agents(merged) if a["ready"]}:
                return self._error("没有这个智能体，请先在管理后台的「智能体」页加上", 404)
        elif kind == "cli":
            name = pages.CLAUDE_CLI_ENTRY
            if name not in (merged.get("LLM") or {}):
                return self._error(f"配置里没有 {name}", 404)
        else:
            vendor = catalog.VENDOR_BY_ID.get(str(body.get("vendor") or ""))
            if vendor is None:
                return self._error("不支持这个厂商", 404)
            name = vendor["entry"]
            if not pages.describe_vendor(vendor, merged)["configured"]:
                return self._error(f"{vendor['label']} 还没配置好，请先填写接口地址、模型和 API Key 并保存", 400)
        # 后台保存过、但没设成默认的条目，运行中的配置里还是旧的（或没有）：补进去，切换时照它创建实例
        running = self.config.setdefault("LLM", {})
        if running.get(name) != merged["LLM"][name]:
            running[name] = copy.deepcopy(merged["LLM"][name])
        before = llm_router.store().get(device)
        await self._blocking(llm_router.store().put, device, {"model": name})
        for item in connections.snapshot():
            conn = connections.get(item["session_id"])
            if conn is None or item["device_id"] != device:
                continue
            try:
                ok = await self._blocking(llm_router.switch, conn, name, remember=False)
                error = "" if ok is not False else "模型没有配置好"
            except Exception as e:
                ok, error = False, str(e).strip() or type(e).__name__
            if ok is False:
                self.logger.bind(tag=TAG).error(f"在线连接 {item['session_id']} 切换模型 {name} 失败: {error}")
                if before:   # 恢复成原来记住的
                    await self._blocking(llm_router.store().put, device,
                                         {k: v for k, v in before.items() if k != "last_active"})
                else:
                    await self._blocking(llm_router.store().forget, device)
                return self._error(f"切换失败：{error}", 500)
        self.logger.bind(tag=TAG).info(f"设备 {device} 切换模型为 {name}（只这台设备）")
        return self._json({"ok": True, "applied": True, "note": "已切换，这台设备之后都用它",
                           **await self._kiosk_models(merged, device)})

    async def handle_kiosk_reports(self, request: web.Request):
        """{"device", "quiet", "play"}：返回这台设备有几条待汇报。

        quiet：设备是否在睡眠时段（期间不主动念）。每次查询都带上，网关重启后不会丢。
        play：用户点了"有一条待汇报"，马上在设备的连接上念（睡眠时段也念）；playing 表示已安排，设备没连着时为 false。
        """
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        device = str(body.get("device") or "")
        if not device:
            return self._error("缺少 device", 400)
        reports.set_quiet(device, bool(body.get("quiet")))
        presence.beat(device, str(body.get("version") or ""))   # 设备每 10 秒查一次：顺便当心跳（状态页的在线/待机）
        playing = bool(body.get("play")) and reports.deliver_now(device)
        # admin：网关后台的局域网地址。设备经隧道连网关，自己不知道网关在局域网里的地址，设置页「本机 IP」要用
        from core.utils.util import get_local_ip
        port = int((self.config.get("server") or {}).get("http_port", 8003))
        return self._json({"ok": True, "count": reports.count(device), "playing": playing,
                           **self.device_live.beat(device, body.get("live")),   # 后台拖的音量、亮度；后台看着时让它每秒查
                           "control": self.device_actions.heartbeat(device, body.get("control"), body.get("update")),
                           "admin": f"http://{get_local_ip()}:{port}/admin",
                           "screenshot": device_health.take_pending(device)})   # 后台点了「截一张」（设计画布第 83 块）

    # ---------- 设备健康上报、后台看屏幕（设计画布第 83 块） ----------

    async def handle_kiosk_health(self, request: web.Request):
        """设备每分钟报一份健康状况（客户端 health.py）：只留每台最新的一份。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        if (request.content_length or 0) > device_health.MAX_REPORT:
            return self._error("太大了", 413)
        body = await self._read_json(request)
        device = str(body.get("device") or "")
        if not device:
            return self._error("缺少 device", 400)
        await self._blocking(device_health.put, device, body)
        return self._json({"ok": True})

    async def handle_kiosk_screenshot(self, request: web.Request):
        """?device=…：body 是 PNG（截好了），或 JSON {"error"}（没截成）。只留最新一张。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        device = request.query.get("device") or ""
        if not device:
            return self._error("缺少 device", 400)
        if request.content_type == "application/json":
            body = await self._read_json(request)
            device_health.shot_failed(device, body.get("error") or "没截成")
            return self._json({"ok": True})
        data, size = bytearray(), 0
        async for chunk in request.content.iter_chunked(256 * 1024):
            size += len(chunk)
            if size > device_health.MAX_SHOT:
                return self._error("截图太大", 413)
            data += chunk
        if not bytes(data[:8]) == b"\x89PNG\r\n\x1a\n":
            return self._error("不是 PNG", 400)
        await self._blocking(device_health.save_screenshot, device, bytes(data))
        return self._json({"ok": True})

    async def handle_device_actions(self, request: web.Request):
        self._require_login(request)
        devices = presence.snapshot(self._connected_ids())
        for row in devices:
            row["history_key"] = health.device_key(row["device_id"])
            row["trouble"] = device_health.trouble(row["device_id"])
            row.update(self.device_actions.view(row["device_id"]))
        return self._json({"ok": True, "devices": devices, "now": int(time.time())})

    async def handle_device_action(self, request: web.Request):
        self._require_login(request)
        origin = request.headers.get("Origin")
        if ((origin and origin != f"{request.scheme}://{request.host}")
                or request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
            return self._error("请从当前网关后台发起操作", 403)
        body = await self._read_json(request)
        device = body.get("device")
        if not isinstance(device, str) or len(device) > 128:
            return self._error("请指定设备", 400)
        try:
            result = self.device_actions.request(device, body.get("action"), request.cookies[COOKIE_NAME],
                                                 prepare=body.get("prepare") is True, token=body.get("token"))
        except ValueError as e:
            return self._error(str(e), 409)
        return self._json({"ok": True, **result})

    async def handle_device_live(self, request: web.Request):
        """?device=…：这台设备现在的音量、亮度、屏幕熄没熄（设备每次查待汇报时报上来的）。后台读一次，设备就在一分钟内每秒查一次。"""
        self._require_login(request)
        device = request.query.get("device") or ""
        if not device or len(device) > 128:
            return self._error("请指定设备", 400)
        return self._json({"ok": True, **self.device_live.view(device)})

    async def handle_device_live_set(self, request: web.Request):
        """{"device", "volume"?, "brightness"?}：后台拖了滑块，设备下一次查询（一秒内）时设上。"""
        self._require_login(request)
        origin = request.headers.get("Origin")
        if ((origin and origin != f"{request.scheme}://{request.host}")
                or request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
            return self._error("请从当前网关后台发起操作", 403)
        body = await self._read_json(request)
        device = body.get("device")
        if not isinstance(device, str) or not device or len(device) > 128:
            return self._error("请指定设备", 400)
        try:
            got = self.device_live.set(device, body)
        except ValueError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True, **got})

    async def handle_device_ack(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        if not self.device_actions.acknowledge(str(body.get("device") or ""), body):
            return self._error("操作已失效", 409)
        return self._json({"ok": True})

    async def handle_device_health(self, request: web.Request):
        """后台「设备」页：每台设备最新的健康报告、截图时间、是不是在等截图。"""
        self._require_login(request)
        names = await self._blocking(self._device_names)
        items = await self._blocking(device_health.view)
        return self._json({"ok": True, "activity": await self._blocking(health.recent_activity),
                           "devices": [{**v, "device_id": d, "name": names.get(d, "")} for d, v in sorted(items.items())]})

    async def handle_device_screenshot_request(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        device = str(body.get("device") or "")
        if not device:
            return self._error("缺少 device", 400)
        device_health.request_screenshot(device)
        return self._json({"ok": True})

    async def handle_device_screenshot(self, request: web.Request):
        self._require_login(request)
        path = device_health.shot_path(request.match_info["device"])
        if not os.path.exists(path):
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={**SECURITY_HEADERS, "Cache-Control": "no-store"})

    async def handle_kiosk_asr(self, request: web.Request):
        """只识别、不对话：body 是 10 秒以内的 16kHz 单声道 16 位 PCM，返回 {"text", "ms"}。

        用服务已经加载、所有连接共用的本机识别模型（设备客户端用它复核唤醒词）。
        当前识别不是本机模型（如豆包流式）时返回 501，客户端据此跳过复核。
        """
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        asr = getattr(self.ws_server, "_asr", None)
        if not callable(getattr(asr, "recognize_pcm", None)):
            return self._error("当前语音识别不是本机模型", 501)
        pcm = await request.read()
        if len(pcm) < 2 or len(pcm) > KIOSK_ASR_MAX_BYTES:
            return self._error("要 10 秒以内的 16kHz 单声道 16 位 PCM", 400)
        started = time.monotonic()
        text = await self._blocking(asr.recognize_pcm, pcm)
        return self._json({"ok": True, "text": text, "ms": round((time.monotonic() - started) * 1000)})

    async def handle_kiosk_tts(self, request: web.Request):
        """{"text"}：只合成、不对话，返回 16 位单声道 WAV（24 kHz）。

        用运行中配置选的语音合成和音色（和设备听到的回复一样）。设备客户端设提醒时用它把要念的话预先合成好
        存在本机，到点直接播，不再依赖网关。流式合成（没有整句合成）返回 501，客户端到点只响铃、屏幕显示文字。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        text = str(body.get("text") or "").strip()
        if not text or len(text) > KIOSK_TTS_MAX_CHARS:
            return self._error(f"text 要 1 到 {KIOSK_TTS_MAX_CHARS} 个字", 400)
        started = time.monotonic()
        try:
            pcm = await self._blocking(self._synthesize, text)
        except NotImplementedError:
            return self._error("当前语音合成不支持整句合成", 501)
        except Exception as e:
            self.logger.bind(tag=TAG).warning(f"/kiosk/tts 合成失败: {e}")
            pcm = None
        if not pcm:
            return self._error("合成失败，请检查语音合成服务能否访问", 502)
        self.logger.bind(tag=TAG).info(f"/kiosk/tts 合成 {len(text)} 字，用时 {time.monotonic() - started:.1f}s")
        return web.Response(body=_wav(pcm, KIOSK_TTS_RATE), content_type="audio/wav", headers=SECURITY_HEADERS)

    async def handle_kiosk_voice(self, request: web.Request):
        """?device=：这台设备回答用的声音（设计画布第 34 块）。engine 是运行中选的语音合成，voices 是它的音色，
        current 是这台设备单独设的（没设是 null，跟着网关的 default）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.admin import catalog
        from core.utils import device_settings

        merged = await self._blocking(self._merged)
        entry = (merged.get("selected_module") or {}).get("TTS") or ""
        engine = next((e for e in catalog.TTS_ENGINES if e["entry"] == entry), None)
        conf = (merged.get("TTS") or {}).get(entry) or {}
        from core.agent import voice_clone

        own = device_settings.get(request.query.get("device") or "").get("tts") or {}
        current = own.get("voice") if own.get("entry") == entry else None
        if own.get("entry") == voice_clone.ENTRY:
            current = voice_clone.PREFIX_VALUE + own.get("voice", "")
        clones = await voice_clone.refresh(merged)
        return self._json({"ok": True, "engine": entry, "label": engine["label"] if engine else entry,
                           "voices": [{"value": v["value"], "name": v["name"], "style": v.get("style", "")}
                                      for v in (engine or {}).get("voices") or []],
                           "default": conf.get("voice") or "", "current": current,
                           # 复刻的声音（设计画布第 50 块）：value 是 clone:<voice_id>
                           "clones": clones, "clone": voice_clone.ready(merged)})

    async def handle_kiosk_voice_set(self, request: web.Request):
        """{"device", "voice"}：这台设备回答用这个音色（下一次连接生效）；voice 为 null 时跟着网关。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import device_settings

        from core.agent import voice_clone

        body = await self._read_json(request)
        device, voice = str(body.get("device") or ""), body.get("voice")
        merged = await self._blocking(self._merged)
        entry = (merged.get("selected_module") or {}).get("TTS") or ""
        if isinstance(voice, str) and voice.startswith(voice_clone.PREFIX_VALUE):     # 复刻的声音
            entry, voice = voice_clone.ENTRY, voice[len(voice_clone.PREFIX_VALUE):]
        try:
            await self._blocking(device_settings.put, device,
                                 {"tts": None if voice is None else {"entry": entry, "voice": str(voice)}}, merged)
        except ValueError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True})

    # ---------- 声音复刻（core/agent/voice_clone.py，设计画布第 50 块） ----------

    async def handle_kiosk_voice_clone(self, request: web.Request):
        """[xiaozhi-hub] ?device=&name=，请求体是设备录的 WAV：交给百炼复刻。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import voice_clone

        audio = await request.read()
        device = request.query.get("device") or ""
        merged = await self._blocking(self._merged)
        source = (await self._blocking(self._device_names)).get(device, "") or "设备"
        try:
            v = await voice_clone.create(merged, request.query.get("name") or "", audio, "device.wav", source)
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)})
        self.logger.bind(tag=TAG).info(f"设备 {device} 复刻了声音「{v['name']}」：{v['voice_id']}")
        return self._json({"ok": True, "clone": v})

    async def handle_clones(self, request: web.Request):
        self._require_login(request)
        from core.agent import voice_clone

        merged = await self._blocking(self._merged)
        names = await self._blocking(self._device_names)
        from core.utils import device_settings
        using = {}
        for dev, s in device_settings.all_devices().items():
            t = s.get("tts") or {}
            if t.get("entry") == voice_clone.ENTRY:
                using.setdefault(t.get("voice"), []).append(names.get(dev) or dev)
        clones = [{**c, "devices": using.get(c["voice_id"], [])} for c in await voice_clone.refresh(merged)]
        return self._json({"ok": True, "clones": clones, **voice_clone.ready(merged),
                           "device_list": [{"id": d, "name": n} for d, n in names.items()]})

    async def handle_clone_create(self, request: web.Request):
        """multipart：name、audio（10–20 秒的 wav / mp3 / m4a）。"""
        self._require_login(request)
        from core.agent import voice_clone

        name, audio, filename = "", b"", ""
        try:
            reader = await request.multipart()
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name == "name":
                    name = (await part.text())[:40]
                elif part.name == "audio":
                    filename = part.filename or ""
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        audio += chunk
                        if len(audio) > 10 * 1024 * 1024:
                            return self._error("录音太大了（最多 10 MB）", 400)
        except Exception:
            return self._error("上传的格式不对", 400)
        merged = await self._blocking(self._merged)
        try:
            v = await voice_clone.create(merged, name, audio, filename, "上传")
        except ValueError as e:
            return self._error(str(e), 400)
        self.logger.bind(tag=TAG).info(f"管理后台复刻了声音「{v['name']}」：{v['voice_id']}")
        return self._json({"ok": True, "clone": v})

    async def handle_clone_delete(self, request: web.Request):
        self._require_login(request)
        from core.agent import voice_clone
        from core.utils import device_settings

        body = await self._read_json(request)
        vid = str(body.get("voice_id") or "")
        merged = await self._blocking(self._merged)
        try:
            await voice_clone.delete(merged, vid)
        except LookupError as e:
            return self._error(str(e), 404)
        for dev, s in device_settings.all_devices().items():      # 用着它的设备回到跟着网关
            if (s.get("tts") or {}).get("voice") == vid:
                await self._blocking(device_settings.put, dev, {"tts": None}, merged)
        return self._json({"ok": True})

    async def handle_clone_test(self, request: web.Request):
        """{"voice_id", "text"?}：用这个声音说一句，返回 WAV（后台「试听」）。"""
        self._require_login(request)
        from core.agent import voice_clone

        body = await self._read_json(request)
        text = str(body.get("text") or "你好，我是小麦。今天想聊点什么？")[:100]
        merged = await self._blocking(self._merged)
        try:
            wav = await voice_clone.speak(merged, str(body.get("voice_id") or ""), text)
        except LookupError as e:
            return self._error(str(e), 404)
        except ValueError as e:
            return self._error(str(e), 400)
        return web.Response(body=wav, content_type="audio/wav")

    async def handle_clone_apply(self, request: web.Request):
        """{"voice_id", "devices": [设备 ID]}：这些设备用这个声音（下一次连接生效）。"""
        self._require_login(request)
        from core.agent import voice_clone
        from core.utils import device_settings

        body = await self._read_json(request)
        vid = str(body.get("voice_id") or "")
        merged = await self._blocking(self._merged)
        try:
            for dev in [str(d) for d in body.get("devices") or []][:50]:
                await self._blocking(device_settings.put, dev, {"tts": {"entry": voice_clone.ENTRY, "voice": vid}}, merged)
        except ValueError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True})

    def _synthesize(self, text: str) -> bytes:
        from core.providers.tts.dto.dto import InterfaceType
        from core.utils.modules_initialize import initialize_tts

        tts = initialize_tts(self.config)
        if tts.interface_type != InterfaceType.NON_STREAM:
            raise NotImplementedError
        return tts.synthesize_pcm(text, KIOSK_TTS_RATE)

    async def handle_kiosk_chat_history(self, request: web.Request):
        """?device=<device-id>[&limit=N]：这台设备存下来的聊天记录，给屏幕显示。

        返回 {"models": {条目名: [{id, role: user|bot, text, time, interrupted}]}}，每个模型最近 limit 条
        （默认 chat_history.display_limit）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        device = request.query.get("device") or ""
        if not device:
            return self._error("缺少 device", 400)
        cfg = chat_history.settings(await self._blocking(self._merged))
        try:
            limit = max(1, min(int(request.query.get("limit") or cfg["display_limit"]), 500))
        except ValueError:
            return self._error("limit 要是数字", 400)
        models = await self._blocking(chat_history.history, device, limit)
        return self._json({"ok": True, "models": models})

    async def handle_kiosk_geocode(self, request: web.Request):
        """?q=地名：查到的地方 {"name", "latitude", "longitude"}（设备设住宅地址时先确认）。查不到返回 ok:false 和原因。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import open_meteo

        q = (request.query.get("q") or "").strip()
        if not q or len(q) > 40:
            return self._error("q 要 1 到 40 个字", 400)
        try:
            place = await open_meteo.lookup(q)
        except open_meteo.WeatherError as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True, "place": place})

    async def handle_kiosk_home(self, request: web.Request):
        """{"device", "place": {"name", "latitude", "longitude"} | null}：这台设备的住宅地址（core/utils/device_homes.py）。
        问天气没说地点、系统提示里的设备所在地都用它；place 为 null 时删掉，改用后台的设备所在地。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import device_homes

        body = await self._read_json(request)
        device = str(body.get("device") or "").strip()
        place = body.get("place")
        if not device:
            return self._error("缺少 device", 400)
        if place is not None:
            try:
                place = {"name": str(place["name"]).strip(), "latitude": float(place["latitude"]),
                         "longitude": float(place["longitude"])}
            except (KeyError, TypeError, ValueError):
                return self._error("place 要有 name、latitude、longitude", 400)
            if not place["name"] or not (-90 <= place["latitude"] <= 90 and -180 <= place["longitude"] <= 180):
                return self._error("place 不对", 400)
        await self._blocking(device_homes.put, device, place)
        return self._json({"ok": True})

    # ---------- 清单（core/utils/device_lists.py） ----------

    def _lists_url(self, secret: str) -> str:
        return self._photo_url("x").rsplit("/photo/", 1)[0] + f"/lists/{secret}"

    async def _lists_extra(self, device: str, secret: str) -> dict:
        """清单之外设备和手机页要的：在家用的链接、出门用的（经 Tailscale，没装就没有）、能选在哪台响的设备。"""
        from core.agent import intercom

        names = await self._blocking(self._device_names)
        ts = await intercom.tailnet_url()
        return {"url": self._lists_url(secret), "url_out": ts.rsplit("/call", 1)[0] + f"/lists/{secret}" if ts else None,
                "msg_url": self._lists_url(secret).replace("/lists/", "/msg/"),
                "msg_url_out": ts.rsplit("/call", 1)[0] + f"/msg/{secret}" if ts else None,
                "devices": [{"id": d, "name": n or d} for d, n in names.items()], "here": device, "here_name": names.get(device, "")}

    LIST_FIELDS = ("text", "due", "time", "repeat", "remind")

    def _list_change_args(self, b: dict, by: str) -> dict:
        return {"items": b.get("items") or [], "done": b.get("done"), "by": by, "scope": b.get("scope"), "new_name": b.get("new_name"),
                **{k: b[k] for k in self.LIST_FIELDS if k in b}}

    async def handle_kiosk_lists(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import device_lists

        device = request.query.get("device") or ""
        try:
            v = await self._blocking(device_lists.view, device)
        except ValueError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True, **v, **await self._lists_extra(device, v["secret"])})

    async def handle_kiosk_lists_change(self, request: web.Request):
        """{"device", "op", "name", "items", "done", "scope", "new_name", "text", "due", "time", "repeat", "remind"}（设计画布第 76 块）"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import device_lists

        b = await self._read_json(request)
        device = str(b.get("device") or "")
        by = (await self._blocking(self._device_names)).get(device, "") or "设备"
        try:
            v = await self._blocking(lambda: device_lists.change(device, str(b.get("op") or ""), b.get("name"), **self._list_change_args(b, by)))
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True, **v, **await self._lists_extra(device, v["secret"])})

    # ---------- 手机给屏幕留言（core/agent/msg_board.py） ----------

    async def _msg_device(self, request):
        from core.utils import device_lists
        device = await self._blocking(device_lists.by_secret, request.match_info["secret"])
        if not device:
            raise web.HTTPNotFound()
        return device

    async def handle_msg_page(self, request: web.Request):
        await self._msg_device(request)
        html = (STATIC_DIR / "msg.html").read_text(encoding="utf-8")
        return web.Response(text=html, content_type="text/html",
                            headers={**SECURITY_HEADERS, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    async def handle_msg_data(self, request: web.Request):
        from core.agent import msg_board
        device = await self._msg_device(request)
        name = (await self._blocking(self._device_names)).get(device, "") or "小麦"
        items = [{k: x.get(k) for k in ("id", "from", "text", "transcript", "audio", "seconds", "at", "seen")}
                 for x in await self._blocking(msg_board.items, device)][:20]
        return self._json({"ok": True, "device": name, "items": items})

    async def handle_msg_send(self, request: web.Request):
        """JSON {from, text}；或者正文是手机录的语音（Content-Type audio/* 或 video/*），?from= 写谁发的。"""
        from core.agent import msg_board
        device = await self._msg_device(request)
        ctype = request.headers.get("Content-Type", "")
        try:
            if ctype.startswith(("audio/", "video/", "application/octet-stream")):
                buf = bytearray()
                async for chunk in request.content.iter_chunked(65536):
                    buf.extend(chunk)
                    if len(buf) > msg_board.MAX_AUDIO_BYTES:
                        return self._error("语音太长了（最多一分钟）", 413)
                wav = await self._blocking(msg_board.to_wav, bytes(buf))
                transcript = ""
                asr = getattr(self.ws_server, "_asr", None)
                if callable(getattr(asr, "recognize_pcm", None)):
                    try:
                        pcm16 = await self._blocking(msg_board.to_wav, bytes(buf), 16000)
                        transcript = await self._blocking(asr.recognize_pcm, pcm16[44:])
                    except Exception:  # noqa: BLE001
                        transcript = ""
                item = await self._blocking(msg_board.add, device, request.query.get("from", ""), "", wav, transcript)
            else:
                b = await self._read_json(request)
                item = await self._blocking(msg_board.add, device, str(b.get("from") or ""), str(b.get("text") or ""))
        except msg_board.BoardError as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True, "id": item["id"]})

    async def handle_kiosk_msgboard(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import msg_board
        new = await self._blocking(msg_board.take_new, request.query.get("device") or "")
        return self._json({"ok": True, "new": new})

    async def handle_kiosk_msgboard_audio(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import msg_board
        mid = request.match_info["id"]
        if not any(x["id"] == mid for x in await self._blocking(msg_board.items, request.query.get("device") or "")):
            return self._error("没有这条", 404)
        try:
            return web.FileResponse(msg_board.audio_path(mid), headers={"Content-Type": "audio/wav"})
        except msg_board.BoardError as e:
            return self._error(str(e), 404)

    async def handle_kiosk_msgboard_seen(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import msg_board
        b = await self._read_json(request)
        return self._json({"ok": await self._blocking(msg_board.seen, str(b.get("device") or ""), str(b.get("id") or ""))})

    async def handle_lists_page(self, request: web.Request):
        html = (STATIC_DIR / "lists.html").read_text(encoding="utf-8")
        return web.Response(text=html, content_type="text/html",
                            headers={**SECURITY_HEADERS, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    async def handle_lists_data(self, request: web.Request):
        from core.utils import device_lists

        device = await self._blocking(device_lists.by_secret, request.match_info["secret"])
        if not device:
            return self._json({"ok": False, "error": "这个链接无效，在小麦的设置页重新扫码"})
        v = await self._blocking(device_lists.view, device)
        extra = await self._lists_extra(device, v["secret"])
        return self._json({"ok": True, "version": v["version"], "lists": v["lists"], "scopes": v["scopes"],
                           "devices": extra["devices"], "here": device, "here_name": extra["here_name"]})

    PHONE_LIST_OPS = ("add", "remove", "check", "clear_done", "edit", "create_list", "rename_list", "set_scope", "delete_list")

    async def handle_lists_data_change(self, request: web.Request):
        from core.agent import intercom
        from core.utils import device_lists

        device = await self._blocking(device_lists.by_secret, request.match_info["secret"])
        if not device:
            return self._json({"ok": False, "error": "这个链接无效，在小麦的设置页重新扫码"})
        b = await self._read_json(request)
        if b.get("op") not in self.PHONE_LIST_OPS:
            return self._json({"ok": False, "error": "不支持的操作"})
        who, _login = intercom.caller_of(request.headers)     # 经 Tailscale 打开的带着登录身份
        by = f"{who}的手机" if who else "手机"
        try:
            v = await self._blocking(lambda: device_lists.change(device, b["op"], b.get("name"), **self._list_change_args(b, by)))
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True, "version": v["version"], "lists": v["lists"], "scopes": v["scopes"]})

    async def handle_kiosk_voiceprint(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import local_voiceprint as lv

        # 全家共用（设计画布第 57 块）：列全家的人，devices 是在哪几台录的（后台起的名字）
        names = await self._blocking(self._device_names)
        people = await self._blocking(lv.people, request.query.get("device") or "")
        return self._json({"ok": True, "available": lv.available(),
                           "people": [{**p, "devices": [names.get(d) or "另一台" for d in p["devices"]]} for p in people]})

    async def handle_kiosk_voiceprint_enroll(self, request: web.Request):
        """?device=&name=&child=1，请求体是 16 kHz 16 位单声道 PCM（4～8 秒）：加一段这个人的声音。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import local_voiceprint as lv

        if not lv.available():
            return self._json({"ok": False, "error": "网关上还没有声纹模型（models/voiceprint/）"})
        pcm = await request.read()
        if len(pcm) > KIOSK_ASR_MAX_BYTES:
            return self._error("音频太长", 413)
        try:
            r = await self._blocking(lv.enroll, request.query.get("device") or "", request.query.get("name") or "",
                                     pcm, request.query.get("child") == "1")
        except (ValueError, RuntimeError) as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True, **r})

    async def handle_kiosk_voiceprint_remove(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import local_voiceprint as lv

        b = await self._read_json(request)
        try:
            await self._blocking(lv.remove, str(b.get("device") or ""), str(b.get("name") or ""))
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True})

    async def handle_kiosk_prefs(self, request: web.Request):
        """{"device", "kids": {"enabled", "age", "voice"}}：设备在设置页改的、网关要知道的偏好（儿童模式）。
        下一次连接生效（系统提示和童声在连接建立时定）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import device_prefs

        body = await self._read_json(request)
        device = str(body.get("device") or "")
        try:
            if "kids" in body:            # 孩子和学习（设计画布第 61 块）：限时、睡觉时间写成全家最新的
                kids = await self._blocking(family.from_device, device, body.get("kids") or {})
                if "translate" not in body:
                    return self._json({"ok": True, "kids": kids})
            if "translate" in body:
                await self._blocking(device_prefs.put_translate, device, body.get("translate") or {})
        except (ValueError, TypeError) as e:
            return self._error(str(e), 400)
        return self._json({"ok": True})

    async def handle_memory_history(self, request: web.Request):
        """?device=：这台设备最近的对话（家长在「记忆」页看孩子问了什么），每个模型最近 50 条。"""
        self._require_login(request)
        device = request.query.get("device") or ""
        if not device:
            return self._error("缺少 device", 400)
        return self._json({"ok": True, "models": await self._blocking(chat_history.history, device, 50)})

    async def handle_kiosk_today(self, request: web.Request):
        """?device=：设备首页用的今天：农历（含节气、节日）和住宅地址的天气（20 分钟缓存）。
        没设住宅地址时用后台「查天气」里的设备所在地；天气查不到时 weather 为 null、带 weather_error。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import device_homes, open_meteo

        device = request.query.get("device") or ""
        out = {"ok": True, "lunar": await self._blocking(_lunar_today), "weather": None,
               # 后台给这台设备起的名字（客厅、书房）：AirPlay 等对外显示的名字用它（设计画布第 49 块）
               "device_name": (await self._blocking(self._device_names)).get(device, "")}
        home = device_homes.get(device)
        if not home:
            merged = await self._blocking(self._merged)
            name = str(((merged.get("plugins") or {}).get("get_weather") or {}).get("home_location") or "").strip()
            if not name:
                out["weather_error"] = "还没设住宅地址"
                return self._json(out)
        key = json.dumps(home and [home["latitude"], home["longitude"]] or name, ensure_ascii=False)
        cache = await self._blocking(self._today_weather)
        hit = cache.get(key)
        if hit and time.time() - hit[0] < 1200:
            out["weather"] = hit[1]
            return self._json(out)
        try:
            out["weather"] = open_meteo.brief(*await open_meteo.fetch(home, None if home else name))
            cache[key] = (time.time(), out["weather"])
            # 拷一份再交给线程写：线程遍历缓存时，事件循环里别的设备的请求还会往里加（「遍历时字典变了」）
            self._today_seq += 1
            await self._blocking(self._save_today_weather, self._today_seq, {k: list(v) for k, v in cache.items()})
        except open_meteo.WeatherError as e:
            out["weather_error"] = str(e)
            # 天气服务都连不上：照旧给上一次查到的（12 小时内），标上是几分钟前的（设计画布第 56 块）
            if hit and time.time() - hit[0] < TODAY_STALE_MAX and not isinstance(e, open_meteo.PlaceNotFound):
                out["weather"] = dict(hit[1], stale_min=int((time.time() - hit[0]) // 60))
        return self._json(out)

    def _today_weather(self) -> dict:
        if self._today_cache is None:
            try:
                raw = json.loads((self.data_dir / ".today-weather.json").read_text(encoding="utf-8"))
                self._today_cache = {k: (float(v[0]), v[1]) for k, v in raw.items() if isinstance(v, list) and len(v) == 2}
            except (OSError, ValueError, TypeError):
                self._today_cache = {}
        return self._today_cache

    def _save_today_weather(self, seq: int = None, snapshot: dict = None):
        path = self.data_dir / ".today-weather.json"
        if snapshot is None:        # 在事件循环里直接调（测试）：现拷一份
            self._today_seq += 1
            seq, snapshot = self._today_seq, {k: list(v) for k, v in (self._today_cache or {}).items()}
        with self._today_lock:
            if seq < self._today_written:
                return              # 更新的一份已经写了：旧的不再盖上去
            self._today_written = seq
            self._write_today_weather(path, snapshot)

    def _write_today_weather(self, path, snapshot: dict):
        try:
            # 两台设备同时取首页天气时会同时存：临时文件名每次不同（以前固定的 .tmp 会撞）
            write_json(path, snapshot, ensure_ascii=False)
        except OSError as e:
            self.logger.bind(tag=TAG).warning(f"首页天气存不下来：{e}")

    async def handle_kiosk_weather(self, request: web.Request):
        """[xiaozhi-hub] ?device=&city=：设备天气详情页（设计画布第 47 块）。city 为空是这台设备的住宅地址（同 /kiosk/today），
        否则按地名查；?ll=纬度,经度&name= 按坐标查（世界时钟的城市）。20 分钟缓存；查不到时 ok:false 和原因。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.utils import device_homes, open_meteo

        city = (request.query.get("city") or "").strip()[:40]
        place, name = None, city
        ll = (request.query.get("ll") or "").split(",")
        if len(ll) == 2:
            try:
                lat, lon = float(ll[0]), float(ll[1])
            except ValueError:
                return self._error("ll 要是 纬度,经度", 400)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return self._error("ll 要是 纬度,经度", 400)
            place = {"latitude": round(lat, 2), "longitude": round(lon, 2), "name": (request.query.get("name") or "")[:20]}
        elif not city:
            place = device_homes.get(request.query.get("device") or "")
            if not place:
                merged = await self._blocking(self._merged)
                name = str(((merged.get("plugins") or {}).get("get_weather") or {}).get("home_location") or "").strip()
                if not name:
                    return self._json({"ok": False, "error": "还没设住宅地址"})
        key = ("detail", place["latitude"], place["longitude"]) if place else ("detail", name)
        hit = self._detail_cache.get(key)
        if hit and time.time() - hit[0] < 1200:
            return self._json({"ok": True, "weather": hit[1]})
        try:
            data = open_meteo.detail(*await open_meteo.fetch_detail(place, None if place else name))
        except open_meteo.WeatherError as e:
            if hit and not isinstance(e, open_meteo.PlaceNotFound):
                return self._json({"ok": True, "weather": dict(hit[1], stale_min=int((time.time() - hit[0]) // 60)),
                                   "error": str(e)})
            return self._json({"ok": False, "error": str(e)})
        self._detail_cache[key] = (time.time(), data)
        return self._json({"ok": True, "weather": data})

    async def handle_kiosk_study(self, request: web.Request):
        """[xiaozhi-hub] 学习陪伴（设计画布第 48 块）：?device=&gap=，multipart 里 1-4 张 photo（按时间先后）。
        交给后台选好的看图模型，回 {ok, result}；照片只在内存里，不保存。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import study

        images = []
        try:
            reader = await request.multipart()
            while len(images) < study.MAX_FRAMES:
                part = await reader.next()
                if part is None:
                    break
                if part.name != "photo":
                    continue
                data = b""
                while True:
                    chunk = await part.read_chunk(65536)
                    if not chunk:
                        break
                    data += chunk
                    if len(data) > photo_ask.MAX_BYTES:
                        return self._json({"ok": False, "error": "照片太大了"})
                images.append(data)
        except Exception:
            return self._json({"ok": False, "error": "上传的格式不对"})
        try:
            gap = min(10.0, max(0.0, float(request.query.get("gap") or 4)))
        except ValueError:
            gap = 4.0
        merged = await self._blocking(self._merged)
        try:
            result = await self._blocking(study.check, merged, images, gap, request.query.get("device") or None)
        except photo_ask.PhotoError as e:
            return self._json({"ok": False, "error": str(e)})
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True, "result": result})

    # ---------- 接入家里别的服务（core/integrations，设计画布第 38、39 块） ----------

    async def handle_kiosk_integrations(self, request: web.Request):
        """?device=&fresh=1：工作台和蓝牙灯要的数据；没接入或这台设备关着插件的不给（available 里是 false）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import kiosk

        merged = await self._blocking(self._merged)
        data = await kiosk.overview(merged, request.query.get("device") or "", request.query.get("fresh") == "1")
        return self._json({"ok": True, **data})

    async def handle_kiosk_hubnode(self, request: web.Request):
        """?device=：设备当智能中枢的蓝牙节点（设计画布第 73 块）要的连法：{host, port, token, node, name}。
        这台设备没接入智能中枢、或后台没填节点令牌时 ok 为 false，带一句为什么。令牌只给本机来的请求（经设备的隧道）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import common

        device = request.query.get("device") or ""
        merged = await self._blocking(self._merged)
        if not common.enabled_for(merged, device, "smart_hub"):
            return self._json({"ok": False, "error": "网关后台没给这台设备接入智能中枢"})
        s = common.settings(merged, "smart_hub")
        if not s.get("node_token"):
            return self._json({"ok": False, "error": "网关后台「外部服务 › 家里的系统 › 智能中枢 › 设置」里还没填节点令牌"})
        name = (await self._blocking(self._device_names)).get(device, "") or "ThinkSmart"
        tail = re.sub(r"[^0-9a-f]", "", device.lower())[-4:] or "0000"
        return self._json({"ok": True, "host": str(s.get("node_host") or "").strip() or _lan_ip(), "port": int(s.get("node_port") or 7766),
                           "token": s["node_token"], "node": f"thinksmart-{tail}", "name": name})

    async def handle_kiosk_plugin(self, request: web.Request):
        """{"device", "name", "on"}：设备设置里「接入的服务」的开关（设计画布第 40 块），只改这台设备、只能改四个接入。
        拨到和全局一样就记成跟着全局。返回四个接入在这台设备上的状态。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import common
        from core.utils import device_settings

        body = await self._read_json(request)
        device, name = str(body.get("device") or ""), str(body.get("name") or "")
        if not device or name not in common.PLUGINS or not isinstance(body.get("on"), bool):
            return self._error("参数不对", 400)
        merged = await self._blocking(self._merged)
        on = body["on"]
        state = None if on == (name in device_settings.global_plugins(merged)) else ("on" if on else "off")
        try:
            await self._blocking(device_settings.put, device, {"plugin": {"name": name, "state": state}}, merged)
        except ValueError as e:
            return self._error(str(e), 400)
        self.logger.bind(tag=TAG).info(f"设备 {device} 在屏上把 {name} {'打开' if on else '关掉'}了")
        return self._json({"ok": True, "plugins": common.plugin_states(merged, device)})

    async def handle_kiosk_repo(self, request: web.Request):
        """{"device", "op", "id", "on"}：工作台「仓库同步」里点的同步任务操作（设计画布第 75 块）：
        run 立即同步、pause / resume / stop 在跑的那次、schedule 定时开关。回操作后的仓库同步概览。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import common, repos

        body = await self._read_json(request)
        merged = await self._blocking(self._merged)
        if not (common.ready(merged, "repo_status") and common.enabled_for(merged, str(body.get("device") or ""), "repo_status")):
            return self._error("仓库同步没接入", 400)
        s = common.settings(merged, "repo_status")
        try:
            await repos.act(s, str(body.get("op") or ""), str(body.get("id") or ""), body.get("on"))
            data = await repos.summary(s, fresh=True)
        except common.IntegrationError as e:
            return self._error(str(e), 502)
        return self._json({"ok": True, "repo_status": data})

    async def handle_kiosk_smarthub(self, request: web.Request):
        """{"device", "id", "action", "value"}：设备屏幕上点的灯 -> 动作后的这个设备。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import common, smarthub

        body = await self._read_json(request)
        merged = await self._blocking(self._merged)
        if not (common.ready(merged, "smart_hub") and common.enabled_for(merged, str(body.get("device") or ""), "smart_hub")):
            return self._error("智能中枢没接入", 400)
        try:
            dev = await smarthub.act(common.settings(merged, "smart_hub"), str(body.get("id") or ""),
                                     str(body.get("action") or ""), body.get("value"))
        except common.IntegrationError as e:
            return self._error(str(e), 502)
        return self._json({"ok": True, "device": dev})

    async def _hass_settings(self, device: str):
        from core.integrations import common

        merged = await self._blocking(self._merged)
        if not (common.ready(merged, "home_assistant") and common.enabled_for(merged, device, "home_assistant")):
            return None
        return common.settings(merged, "home_assistant")

    def start_door_watch(self):
        """register_admin_routes 在服务起来时排上：一直连着 Home Assistant 听门铃。"""
        return self.door.run()

    async def handle_kiosk_door_wait(self, request: web.Request):
        """?device=：长轮询，最多 25 秒；有门口来人就马上回 {"events": [...]}。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        device = str(request.query.get("device") or "")
        if not device:
            return self._error("哪台设备？", 400)
        return self._json({"ok": True, "events": await self.door.wait(device)})

    async def handle_kiosk_door(self, request: web.Request):
        """?device=：「看看门口」之前问一下有没有门口摄像头、能不能用。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import doorbell

        s = await self._hass_settings(request.query.get("device") or "")
        if s is None:
            return self._json({"ok": True, "available": False})
        d = doorbell.door_settings({"plugins": {"home_assistant": s}})
        return self._json({"ok": True, "available": True, "camera": bool(d["camera"]), "triggers": len(d["triggers"]),
                           "night": d["night"], "watching": self.door.state})

    async def handle_kiosk_hass_camera(self, request: web.Request):
        """?device=：门口摄像头的一张快照（JPEG），设备每秒来拿一次。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import common

        s = await self._hass_settings(request.query.get("device") or "")
        if s is None:
            return self._error("这台没开 Home Assistant", 404)
        try:
            body = await self.door.snapshot({"plugins": {"home_assistant": s}})
        except common.IntegrationError as e:
            return self._error(str(e), 502)
        return web.Response(body=body, content_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def handle_kiosk_hass(self, request: web.Request):
        """?device=…&fresh=1：家居里 Home Assistant 那一页要的（区域、每块、场景）；没接入 available=false。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import common, hass

        s = await self._hass_settings(request.query.get("device") or "")
        if s is None:
            return self._json({"ok": True, "available": False})
        try:
            view = await hass.overview(s, fresh=request.query.get("fresh") == "1")
        except common.IntegrationError as e:
            return self._json({"ok": True, "available": True, "error": f"{e}（{s['base_url']}）"})
        return self._json({"ok": True, "available": True, **view})

    async def handle_kiosk_hass_control(self, request: web.Request):
        """{"device", "entity", "op", "value"} -> 改完的那一块。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import common, hass

        body = await self._read_json(request)
        s = await self._hass_settings(str(body.get("device") or ""))
        if s is None:
            return self._error("Home Assistant 没接入", 400)
        try:
            view = await hass.overview(s)
            card = await hass.act(s, view, str(body.get("entity") or ""), str(body.get("op") or ""), body.get("value"))
        except common.IntegrationError as e:
            return self._error(str(e), 502)
        return self._json({"ok": True, "card": card})

    async def handle_kiosk_deskhub(self, request: web.Request):
        """{"device", "op": "switch" | "todo_done", "id"}：经 Mac 上的 DeskHub 执行，等它的结果（最多 12 秒）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.integrations import common, deskhub

        body = await self._read_json(request)
        merged = await self._blocking(self._merged)
        if not (common.ready(merged, "desk_hub") and common.enabled_for(merged, str(body.get("device") or ""), "desk_hub")):
            return self._error("DeskHub 没接入", 400)
        out = await deskhub.hub.command(str(body.get("op") or ""), str(body.get("id") or ""))
        return self._json({"ok": True, **out, "desk": deskhub.hub.view()})

    def _deskhub_auth(self, request: web.Request):
        """Mac 来的请求：Authorization: Bearer <连接口令>。不对时返回错误响应。"""
        from core.integrations import common, deskhub

        ip = request.remote or ""
        if deskhub.hub.locked(ip):
            return self._error("口令错太多次，5 分钟后再试", 429)
        token = common.settings(self.config, "desk_hub")["token"]
        if not token:
            return self._error("网关后台还没设 DeskHub 的连接口令", 403)
        if not deskhub.hub.check(request.headers.get("Authorization", ""), token, ip):
            return self._error("口令不对", 401)
        return None

    async def handle_deskhub_push(self, request: web.Request):
        from core.integrations import deskhub

        bad = self._deskhub_auth(request)
        if bad:
            return bad
        if request.content_length and request.content_length > 64 * 1024:
            return self._error("太大了", 413)
        body = await self._read_json(request)
        if not isinstance(body.get("messages"), list) or len(body["messages"]) > 200:
            return self._error("messages 要是列表", 400)
        first = deskhub.hub.state is None or not deskhub.hub.online()
        deskhub.hub.push(body)
        if first:
            self.logger.bind(tag=TAG).info(f"DeskHub 连上了：{deskhub.hub.state['name']}（{request.remote}）")
        return self._json({"ok": True})

    async def handle_deskhub_wait(self, request: web.Request):
        from core.integrations import deskhub

        bad = self._deskhub_auth(request)
        if bad:
            return bad
        return self._json({"ok": True, "commands": await deskhub.hub.wait()})

    async def handle_deskhub_result(self, request: web.Request):
        from core.integrations import deskhub

        bad = self._deskhub_auth(request)
        if bad:
            return bad
        deskhub.hub.result(await self._read_json(request))
        return self._json({"ok": True})

    # ---------- 拍照问答（core/agent/photo_ask.py） ----------

    def _photo_url(self, token: str) -> str:
        """手机要打开的地址：网关的局域网 IP + HTTP 端口（可用 server.photo_base_url 改）。"""
        from core.utils.util import get_local_ip

        server = self.config.get("server") or {}
        base = str(server.get("photo_base_url") or "").rstrip("/")
        if not base:
            base = f"http://{get_local_ip()}:{int(server.get('http_port') or 8003)}"
        return f"{base}/photo/{token}"

    async def handle_kiosk_photo_start(self, request: web.Request):
        """{"device", "question"}：开一个拍照问答，返回一次性上传地址（给屏幕上的二维码）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        try:
            s = await self._blocking(photo_ask.start, str(body.get("device") or ""), body.get("question"),
                                     str(body.get("purpose") or "ask"))
        except ValueError as e:
            return self._error(str(e), 400)
        merged = await self._blocking(self._merged)
        vision = photo_ask.vision_settings(merged)
        return self._json({"ok": True, **s, "url": self._photo_url(s["token"]), "vision_ready": vision["ready"],
                           "avatar_ready": bool(photo_ask.dashscope_key(merged)),
                           "styles": [{"id": k, "name": v} for k, v in photo_ask.AVATAR_STYLES.items()]})

    async def handle_kiosk_photo(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        v = photo_ask.view(request.match_info["token"])
        return self._json({"ok": True, **v}) if v else self._error("没有这个拍照问答", 404)

    async def handle_kiosk_photo_image(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        path = photo_ask.photo_path(request.match_info["token"])
        if not path or not os.path.isfile(path):
            return self._error("还没有照片", 404)
        return web.FileResponse(path, headers={"Content-Type": "image/jpeg", "Cache-Control": "no-store"})

    async def handle_kiosk_photo_cancel(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        return self._json({"ok": True, "cancelled": photo_ask.cancel(request.match_info["token"])})

    async def handle_kiosk_avatar_generate(self, request: web.Request):
        """{"style"}：把收到的照片画成这个画风的卡通形象（后台跑，设备轮询 /kiosk/photo/<令牌>）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        token = request.match_info["token"]
        try:
            photo_ask.begin_avatar(token, int(body.get("style") or 0))
        except (ValueError, TypeError) as e:
            return self._json({"ok": False, "error": str(e)})
        except LookupError as e:
            return self._error(str(e), 404)
        merged = await self._blocking(self._merged)
        asyncio.get_running_loop().run_in_executor(None, photo_ask.generate_avatar, token, int(body["style"]), merged)
        return self._json({"ok": True})

    async def handle_kiosk_avatar_image(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        try:
            pose = int(request.query.get("pose", 0))   # 「原图」形象的第几张：0 待机、1 在听、2 在想、3 在说
        except ValueError:
            return self._error("pose 要是数字", 400)
        path = photo_ask.avatar_path(request.match_info["token"], pose)
        if not path or not os.path.isfile(path):
            return self._error("还没画好", 404)
        return web.FileResponse(path, headers={"Content-Type": "application/octet-stream", "Cache-Control": "no-store"})

    async def handle_kiosk_album_image(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        try:
            index = int(request.match_info["index"])
        except ValueError:
            return self._error("index 要是数字", 400)
        path = photo_ask.album_path(request.match_info["token"], index)
        if not path or not os.path.isfile(path):
            return self._error("没有这张", 404)
        return web.FileResponse(path, headers={"Content-Type": "image/jpeg", "Cache-Control": "no-store"})

    # ---------- 就近唤醒（core/agent/wake_arbiter.py，设计画布第 55 块） ----------

    async def handle_kiosk_wake_claim(self, request: web.Request):
        """[xiaozhi-hub] {"device", "score"}：听到唤醒词了，该不该我回答？关着时一律 win。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import wake_arbiter

        body = await self._read_json(request)
        device = str(body.get("device") or "")
        try:
            score = float(body.get("score"))
        except (TypeError, ValueError):
            score = -100.0
        cfg = await self._blocking(wake_arbiter.load)
        if not cfg["enabled"] or not device:
            return self._json({"ok": True, "win": True})
        r = await self.wake_arbiter.claim(device, score, cfg["window"])
        if not r["win"]:
            names = await self._blocking(self._device_names)
            r["winner_name"] = names.get(r.get("winner") or "", "")
            self.logger.bind(tag=TAG).info(f"就近唤醒：{device}（{score:.0f} dB）让给 {r['winner_name'] or r.get('winner')}")
        return self._json({"ok": True, **r})

    async def handle_wake_arbiter(self, request: web.Request):
        self._require_login(request)
        from core.agent import wake_arbiter

        names = await self._blocking(self._device_names)
        hist = [{"t": h["t"], "winner": names.get(h["winner"] or "", h["winner"]),
                 "claims": [{"name": names.get(d, d), "score": round(s), "win": d == h["winner"]}
                            for d, s in sorted(h["claims"].items(), key=lambda kv: -kv[1])]}
                for h in list(self.wake_arbiter.history)[:8]]
        return self._json({"ok": True, **(await self._blocking(wake_arbiter.load)), "windows": list(wake_arbiter.WINDOWS),
                           "history": hist})

    async def handle_wake_arbiter_save(self, request: web.Request):
        self._require_login(request)
        from core.agent import wake_arbiter

        body = await self._read_json(request)
        d = await self._blocking(wake_arbiter.save, body.get("enabled"), body.get("window"))
        return self._json({"ok": True, **d})

    # ---------- 认人打招呼（core/agent/greetings.py，设计画布第 57 块） ----------

    def _greet_wav(self, text: str):
        """念的那句的 WAV（合成过的记住；换了语音合成就重新合成）。合成不了返回 None。"""
        key = (str((self.config.get("selected_module") or {}).get("TTS") or ""), text)
        wav = self._greet_wavs.get(key)
        if wav is None:
            try:
                pcm = self._synthesize(text)
            except Exception as e:  # noqa: BLE001
                self.logger.bind(tag=TAG).warning(f"打招呼合成失败（{text}）：{e}")
                return None
            if not pcm:
                return None
            wav = _wav(pcm, KIOSK_TTS_RATE)
            if len(self._greet_wavs) > 64:
                self._greet_wavs.clear()
            self._greet_wavs[key] = wav
        return wav

    def _greet_prewarm(self):
        """改完说法以后把全家要用的每一句先合成好：喊的时候就不用等合成。"""
        from core.agent import greetings
        from core.utils import local_voiceprint as lv

        cfg = greetings.load()
        if not cfg["enabled"]:
            return
        for text in greetings.all_lines(cfg, lv.people()):
            self._greet_wav(text)

    async def handle_kiosk_wake_greet(self, request: web.Request):
        """?device=，请求体是唤醒词那几秒的 16 kHz 16 位单声道 PCM：认出是家里的谁，回要念的那句和它的 WAV（base64）。
        没认出、没把握、关着时 text 为空，设备照旧只「叮」。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        import base64
        from core.agent import greetings
        from core.utils import local_voiceprint as lv

        device = request.query.get("device") or ""
        pcm = await request.read()
        if len(pcm) > KIOSK_ASR_MAX_BYTES:
            return self._error("音频太长", 413)
        cfg = await self._blocking(greetings.load)
        if not cfg["enabled"] or not lv.available():
            return self._json({"ok": True, "text": ""})
        try:
            ranked = await self._blocking(lambda: lv.rank(greetings.speech_part(lv.pcm16_to_float(pcm)), 0.5))
        except Exception as e:  # noqa: BLE001
            self.logger.bind(tag=TAG).warning(f"打招呼认人失败：{e}")
            return self._json({"ok": True, "text": ""})
        if not ranked:
            return self._json({"ok": True, "text": ""})
        g = greetings.decide(device, ranked, cfg)
        out = {"ok": True, "id": g["id"], "speaker": g["speaker"], "child": g["child"], "score": g["score"], "text": g["text"]}
        if g["text"]:
            wav = await self._blocking(self._greet_wav, g["text"])
            if wav is None:
                out["text"] = ""
                g["text"], g["why"] = "", "合成不了"
            else:
                out["wav"] = base64.b64encode(wav).decode()
        self.logger.bind(tag=TAG).info(f"认人打招呼：{g['best']} {g['score']}（第二 {g['second']}）→ {g['text'] or g['why']}")
        return self._json(out)

    async def handle_greetings(self, request: web.Request):
        self._require_login(request)
        from core.agent import greetings
        from core.utils import local_voiceprint as lv

        names = await self._blocking(self._device_names)
        hist = [{**{k: e[k] for k in ("t", "speaker", "best", "score", "second", "text", "said", "why")},
                 "device": names.get(e["device"], e["device"])} for e in list(greetings.history)[:8]]
        people = [{**p, "devices": [names.get(d, d) for d in p["devices"]]} for p in await self._blocking(lv.people)]
        return self._json({"ok": True, **(await self._blocking(greetings.load)), "voices": people,
                           "available": lv.available(), "history": hist,
                           "levels": greetings.LEVELS, "margin": greetings.MARGIN})

    async def handle_greetings_save(self, request: web.Request):
        self._require_login(request)
        from core.agent import greetings

        body = await self._read_json(request)
        await self._blocking(greetings.save, body)
        asyncio.get_running_loop().run_in_executor(None, self._greet_prewarm)
        return await self.handle_greetings(request)

    async def handle_greetings_preview(self, request: web.Request):
        """{"text"}：试听（用网关现在的语音合成）。"""
        self._require_login(request)
        body = await self._read_json(request)
        text = str(body.get("text") or "").strip()[:60]
        if not text:
            return self._error("没有要念的话", 400)
        wav = await self._blocking(self._greet_wav, text)
        if wav is None:
            return self._error("合成失败，请检查语音合成服务能否访问", 502)
        return web.Response(body=wav, content_type="audio/wav", headers=SECURITY_HEADERS)

    async def handle_greetings_forget_voice(self, request: web.Request):
        """{"name"}：删掉这个人的声音（全家所有设备）。"""
        self._require_login(request)
        from core.utils import local_voiceprint as lv

        body = await self._read_json(request)
        try:
            await self._blocking(lv.remove, "", str(body.get("name") or ""))
        except ValueError as e:
            return self._error(str(e), 400)
        return await self.handle_greetings(request)

    # ---------- 外部服务（core/agent/services.py，设计画布第 56 块） ----------

    async def _services_view(self) -> dict:
        from core.agent import services

        merged = await self._blocking(self._merged)
        sel = merged.get("selected_module") or {}
        return {"ok": True, **(await self._blocking(services.view, merged)),
                "home": {"plugins": pages.home_plugins(merged), "devices": self._device_plugins(merged),
                         "intent": pages.describe_intent(merged)["mode"]},
                "ai": {"llm": llm_router.model_label(sel.get("LLM") or ""), "asr": pages.asr_display(merged) if sel.get("ASR") else "",
                       "tts": pages.tts_display(merged) if sel.get("TTS") else ""}}

    async def handle_services(self, request: web.Request):
        self._require_login(request)
        return self._json(await self._services_view())

    async def handle_services_save(self, request: web.Request):
        self._require_login(request)
        from core.agent import services

        body = await self._read_json(request)
        if body.get("op") == "home":                    # 家里的系统的总开关（设计画布第 63 块）：改的是意图识别的插件列表
            merged = await self._blocking(self._merged)
            try:
                changed = await self._blocking(pages.save_home_plugin, str(body.get("name") or ""), bool(body.get("on")),
                                               merged, self.config_path)
            except (ValueError, KeyError) as e:
                return self._error(str(e) or "配置里没有「用插件」", 400)
            if changed:
                merged = await self._blocking(self._merged)
                if (merged.get("selected_module") or {}).get("Intent") == pages.intent_entry_name(merged, "function_call"):
                    await self._apply("Intent")
            return self._json(await self._services_view())
        try:
            await self._blocking(services.apply, body)
        except services.ServicesError as e:
            return self._error(str(e), 400)
        return self._json(await self._services_view())

    async def handle_services_test(self, request: web.Request):
        """{"group", "id"} 测一个；{"all": true} 全部；{"group": "radio", "all": true} 测这一类。"""
        self._require_login(request)
        from core.agent import services

        body = await self._read_json(request)
        merged = await self._blocking(self._merged)
        try:
            if body.get("all"):
                await services.run_all(merged, body.get("group") or None)
            else:
                await services.run_test(str(body.get("group") or ""), str(body.get("id") or ""), merged)
        except services.ServicesError as e:
            return self._error(str(e), 400)
        return self._json(await self._services_view())

    async def handle_kiosk_radio(self, request: web.Request):
        """设备上能放的电台（预设里没关掉的 + 自己加的）：[{"id", "name", "url"}]。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent import services

        return self._json({"ok": True, "stations": await self._blocking(services.radio_list)})

    # ---------- 媒体（core/agent/media.py，设计画布第 58、60 块） ----------

    def _media_access(self, request: web.Request):
        """/admin/... 要登录；/kiosk/... 只认本机（设备经隧道来）。"""
        if request.path.startswith("/kiosk/"):
            if not self._from_this_machine(request):
                raise web.HTTPForbidden(text='{"ok": false, "error": "仅限本机"}', content_type="application/json")
        else:
            self._require_login(request)

    @staticmethod
    def _media_who(request: web.Request, device: str = None) -> tuple:
        """(谁, 是不是孩子)：这台设备这一轮认出的说话人（名字带「（孩子）」就是孩子）；认不出按设备记进度。
        设备开着儿童模式时 kids=1，也只给儿童区。"""
        device = str(request.query.get("device") or "") if device is None else device
        speaker = ""
        for conn in connections.all_connections():
            if device and str(getattr(conn, "device_id", "") or "") == device:
                speaker = str(getattr(conn, "turn_speaker", "") or "")
                break
        child = speaker.endswith("（孩子）")
        name = speaker[:-4] if child else speaker
        return (name or (f"设备:{device}" if device else "")), (child or request.query.get("kids") == "1")

    async def handle_media(self, request: web.Request):
        self._require_login(request)
        v = await self._blocking(media.view)
        names = await self._blocking(self._device_names)
        for s in v["sections"]:             # 进度里的「设备:<id>」换成设备的名字
            for p in s["progress"]:
                if p["who"].startswith("设备:"):
                    p["who"] = names.get(p["who"][3:]) or "这台设备"
        return self._json({"ok": True, **v})

    async def handle_media_save(self, request: web.Request):
        """{"op": "navidrome"|"jellyfin", "url", "user", "password"(空=不改), "api_key"?} / {"op": "toggle", "source", "on"} /
        {"op": "ref", "section", "ref", "on"} / {"op": "section", "id", "name"?, "kid"?, "play"?} / add_section / delete_section。
        密码只用来换 token，不存、不记日志。"""
        self._require_login(request)
        body = await self._read_json(request)
        try:
            await media.apply_async(body)
        except media.MediaError as e:
            return self._error(str(e), 400)
        if body.get("op") in ("navidrome", *media.SERVERS) and str(body.get("url") or "").strip():
            src = media.navidrome() if body["op"] == "navidrome" else media.jellyfin(which=body["op"])
            if src:
                try:
                    await src.ping()
                except media.MediaError:
                    pass                         # 状态记下了，页面上显示
        return await self.handle_media(request)

    async def handle_media_test(self, request: web.Request):
        """{"source": "navidrome"|"jellyfin"|"emby"|"fnvideos"|"local", "url", "user", "password", "api_key"}：没保存的也能测（空的用存下的）。"""
        self._require_login(request)
        body = await self._read_json(request)
        which = body.get("source") or "navidrome"
        try:
            if which == "local":
                return self._json({"ok": True, **(await media.Local().ping())})
            if which == "smb":       # SMB 共享（来自 fubin0478/thinksmart-view）：没填密码时用存下的
                saved = media.load()["smb"]
                sub = {"url": str(body.get("url") or saved["url"]), "user": str(body.get("user") if body.get("user") is not None else saved["user"]),
                       "password": str(body.get("password") or saved["password"]), "name": str(body.get("name") or saved["name"])}
                if not sub["url"]:
                    return self._error("先填地址，比如 smb://NAS/music", 400)
                return self._json({"ok": True, **(await media.Smb(sub).ping())})
            if which in media.SERVERS:
                cls = media.SERVERS[which]
                url = media._norm_url(body.get("url"), strip=("/emby",)) if body.get("url") else ""
                password, key = str(body.get("password") or ""), str(body.get("api_key") or "").strip()
                saved = media.jellyfin(which=which)
                if key and url:
                    src = cls(url, "", key, "xiaozhi-test")
                    await src.find_user(str(body.get("user") or ""))
                elif password and url:
                    token, uid = await cls.login(url, str(body.get("user") or ""), password, "xiaozhi-test")
                    src = cls(url, uid, token, "xiaozhi-test")
                elif saved:
                    src = saved
                else:
                    return self._error("先填地址、用户名和密码（或 API Key）", 400)
                return self._json({"ok": True, **(await src.ping())})
            src = media.navidrome(password=str(body.get("password") or ""),
                                  url=body.get("url") if body.get("url") is not None else None,
                                  user=body.get("user") if body.get("user") is not None else None)
            if not src:
                return self._error("先填地址、用户名和密码", 400)
            return self._json({"ok": True, **(await src.ping())})
        except media.MediaError as e:
            return self._json({"ok": False, "error": str(e)})

    async def handle_media_browse(self, request: web.Request):
        """?src=n|j|l&type=albums|playlists|folders|search|random|folder|playlist|album|artist|item&id=&q=&offset="""
        self._require_login(request)
        q = request.query
        what = q.get("type") or "albums"
        try:
            if what in ("folder", "playlist", "album", "artist", "item"):
                key, rid = media.split_id(q.get("id"))
                return self._json({"ok": True, **(await media.get(key).open(what, rid))})
            src = media.get(q.get("src") or "n")
            if what == "albums":
                return self._json({"ok": True, "items": await src.albums(int(q.get("offset") or 0)), "songs": []})
            if what == "playlists":
                return self._json({"ok": True, "items": await src.playlists(), "songs": []})
            if what == "folders":
                return self._json({"ok": True, "items": await src.folders(), "songs": []})
            if what == "random":
                return self._json({"ok": True, "items": [], "songs": await src.random(30)})
            if what == "search":
                word = str(q.get("q") or "").strip()[:40]
                r = await src.search(word, 30)
                if not r["songs"] and word:              # 中文名字只认开头：再模糊比一遍
                    idx = await media._cached_index(src)
                    hits = sorted(((media.score(word, s["title"]), s) for s in idx), key=lambda x: -x[0])
                    r["songs"] = [s for sc, s in hits if sc >= 0.6][:30]
                return self._json({"ok": True, "items": r["albums"] + r["artists"], "songs": r["songs"]})
            return self._error("不认识的类型", 400)
        except media.MediaError as e:
            return self._error(str(e), 400)
        except ValueError:
            return self._error("参数不对", 400)

    async def handle_media_stream(self, request: web.Request):
        """放一个（设备 /kiosk/media/stream/<id>，后台试听 /admin/api/media/stream/<id>）：转发 Range，能拖、能接着放；
        视频要转码时 ?t=秒 从那里开始。"""
        self._media_access(request)
        try:
            key, rid = media.split_id(request.match_info["id"])
            return await media.get(key).stream(request, rid)
        except media.MediaError as e:
            return self._error(str(e), 404)
        except (ConnectionResetError, asyncio.CancelledError):
            raise
        except Exception as e:  # noqa: BLE001  设备那头断了、上游断了：不带地址记一行
            self.logger.bind(tag=TAG).info(f"放的时候断了：{type(e).__name__}")
            raise web.HTTPBadGateway()

    async def handle_media_cover(self, request: web.Request):
        self._media_access(request)
        try:
            size = max(60, min(800, int(request.query.get("size") or 300)))
            key, rid = media.split_id(request.match_info["id"])
            return await media.get(key).cover(request, rid, size)
        except media.MediaError as e:
            return self._error(str(e), 404)
        except ValueError:
            return self._error("参数不对", 400)

    async def handle_kiosk_vision(self, request: web.Request):
        """{prompt, images: [base64 JPEG/PNG], max_tokens}：交给后台选好的看图模型（AI 讲题看作业用）。只给本机。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        import base64
        body = await self._read_json(request)
        try:
            images = [base64.b64decode(str(x).split(",", 1)[-1]) for x in (body.get("images") or [])[:4]]
        except ValueError:
            return self._error("图片不对", 400)
        if not images:
            return self._error("没有图片", 400)
        merged = await self._blocking(self._merged)
        try:
            text = await self._blocking(photo_ask.ask_vision_images, merged, str(body.get("prompt") or "")[:8000], images,
                                        None, "tutor", int(body.get("max_tokens") or 1200))
        except photo_ask.PhotoError as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True, "text": text})

    async def _tutor_forward(self, request: web.Request, path: str, headers: dict):
        """转给网关上的讲题服务（core/agent/tutor_host.py 按需启动），请求和回答都边收边转。"""
        from aiohttp import ClientSession, ClientTimeout
        from core.agent import tutor_host
        if not await tutor_host.ensure(self._photo_url("x").rsplit("/photo/", 1)[0] + "/tutor/"):
            return self._error("讲题服务没起来（看网关 data/tutor/tutor.log）", 502)
        drop = {"host", "connection", "keep-alive", "transfer-encoding", "content-length", "cookie", "authorization", "origin",
                "referer", "x-forwarded-for", "forwarded", "upgrade", "te"}
        fwd = {k: v for k, v in request.headers.items() if k.lower() not in drop}
        fwd.update({k: v for k, v in headers.items() if v})
        body = None
        if request.can_read_body:       # 不用 request.read()：它有 1 MB 的上限，作业照片比这大
            buf = bytearray()
            async for chunk in request.content.iter_chunked(65536):
                buf.extend(chunk)
                if len(buf) > 12 * 1024 * 1024:
                    return self._error("太大了", 413)
            body = bytes(buf)
        url = tutor_host.url() + path + (("?" + request.query_string) if request.query_string else "")
        sess = getattr(self, "_tutor_sess", None)
        if sess is None or sess.closed:
            sess = self._tutor_sess = ClientSession(auto_decompress=False, timeout=ClientTimeout(total=None, connect=5))
        try:
            up = await sess.request(request.method, url, headers=fwd, data=body, allow_redirects=False)
        except Exception as e:  # noqa: BLE001
            return self._error(f"连不上讲题服务：{type(e).__name__}", 502)
        out = web.StreamResponse(status=up.status, reason=up.reason)
        for k, v in up.headers.items():
            if k.lower() not in {"connection", "keep-alive", "transfer-encoding", "content-length", "x-frame-options",
                                 "content-security-policy", "set-cookie"}:
                out.headers.add(k, v)
        try:
            await out.prepare(request)
            async for chunk in up.content.iter_any():
                tutor_host.touch()
                await out.write(chunk)
            await out.write_eof()
        except (ConnectionResetError, RuntimeError):
            pass
        finally:
            up.release()
        return out

    async def handle_kiosk_tutor(self, request: web.Request):
        """设备「AI 讲题」页（设备本机小代理 127.0.0.1:8093 → 隧道 → 这里）。只给经隧道来的设备。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        return await self._tutor_forward(request, "/" + request.match_info.get("tail", ""), {})

    async def handle_tutor_phone_redirect(self, request: web.Request):
        raise web.HTTPFound("/tutor/" + (("?" + request.query_string) if request.query_string else ""))

    TUTOR_PHONE = {"": "/api/tutor/mobile_asset/mobile.html", "manifest.json": "/api/tutor/mobile_asset/manifest.json",
                   "favicon.svg": "/api/tutor/mobile_asset/favicon.svg", "apple-touch-icon.png": "/api/tutor/mobile_asset/apple-touch-icon.png",
                   "api/mobile/state": "/api/tutor/mobile/state", "api/mobile/page.jpg": "/api/tutor/mobile/page.jpg"}

    async def handle_tutor_phone(self, request: web.Request):
        """家人手机扫讲题页的二维码打开的页面（局域网）：只放这几条，和上游的对讲服务一样（X-TS-Internal 由这里加）。"""
        tail = request.match_info.get("tail", "")
        if request.method == "GET" and tail in self.TUTOR_PHONE:
            path = self.TUTOR_PHONE[tail]
        elif request.method == "POST" and tail == "api/mobile/upload" and request.headers.get("X-Tutor-Mobile") == "1":
            path = "/api/tutor/mobile/upload"
        else:
            raise web.HTTPNotFound()
        host = request.headers.get("Host", "")
        return await self._tutor_forward(request, path, {"X-TS-Internal": "1", "X-Tutor-Entry-Base": f"http://{host}" if host else ""})

    async def handle_media_qq(self, request: web.Request):
        """QQ 音乐登录（来自 fubin0478/thinksmart-view）：{action: qr|check|logout, qrsig}。"""
        self._require_login(request)
        body = await self._read_json(request)
        qm = media.qq_module()
        act = body.get("action")
        if act == "qr":
            return self._json(await self._blocking(qm.qq_qr_create, "qq"))
        if act == "check":
            r = await self._blocking(qm.qq_qr_check, str(body.get("qrsig") or ""), "qq")
            if r.get("ok") and r.get("code") == 0:
                await self._blocking(media.apply, {"op": "toggle", "source": "qq", "on": True})
            return self._json(r)
        if act == "logout":
            return self._json(await self._blocking(qm.qq_logout))
        if act == "status":
            cfg = await self._blocking(qm.load_config)
            return self._json({"ok": True, "nickname": cfg.get("nickname") or "", "uin": str(cfg.get("uin") or ""),
                               "health": await self._blocking(qm.login_health)})
        return self._error("不认识的操作", 400)

    async def handle_media_lyrics(self, request: web.Request):
        """歌词 [{time 秒, text}]：Navidrome 的 OpenSubsonic 歌词、本机和 SMB 的同名 .lrc 或歌曲里带的（来自 fubin0478/thinksmart-view）。"""
        self._media_access(request)
        try:
            key, rid = media.split_id(request.match_info["id"])
            lines = await media.get(key).lyrics(rid)
        except media.MediaError:
            lines = []
        return self._json({"ok": True, "lines": lines[:400]})

    async def handle_media_upload(self, request: web.Request):
        """?dir=<l. 开头的文件夹 id>&name=<文件名>，请求体就是文件（不走 multipart，边收边写，最大 2 GB）。"""
        self._require_login(request)
        try:
            dest = media.Local().save_upload_path(request.query.get("dir", "l.").split(".", 1)[-1], request.query.get("name"))
        except media.MediaError as e:
            return self._error(str(e), 400)
        tmp = dest.with_name("." + dest.name + ".part")
        size = 0
        try:
            with open(tmp, "wb") as f:
                async for chunk in request.content.iter_chunked(256 * 1024):
                    size += len(chunk)
                    if size > media.MAX_UPLOAD:
                        raise media.MediaError("文件太大（最多 2 GB）")
                    await self._blocking(f.write, chunk)
            if not size:
                raise media.MediaError("文件是空的")
            os.replace(tmp, dest)
        except media.MediaError as e:
            tmp.unlink(missing_ok=True)
            return self._error(str(e), 400)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        media._index.pop("l", None)
        media._members.clear()
        return self._json({"ok": True, "name": dest.name, "size": size})

    async def handle_media_local(self, request: web.Request):
        """本机 music 文件夹：{"op": "mkdir", "dir", "name"} / {"op": "delete", "id"}。"""
        self._require_login(request)
        body = await self._read_json(request)
        lo = media.Local()
        try:
            if body.get("op") == "mkdir":
                lo.root.mkdir(parents=True, exist_ok=True)
                item = await self._blocking(lo.mkdir, str(body.get("dir") or "l.").split(".", 1)[-1], body.get("name"))
                return self._json({"ok": True, "item": item})
            if body.get("op") == "delete":
                key, rid = media.split_id(body.get("id"))
                if key != "l":
                    return self._error("只能删网关本机的", 400)
                await self._blocking(lo.delete, rid)
                media._members.clear()
                return self._json({"ok": True})
        except media.MediaError as e:
            return self._error(str(e), 400)
        return self._error("不认识的操作", 400)

    async def handle_kiosk_media(self, request: web.Request):
        """设备的卡片、设置页：能放的分区（儿童模式、认出是孩子时只给儿童区）、按顺序的接着第几个。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        who, kid = self._media_who(request)
        allowed = await self._blocking(family.allowed_sections, who) if kid else None
        return self._json({"ok": True, "who": who, "kid": kid, **(await self._blocking(media.device_view, who, kid, allowed))})

    async def handle_kiosk_media_find(self, request: web.Request):
        """?q=两只老虎&n=20&video=1&section=recipes&device=&kids= → {"tracks", "match", "name"}；
        没接媒体库、没找到时 ok 照样是 true，tracks 空，error 说原因。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        who, kid = self._media_who(request)
        video = {"1": True, "0": False}.get(request.query.get("video") or "")
        try:
            n = max(1, min(50, int(request.query.get("n") or 20)))
            allowed = await self._blocking(family.allowed_sections, who) if kid else None
            r = await media.find(str(request.query.get("q") or "")[:40], n, kid=kid, video=video,
                                 section=str(request.query.get("section") or "") or None, allowed=allowed)
        except media.MediaError as e:
            return self._json({"ok": True, "tracks": [], "match": "", "error": str(e)})
        except ValueError:
            return self._error("参数不对", 400)
        return self._json({"ok": True, **r})

    async def handle_kiosk_media_section(self, request: web.Request):
        """/kiosk/media/section/<id 或说法>?lesson=3&device=&kids= → {"section", "tracks", "start", "at", "lesson", "who"}。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        who, kid = self._media_who(request)
        try:
            lesson = int(request.query.get("lesson") or 0) or None
            n = max(1, min(100, int(request.query.get("n") or 40)))
            allowed = await self._blocking(family.allowed_sections, who) if kid else None
            r = await media.play_section(request.match_info["section"], kid=kid, who=who, lesson=lesson, n=n, allowed=allowed)
        except media.MediaError as e:
            return self._json({"ok": True, "tracks": [], "error": str(e)})
        except ValueError:
            return self._error("参数不对", 400)
        return self._json({"ok": True, "who": who, **r})

    async def handle_kiosk_media_info(self, request: web.Request):
        """视频放之前问一下：direct（能拖动，用 currentTime）还是转码（从中间开始要带 ?t=）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        try:
            key, rid = media.split_id(request.match_info["id"])
            return self._json({"ok": True, **(await media.get(key).info(rid))})
        except media.MediaError as e:
            return self._json({"ok": False, "error": str(e)})

    async def handle_kiosk_media_progress(self, request: web.Request):
        """{"device", "section", "id", "index", "at", "duration", "title"}：按顺序的分区记住这个人（认不出按设备）放到哪。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        who, _ = self._media_who(request, str(body.get("device") or ""))
        try:
            rec = await self._blocking(media.save_progress, str(body.get("section") or ""), who, str(body.get("id") or ""),
                                       int(body.get("index") or 0), float(body.get("at") or 0), float(body.get("duration") or 0),
                                       str(body.get("title") or ""))
        except (media.MediaError, ValueError, TypeError) as e:
            return self._error(str(e) or "参数不对", 400)
        return self._json({"ok": True, "who": who, **rec})

    # ---------- 孩子和学习（core/agent/family.py，设计画布第 61 块） ----------

    async def _kids_view(self) -> dict:
        from core.utils import device_prefs

        d = await self._blocking(family.load)
        names = await self._blocking(self._device_names)
        kids = await self._blocking(family.children, d)
        mv = await self._blocking(media.view)
        prog = await self._blocking(media.progress_list)
        devices = []
        for dev, name in names.items():
            k = await self._blocking(device_prefs.get_kids, dev)
            devices.append({"id": dev, "name": name, "enabled": bool(k.get("enabled")), "age": k.get("age") or 3,
                            "today": await self._blocking(family.today_talk, dev)})
        secs = [{"id": s["id"], "name": s["name"], "kid": s["kid"], "play": s["play"], "count": len(s["refs"])} for s in mv["sections"]]
        for c in kids:
            c["progress"] = [p for p in prog if p["who"] == c["name"]]
        return {"ok": True, "children": kids, "rules": d["rules"], "devices": devices, "learn": d["learn"],
                "math": family.MATH, "sections": secs, "week": await self._blocking(family.week, None, names)}

    async def handle_kids(self, request: web.Request):
        self._require_login(request)
        return self._json(await self._kids_view())

    async def handle_kids_save(self, request: web.Request):
        """{"op": "rules"|"child"|"add_child"|"remove_child"|"learn", ...} / {"op": "device", "id", "enabled", "age"} /
        {"op": "progress", "name", "section", "lesson"}：调到第几个。"""
        self._require_login(request)
        from core.utils import device_prefs

        body = await self._read_json(request)
        try:
            if body.get("op") == "device":
                dev = str(body.get("id") or "")
                cur = await self._blocking(device_prefs.get_kids, dev)
                await self._blocking(device_prefs.put_kids, dev, {**cur, **{k: body[k] for k in ("enabled", "age") if k in body}})
            elif body.get("op") == "progress":
                lesson = int(body.get("lesson") or 1)
                sid = str(body.get("section") or "")
                items = await media.section_items(media.section_of(await self._blocking(media.load), sid) or {"id": sid, "refs": []})
                if not 1 <= lesson <= max(1, len(items)):
                    raise ValueError(f"一共 {len(items)} 个")
                it = items[lesson - 1] if items else {"id": "", "title": ""}
                await self._blocking(media.save_progress, sid, str(body.get("name") or ""), it["id"], lesson - 1, 0, 0, it["title"])
            else:
                await self._blocking(family.apply, body)
        except media.MediaError as e:
            return self._error(str(e), 400)
        except (ValueError, TypeError) as e:
            return self._error(str(e) or "参数不对", 400)
        return self._json(await self._kids_view())

    # ---------- 家庭相册（core/agent/album.py，设计画布第 66 块） ----------

    async def handle_album(self, request: web.Request):
        self._require_login(request)
        names = await self._blocking(self._device_names)
        return self._json({"ok": True, **await self._blocking(album.view, names)})

    async def handle_album_immich(self, request: web.Request):
        """{"url", "password"（API Key，空着用存着的）}：Immich 里有哪些相册（后台挑一个跟随）。"""
        self._require_login(request)
        body = await self._read_json(request)
        try:
            albums = await self._blocking(album.immich_albums, body)
        except album.AlbumError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True, "albums": albums})

    async def handle_album_save(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            await self._blocking(album.apply, body)
        except album.AlbumError as e:
            return self._error(str(e), 400)
        names = await self._blocking(self._device_names)
        return self._json({"ok": True, **await self._blocking(album.view, names)})

    async def _receive_photo(self, request: web.Request, source: str, device: str = ""):
        """请求体就是照片（不走 multipart），收到临时文件再交给 album.upload。"""
        os.makedirs(os.path.join(get_project_dir(), "data", "album"), exist_ok=True)
        tmp = os.path.join(get_project_dir(), "data", "album", f".up-{secrets.token_hex(6)}")
        size = 0
        try:
            with open(tmp, "wb") as f:
                async for chunk in request.content.iter_chunked(256 * 1024):
                    size += len(chunk)
                    if size > album.MAX_UPLOAD:
                        raise album.AlbumError("照片太大（最多 40 MB）")
                    await self._blocking(f.write, chunk)
            if not size:
                raise album.AlbumError("文件是空的")
            rec = await self._blocking(album.upload, tmp, str(request.query.get("name") or "")[:80], source, device)
        except album.AlbumError as e:
            return self._error(str(e), 400)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return self._json({"ok": True, "photo": rec})

    async def handle_album_upload(self, request: web.Request):
        """?name=<文件名>，请求体是照片。"""
        self._require_login(request)
        return await self._receive_photo(request, "upload")

    async def handle_album_photo(self, request: web.Request):
        """?size=t|d|p：缩略图、给设备的、存的那张。"""
        self._require_login(request)
        path = await self._blocking(album.image, request.match_info["id"], str(request.query.get("size") or "t"))
        if not path:
            return self._error("没有这张", 404)
        return web.FileResponse(path, headers={"Content-Type": "image/jpeg", "Cache-Control": "private, max-age=86400"})

    async def handle_kiosk_album(self, request: web.Request):
        """?device=&local=<本机照片张数>：这台设备的待机页设置和该放的照片。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        try:
            local = int(request.query["local"]) if "local" in request.query else None
        except ValueError:
            local = None
        return self._json({"ok": True, **await self._blocking(album.for_device, str(request.query.get("device") or ""), local)})

    async def handle_kiosk_album_settings(self, request: web.Request):
        """{"device", "source", "albums", "style", "interval", "order", "night", "updated"}：设备上改的待机页设置。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        dev = str(body.get("device") or "")
        if not dev:
            return self._error("哪台设备？", 400)
        return self._json({"ok": True, "settings": await self._blocking(album.device_set, dev, body)})

    async def handle_kiosk_album_upload(self, request: web.Request):
        """?device=&name=：设备把本机原来的照片传上来（后台点了「收进相册」以后）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        names = await self._blocking(self._device_names)
        dev = str(request.query.get("device") or "")
        return await self._receive_photo(request, "device", names.get(dev) or dev or "设备")

    async def handle_kiosk_album_hide(self, request: web.Request):
        """{"device", "id"}：「别放这张了」。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        await self._blocking(album.hide, str(body.get("device") or ""), str(body.get("id") or ""))
        return self._json({"ok": True})

    async def handle_kiosk_album_collected(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        await self._blocking(album.collected, str(body.get("device") or ""))
        return self._json({"ok": True})

    async def handle_kiosk_album_photo(self, request: web.Request):
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        path = await self._blocking(album.image, request.match_info["id"], "d")
        if not path:
            return self._error("没有这张", 404)
        return web.FileResponse(path, headers={"Content-Type": "image/jpeg", "Cache-Control": "max-age=31536000"})

    async def handle_kiosk_kids(self, request: web.Request):
        """?device=：这台设备该用的儿童模式（每台的开关和几岁 + 全家一份的限时、睡觉时间、声音，带 updated）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        return self._json({"ok": True, "kids": await self._blocking(family.device_kids, str(request.query.get("device") or ""))})

    async def handle_kiosk_kids_learn(self, request: web.Request):
        """?kind=chars|poem|math|why&age=：学一学写进提示词的那一段（后台「孩子和学习」页改的内容）；不认识的给空。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        try:
            age = int(request.query.get("age") or 6)
        except ValueError:
            age = 6
        text = await self._blocking(family.learn_text, str(request.query.get("kind") or ""), age)
        return self._json({"ok": True, "text": text})

    async def handle_kiosk_kids_report(self, request: web.Request):
        """{"device", "kind": talk|learn|study|played, ...}：设备报的记录（只有分钟数、次数和名字）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        try:
            await self._blocking(family.record, str(body.get("device") or ""), str(body.get("kind") or ""), body,
                                 body.get("date") or None)
        except (ValueError, TypeError) as e:
            return self._error(str(e) or "记录不对", 400)
        return self._json({"ok": True})

    async def handle_kiosk_music_tag(self, request: web.Request):
        """/kiosk/music/tag/kids|bedtime|any → {"tracks", "name"}：儿歌、睡前故事两个分区，或者随便听。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        try:
            n = max(1, min(100, int(request.query.get("n") or 40)))
            r = await media.tagged(request.match_info["tag"], n)
        except media.MediaError as e:
            return self._json({"ok": True, "tracks": [], "error": str(e)})
        except ValueError:
            return self._error("参数不对", 400)
        return self._json({"ok": True, **r})

    # ---------- 常用口令（core/agent/commands.py，设计画布第 53 块） ----------

    def _device_tools(self) -> list:
        """在线设备上报的工具（自定义口令选「设备工具」时用）：名字、说明、参数。"""
        seen = {}
        for conn in connections.all_connections():
            client = getattr(conn, "mcp_client", None)
            for t in (getattr(client, "tools", None) or {}).values():
                name = t.get("name")
                if name and name not in seen:
                    seen[name] = {"name": name, "description": (t.get("description") or "")[:120],
                                  "params": sorted(((t.get("inputSchema") or {}).get("properties") or {}).keys())}
        return sorted(seen.values(), key=lambda x: x["name"])

    async def handle_commands(self, request: web.Request):
        self._require_login(request)
        from core.agent import commands

        names = await self._blocking(self._device_names)
        cfg = await self._blocking(commands.load)
        return self._json({"ok": True, "config": cfg, "stats": await self._blocking(commands.stats),
                           "categories": [{"id": c, "label": l, "examples": e, "reply": r} for c, l, e, r in commands.CATEGORIES],
                           "pages": [{"id": p, "label": l} for p, l in commands.PAGES],
                           "devices": [{"id": d, "name": n} for d, n in names.items()],
                           "tools": self._device_tools()})

    async def handle_commands_save(self, request: web.Request):
        self._require_login(request)
        from core.agent import commands

        body = await self._read_json(request)
        saved = await self._blocking(commands.save, body.get("config") or {})
        self.logger.bind(tag=TAG).info(f"管理后台改了口令：总开关 {'开' if saved['enabled'] else '关'}，自定义 {len(saved['custom'])} 条")
        return self._json({"ok": True, "config": saved})

    async def handle_commands_test(self, request: web.Request):
        """{"text", "config"?}：这句话会怎么走（config 不传用存着的；传了就按还没保存的试）。"""
        self._require_login(request)
        from core.agent import commands

        body = await self._read_json(request)
        cfg = body.get("config")
        if isinstance(cfg, dict):
            cfg = {**commands.defaults(), **cfg, "custom": [r for r in (commands.validate_rule(x) for x in cfg.get("custom") or []) if r]}
        else:
            cfg = None
        return self._json({"ok": True, **commands.explain(str(body.get("text") or "")[:60], cfg)})

    # ---------- 视频对讲（core/agent/intercom.py，设计画布第 51 块） ----------

    @staticmethod
    def _from_tailnet(request: web.Request):
        """tailscale serve 在本机转来、带登录身份的请求 → (显示名, 登录名)；否则 (None, None)。
        局域网直接来的请求（来源不是本机）带了这个头也不认。"""
        from core.agent.intercom import caller_of
        if request.remote not in ("127.0.0.1", "::1"):
            return None, None
        return caller_of(request.headers)

    async def handle_call_page(self, request: web.Request):
        name, _ = self._from_tailnet(request)
        if not name:
            return web.Response(status=403, content_type="text/html", text=(
                '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                '<body style="font-family:system-ui;padding:32px;line-height:1.7"><h2>只能在 Tailscale 里打开</h2>'
                '<p>手机装上 Tailscale、登进家里的网络，再用网关的 ts.net 地址打开这一页。</p></body>'))
        html = (STATIC_DIR / "call.html").read_text(encoding="utf-8")
        return web.Response(text=html, content_type="text/html",
                            headers={**SECURITY_HEADERS, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    async def handle_call_devices(self, request: web.Request):
        name, _ = self._from_tailnet(request)
        if not name:
            return self._error("只能在 Tailscale 里打开", 403)
        names = await self._blocking(self._device_names)
        seen = set(self.intercom.seen) | set(names)
        devices = [{"id": d, "name": names.get(d) or "小麦", "ready": self.intercom.ready(d), "busy": self.intercom.busy(d)}
                   for d in sorted(seen, key=lambda d: (not self.intercom.ready(d), names.get(d) or d))]
        return self._json({"ok": True, "me": name, "devices": devices})

    async def handle_call_ws(self, request: web.Request):
        """手机：{"type": "call", "device", "sdp"} → ringing / answer / ended；{"type": "hangup"}。"""
        name, login = self._from_tailnet(request)
        if not name:
            return self._error("只能在 Tailscale 里打开", 403)
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024)
        await ws.prepare(request)
        call = None

        async def send(msg):
            if ws.closed:
                return False
            await ws.send_json(msg)
            return True
        try:
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                if data.get("type") == "call" and (call is None or call.state == "ended"):
                    try:
                        call = await self.intercom.start(str(data.get("device") or ""), name, login,
                                                         str(data.get("sdp") or ""), send)
                    except (LookupError, ValueError) as e:
                        await send({"type": "ended", "reason": "error", "error": str(e)})
                        continue
                    self.logger.bind(tag=TAG).info(f"视频对讲：{login} 呼叫 {call.device}")
                    await send({"type": "ringing", "id": call.id})
                elif data.get("type") == "hangup" and call:
                    await self.intercom.phone_hangup(call.id)
        finally:
            if call:
                await self.intercom.phone_hangup(call.id)
        return ws

    async def handle_kiosk_call_wait(self, request: web.Request):
        """[xiaozhi-hub] 设备长轮询来电事件（最多 25 秒）。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        device = request.query.get("device") or ""
        if not device:
            return self._error("缺少 device", 400)
        return self._json({"ok": True, "events": await self.intercom.wait(device)})

    async def handle_kiosk_call_event(self, request: web.Request):
        """[xiaozhi-hub] {"device", "id", "type": answer|decline|busy|hangup, "sdp"?}"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        ok = await self.intercom.device_event(str(body.get("device") or ""), str(body.get("id") or ""),
                                              str(body.get("type") or ""), body.get("sdp"))
        return self._json({"ok": ok})

    async def handle_kiosk_call_info(self, request: web.Request):
        """[xiaozhi-hub] 设备设置页显示「手机打开哪个地址」。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        from core.agent.intercom import tailnet_url
        url = await tailnet_url()
        return self._json({"ok": True, "url": url,
                           "reason": None if url else "网关上还没装好 Tailscale（装好、登录、打开 tailscale serve 之后这里会显示地址）"})

    async def handle_photo_page(self, request: web.Request):
        html = (STATIC_DIR / "photo.html").read_text(encoding="utf-8")
        return web.Response(text=html, content_type="text/html",
                            headers={**SECURITY_HEADERS, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    async def handle_photo_status(self, request: web.Request):
        v = photo_ask.view(request.match_info["token"])
        if not v:
            return self._json({"ok": False, "error": "这个链接无效或过期了，在小麦上重新说一次"})
        return self._json({"ok": True, "state": v["state"], "question": v["question"], "answer": v["answer"],
                           "error": v["error"], "purpose": v["purpose"]})

    async def handle_photo_upload(self, request: web.Request):
        """手机传照片（multipart：question、photo）。存下来后在后台问看图模型，马上返回。"""
        token = request.match_info["token"]
        if not photo_ask.get(token):
            return self._json({"ok": False, "error": "这个链接无效或过期了，在小麦上重新说一次"})
        question, data = None, b""
        try:
            reader = await request.multipart()
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name == "question":
                    question = (await part.text())[:200]
                elif part.name == "photo":
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        data += chunk
                        if len(data) > photo_ask.MAX_BYTES:
                            return self._json({"ok": False, "error": "照片太大了"})
        except Exception:
            return self._json({"ok": False, "error": "上传的格式不对"})
        try:
            await self._blocking(photo_ask.receive, token, data, question)
        except (ValueError, LookupError) as e:
            return self._json({"ok": False, "error": str(e)})
        merged = await self._blocking(self._merged)
        asyncio.get_running_loop().run_in_executor(None, photo_ask.answer, token, merged)  # 生成形象的不问
        return self._json({"ok": True})

    async def handle_vision(self, request: web.Request):
        self._require_login(request)
        d = photo_ask.vision_settings(await self._blocking(self._merged))
        for p in d["providers"]:
            p["logo"] = catalog.LOGOS.get(p["id"], "")
        return self._json({"ok": True, **d})

    async def handle_vision_save(self, request: web.Request):
        """{"provider", "api_key"?, "model"?, "url"?}：选用看图模型（Key 留空表示不改，或用「大模型」页同一家的）。"""
        self._require_login(request)
        body = await self._read_json(request)
        try:
            changed = await self._blocking(photo_ask.save_vision, str(body.get("provider") or ""),
                                           body.get("api_key"), self.config_path, body.get("model"), body.get("url"))
        except KeyError:
            return self._error("没有这个看图模型", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        self.logger.bind(tag=TAG).info(f"管理后台更新了看图模型 {body.get('provider')}: {', '.join(changed) or '无变化'}")
        return self._json({"ok": True, "changed": changed, **photo_ask.vision_settings(await self._blocking(self._merged))})

    async def handle_vision_test(self, request: web.Request):
        """用一张程序画的测试图问一次，确认 Key 能用（不记费用）。"""
        self._require_login(request)
        from core import billing
        merged = await self._blocking(self._merged)

        def run():
            with billing.unbilled():
                return photo_ask.ask_vision(merged, "图里是什么颜色、什么形状", _test_image())
        try:
            text = await self._blocking(run)
        except photo_ask.PhotoError as e:
            return self._json({"ok": False, "error": str(e)})
        except Exception as e:
            return self._json({"ok": False, "error": f"连不上看图模型：{e}"})
        return self._json({"ok": True, "message": text})

    async def handle_models_list(self, request: web.Request):
        """{"url", "api_key"?, "vendor"?}：问一个 OpenAI 兼容服务（Ollama、LM Studio 等）有哪些模型。

        先问 {url}/models（OpenAI 协议）；Ollama 再问 /api/tags 拿到大小和能不能看图。vendor 给了而 api_key 没给时，
        用「大模型」页这一家已保存的 Key。"""
        self._require_login(request)
        body = await self._read_json(request)
        url = str(body.get("url") or "").strip().rstrip("/")
        from urllib.parse import urlparse
        if urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc:
            return self._error("接口地址要以 http:// 或 https:// 开头", 400)
        key = str(body.get("api_key") or "").strip()
        if not key and body.get("vendor") in catalog.VENDOR_BY_ID:
            merged = await self._blocking(self._merged)
            saved = ((merged.get("LLM") or {}).get(catalog.VENDOR_BY_ID[body["vendor"]]["entry"]) or {}).get("api_key")
            key = "" if config_store.is_placeholder(saved) else str(saved)
        import aiohttp
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        models = []
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as s:
                async with s.get(url + "/models", headers=headers) as r:
                    if r.status == 401:
                        return self._json({"ok": False, "error": "这个服务要 Key（401），先填上 Key 再读取"})
                    if r.status == 200:
                        data = await r.json(content_type=None)
                        models = [{"id": str(m.get("id"))} for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]
                root = url[:-3] if url.endswith("/v1") else url
                try:
                    async with s.get(root + "/api/tags") as r:
                        if r.status == 200:
                            tags = (await r.json(content_type=None)).get("models") or []
                            info = {t.get("name"): t for t in tags if isinstance(t, dict)}
                            if not models:
                                models = [{"id": n} for n in info]
                            for m in models:
                                t = info.get(m["id"]) or {}
                                if t.get("size"):
                                    m["size"] = f"{t['size'] / 1e9:.1f} GB"
                                fam = " ".join((t.get("details") or {}).get("families") or []).lower()
                                if any(w in (m["id"] + " " + fam) for w in ("vl", "vision", "llava", "gemma3", "clip", "mllama")):
                                    m["vision"] = True
                except aiohttp.ClientError:
                    pass
        except asyncio.TimeoutError:
            return self._json({"ok": False, "error": "8 秒没回应：地址对吗？服务开着吗？"})
        except aiohttp.ClientError as e:
            hint = "（Ollama 默认只听 127.0.0.1，局域网访问要设 OLLAMA_HOST=0.0.0.0）" if "11434" in url else ""
            return self._json({"ok": False, "error": f"连不上 {url}：{e.__class__.__name__}{hint}"})
        if not models:
            return self._json({"ok": False, "error": "服务没有返回模型列表"})
        return self._json({"ok": True, "models": models[:200]})

    async def handle_kiosk_chat_clear(self, request: web.Request):
        """{"device", "memory_only"?}：清除这台设备的聊天记录（所有模型），和语音"清除聊天记录"同一套。

        只清本机：库里的记录和记忆、在线连接里网关这边的对话；Claude Code、Grok Bot 自己的会话和记忆不碰。
        memory_only：只清记忆，记录留着。返回 {"deleted", "agents": 聊过的 Claude Code / Grok Bot}。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        body = await self._read_json(request)
        device = str(body.get("device") or "")
        if not device:
            return self._error("缺少 device", 400)
        online = [c for c in (connections.get(i["session_id"]) for i in connections.snapshot()
                              if i["device_id"] == device) if c is not None]
        merged = await self._blocking(self._merged)
        result = await self._blocking(chat_history.clear, device, merged, bool(body.get("memory_only")), online)
        if not body.get("memory_only"):  # 拍照问答的照片和聊天记录一起删
                await self._blocking(photo_ask.clear, device)
        return self._json({"ok": True, **result})

    # ---------- 工作原理 ----------

    async def handle_pipeline(self, request: web.Request):
        self._require_login(request)
        from core.agent import health

        merged = await self._blocking(self._merged)
        now = time.time()
        # 每段花了多久（设计画布第 78 块）：最近 24 小时和 7 天
        timing = {"day": health.stage_view(now - 86400), "week": health.stage_view(now - 7 * 86400)}
        return self._json({"ok": True, **await self._blocking(pipeline.describe, merged), "timing": timing})

    # ---------- 语音识别、语音合成 ----------

    async def handle_asr(self, request: web.Request):
        self._require_login(request)
        merged = await self._blocking(self._merged)
        return self._json({"ok": True, **await self._blocking(pages.describe_asr, merged),
                           "running": self._running("ASR")})

    async def handle_asr_use(self, request: web.Request):
        """切换到本地 X-ASR 或豆包。"""
        self._require_login(request)
        body = await self._read_json(request)
        choice = str(body.get("choice") or "")
        merged = await self._blocking(self._merged)
        d = await self._blocking(pages.describe_asr, merged)
        if choice == "local":
            name = catalog.LOCAL_ASR_ENTRY
            if not d["local"]["exists"]:
                return self._error(f"配置里没有 {name} 条目，请重新运行安装脚本生成配置", 404)
            if not (d["local"]["model"] or {}).get("ok"):
                return self._error(f"X-ASR 模型文件不完整（{(d['local']['model'] or {}).get('detail', '')}），"
                                   "请重新运行安装脚本下载", 400)
        elif choice == "doubao":
            name = catalog.DOUBAO_ASR_ENTRY
            if not d["doubao"]["configured"]:
                return self._error("豆包还没配置好，请先填写 API Key（或 APP ID 和 Access Token）并保存", 400)
        elif choice in catalog.ASR_PROVIDER_BY_ID:
            p = next(x for x in d["providers"] if x["id"] == choice)
            name = p["entry"]
            if p["missing"]:
                return self._error(f"{p['label']} 需要的 Python 包还没装（{', '.join(p['missing'])}），"
                                   "请在服务器上运行 bash scripts/update.sh 或重新运行安装脚本", 400)
            if p["model"] is not None and not p["model"]["ok"]:
                return self._error(f"{p['label']} 的模型文件还没下载好（{p['model']['detail']}）", 400)
            if not p["configured"]:
                return self._error(f"{p['label']} 还没配置好，请先填好并保存", 400)
            if not p["exists"]:   # a local model: write its entry (catalog defaults) before switching to it
                try:
                    await self._blocking(pages.save_asr_provider, choice, {}, merged, self.config_path)
                except ValueError as e:
                    return self._error(str(e), 400)
        else:
            return self._error("不支持这个语音识别", 400)
        try:
            result = await self._switch("ASR", name)
        except KeyError:
            return self._error(f"配置里没有 {name}", 404)
        return self._json(result) if result["ok"] else self._error(result["note"], 400)

    async def handle_asr_provider_save(self, request: web.Request):
        """{"id", "values"}：保存某个识别服务（catalog.ASR_PROVIDERS）；正在用它时重新加载。"""
        self._require_login(request)
        body = await self._read_json(request)
        pid = str(body.get("id") or "")
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_asr_provider, pid, body.get("values"), merged, self.config_path)
        except KeyError:
            return self._error("没有这个语音识别服务", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        entry = catalog.ASR_PROVIDER_BY_ID[pid]["entry"]
        self.logger.bind(tag=TAG).info(f"管理后台更新了语音识别 {entry}: {', '.join(changed) or '无变化'}")
        return self._json({"ok": True, "changed": changed, **await self._apply_if_selected("ASR", entry, changed)})

    async def handle_asr_xasr(self, request: web.Request):
        """{"variant": "fast" | "full"}：本地 X-ASR 用快速版还是精度版的模型文件。"""
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_x_asr_variant, str(body.get("variant") or ""), merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True, "changed": changed,
                           **await self._apply_if_selected("ASR", catalog.LOCAL_ASR_ENTRY, changed)})

    async def handle_asr_download(self, request: web.Request):
        """{"id": <识别服务 id> | "xasr:fast" | "xasr:full"}：在后台下载本地模型。"""
        self._require_login(request)
        from core.admin import model_download
        body = await self._read_json(request)
        try:
            model_dir, repo, files = pages.download_target(str(body.get("id") or ""))
        except KeyError:
            return self._error("这个识别服务没有可下载的模型", 404)
        self.logger.bind(tag=TAG).info(f"管理后台开始下载模型 {repo} → {model_dir}")
        return self._json({"ok": True, "download": model_download.start(model_dir, repo, files)})

    async def handle_doubao_save(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_doubao, body, merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        self.logger.bind(tag=TAG).info(f"管理后台更新了豆包语音识别设置: {', '.join(changed) or '无变化'}")
        return self._json({"ok": True, "changed": changed,
                           **await self._apply_if_selected("ASR", catalog.DOUBAO_ASR_ENTRY, changed)})

    async def handle_doubao_test(self, request: web.Request):
        self._require_login(request)
        from core.providers.asr.doubao_stream import check_connection

        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            config = pages.doubao_test_config(body, merged)
        except ValueError as e:
            return self._error(str(e), 400)
        result = await check_connection(config)
        return self._json(result) if result["ok"] else self._error(result["error"], 400)

    async def handle_hotwords_save(self, request: web.Request):
        """保存热词后重新加载语音识别（X-ASR 约 1 秒，豆包马上）：新连接马上用上，在线设备重连后生效。"""
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_hotwords, body.get("words"), merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        if not changed:
            return self._json({"ok": True, "changed": [], "note": "没有修改"})
        self.logger.bind(tag=TAG).info("管理后台更新了热词")
        # 热词在配置顶层，先放进运行中的配置，重新加载语音识别时才用得上
        self._push_config("asr_hotwords", (await self._blocking(self._merged)).get("asr_hotwords") or [])
        name = merged["selected_module"]["ASR"]
        result = await self._apply_if_selected("ASR", name, changed)
        if result.get("failed"):
            return self._json({"ok": True, "changed": changed, **result})
        note = "已保存并重新加载语音识别；新连接马上生效，在线设备重新连接后生效" if result.get("applied") else result["note"]
        return self._json({"ok": True, "changed": changed, "applied": result.get("applied"), "note": note})

    async def handle_corrections_save(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(pages.save_corrections, body.get("items"), merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        if changed:
            self._push_config("asr_corrections", (await self._blocking(self._merged)).get("asr_corrections") or {})
            self.logger.bind(tag=TAG).info("管理后台更新了识别纠错表")
        return self._json({"ok": True, "changed": changed, "note": "已保存，马上生效" if changed else "没有修改"})

    async def handle_vad_save(self, request: web.Request):
        """保存说完停顿时长。VAD 实例是所有连接共用的，直接改它的阈值，在线设备的下一句话就用上。"""
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            value = await self._blocking(pages.save_vad_silence, body.get("silence_ms"), merged, self.config_path)
        except ValueError as e:
            return self._error(str(e), 400)
        if value is None:
            return self._json({"ok": True, "changed": [], "note": "没有修改"})
        name = merged["selected_module"]["VAD"]
        self.logger.bind(tag=TAG).info(f"管理后台更新了说完停顿时长: {value}ms")
        if self._running("VAD") != name:
            return self._json({"ok": True, "changed": ["silence_ms"], "note": "已保存，重启服务后生效"})
        self.config.setdefault("VAD", {}).setdefault(name, {})[pages.VAD_SILENCE_FIELD] = value
        instances = [getattr(self.ws_server, "_vad", None)]
        for item in connections.snapshot():
            conn = connections.get(item["session_id"])
            if conn is None:
                continue
            instances.append(getattr(conn, "vad", None))
            vad_cfg = ((getattr(conn, "config", None) or {}).get("VAD") or {}).get(name)
            if isinstance(vad_cfg, dict):
                vad_cfg[pages.VAD_SILENCE_FIELD] = value
        for vad in instances:
            if hasattr(vad, "silence_threshold_ms"):
                vad.silence_threshold_ms = value
        # 豆包每句话开始时才把判停时长发给识别服务，改正在用的实例，下一句话就用上
        for item in connections.snapshot():
            asr = getattr(connections.get(item["session_id"]), "asr", None)
            if getattr(asr, "interface_type", None) is not None and hasattr(asr, "end_window_size"):
                asr.end_window_size = max(200, value)
        return self._json({"ok": True, "changed": ["silence_ms"], "note": "已保存，马上生效"})

    async def handle_tts(self, request: web.Request):
        self._require_login(request)
        merged = await self._blocking(self._merged)
        return self._json({"ok": True, **pages.describe_tts(merged), "running": self._running("TTS")})

    async def handle_tts_save(self, request: web.Request):
        """{"engine": "edge" | "qwen3", "voice", "api_key"?}：保存这个引擎的音色（和 Key），并改用它。

        不带 engine 是旧接口：只改 EdgeTTS 的音色。"""
        self._require_login(request)
        body = await self._read_json(request)
        engine = str(body.get("engine") or "")
        try:
            merged = await self._blocking(self._merged)
            if engine:
                changed = await self._blocking(pages.save_tts, engine, {k: body.get(k) for k in (
                    "voice", "api_key", "api_url", "model", "format")}, merged, self.config_path)
                name = catalog.TTS_ENGINE_BY_ID[engine]["entry"]
            else:
                changed = await self._blocking(pages.save_tts_voice, str(body.get("voice") or ""), merged, self.config_path)
                name = (merged.get("selected_module") or {}).get("TTS")
        except KeyError:
            return self._error("没有这个语音合成引擎", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        if "api_key" in changed:  # 换了 Key，之前没合成成功的试听重新来
            for k in [k for k in self._voice_samples if k.startswith("qwen3:")]:
                self._voice_samples.pop(k, None)
        self.logger.bind(tag=TAG).info(f"管理后台更新了语音合成 {name}: {', '.join(changed) or '无变化'}，音色 {body.get('voice')}")
        if engine and (merged.get("selected_module") or {}).get("TTS") != name:
            result = await self._switch("TTS", name)
            return self._json({"changed": changed, **result}) if result["ok"] else self._error(result["note"], 400)
        return self._json({"ok": True, "changed": changed, **await self._apply_if_selected("TTS", name, changed)})

    async def handle_tts_preview(self, request: web.Request):
        """用 EdgeTTS 合成一句示例，返回 mp3 给浏览器播放；engine=qwen3 时用已保存的百炼 Key 合成 WAV。"""
        self._require_login(request)
        voice = request.query.get("voice", "")
        if request.query.get("engine") == "qwen3":
            return await self._qwen3_preview(voice)
        if request.query.get("engine") == "lan":
            return await self._lan_tts_preview()
        info = next((v for v in catalog.EDGE_VOICES if v["value"] == voice), None)
        if info is None:
            return self._error("不支持这个音色", 400)
        audio = self._voice_samples.get(voice)
        if audio is None:
            import edge_tts

            chunks = []
            try:
                async def synth():
                    async for chunk in edge_tts.Communicate(catalog.voice_sample(info["group"]), voice).stream():
                        if chunk["type"] == "audio":
                            chunks.append(chunk["data"])
                await asyncio.wait_for(synth(), timeout=20)
            except Exception as e:
                self.logger.bind(tag=TAG).warning(f"试听合成失败 {voice}: {e}")
                return self._error("试听合成失败，请检查电脑能否访问微软的语音服务", 502)
            audio = b"".join(chunks)
            self._voice_samples[voice] = audio
        return web.Response(body=audio, content_type="audio/mpeg",
                            headers={**SECURITY_HEADERS, "Cache-Control": "private, max-age=86400"})

    async def _lan_tts_preview(self):
        """局域网合成服务：用已保存的地址、模型、音色合成一句，原样返回。"""
        import aiohttp

        merged = await self._blocking(self._merged)
        entry = pages._entry(merged, "TTS", catalog.LAN_TTS_ENTRY)
        if entry.get("type") != "openai":
            return self._error("先保存一次局域网合成服务的设置，才能试听", 400)
        fmt = str(entry.get("format") or "wav")
        key = str(entry.get("api_key") or "none")
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as s:
                async with s.post(str(entry.get("api_url")), headers={"Authorization": f"Bearer {key}"},
                                  json={"model": entry.get("model"), "input": catalog.voice_sample("普通话"),
                                        "voice": entry.get("voice"), "response_format": fmt}) as r:
                    body = await r.read()
                    if r.status != 200:
                        return self._error(f"合成服务返回 {r.status}：{body[:200].decode('utf-8', 'replace')}", 502)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            return self._error(f"连不上合成服务：{e.__class__.__name__}", 502)
        ctype = {"mp3": "audio/mpeg", "opus": "audio/ogg", "flac": "audio/flac"}.get(fmt, "audio/wav")
        return web.Response(body=body, content_type=ctype, headers=SECURITY_HEADERS)

    async def _qwen3_preview(self, voice: str):
        from core.utils import qwen3_tts_api

        info = next((v for v in catalog.QWEN3_TTS_VOICES if v["value"] == voice), None)
        if info is None:
            return self._error("不支持这个音色", 400)
        cache_key = f"qwen3:{voice}"
        audio = self._voice_samples.get(cache_key)
        if audio is None:
            merged = await self._blocking(self._merged)
            entry = pages._entry(merged, "TTS", catalog.QWEN3_TTS_ENTRY)
            if entry.get("type") != "qwen3_tts" or config_store.is_placeholder(entry.get("api_key")):
                return self._error("先填写百炼的 API Key 并保存，才能试听千问 TTS", 400)
            try:
                pcm = await asyncio.wait_for(qwen3_tts_api.synthesize(
                    catalog.voice_sample(info["group"]), str(entry.get("api_key") or "").strip(), voice,
                    str(entry.get("model") or "qwen3-tts-flash"), str(entry.get("language_type") or "Chinese"),
                    str(entry.get("url") or qwen3_tts_api.DEFAULT_URL), 20), timeout=25)
            except Exception as e:
                self.logger.bind(tag=TAG).warning(f"千问 TTS 试听失败 {voice}: {e}")
                return self._error(f"试听合成失败：{e}", 502)
            if not pcm:
                return self._error("试听合成失败：没有返回音频", 502)
            audio = qwen3_tts_api.pcm_to_wav(pcm)
            self._voice_samples[cache_key] = audio
        return web.Response(body=audio, content_type="audio/wav",
                            headers={**SECURITY_HEADERS, "Cache-Control": "private, max-age=86400"})

    # ---------- 意图识别 ----------

    async def handle_intent(self, request: web.Request):
        self._require_login(request)
        merged = await self._blocking(self._merged)
        return self._json({"ok": True, **pages.describe_intent(merged), "running": self._running("Intent"),
                           "devices": self._device_plugins(merged)})

    def _device_plugins(self, merged: dict) -> list:
        """意图识别页按设备的小标签和小框（设计画布第 40 块）：认识的每台设备，和它单独开、关的插件。"""
        from core.utils import device_settings

        connected = self._connected_ids()
        seen = {d["device_id"]: d for d in presence.snapshot(connected)}
        settings = device_settings.all_devices()
        glob = device_settings.global_plugins(merged)
        out = []
        for d in list(seen) + [x for x in settings if x not in seen]:
            s, p = settings.get(d, {}), seen.get(d) or {"state": "offline", "version": ""}
            out.append({"device_id": d, "name": s.get("name", ""), "state": p["state"], "version": p.get("version", ""),
                        "plugins": device_settings.overrides(s.get("plugins"), glob)})
        return out

    async def handle_intent_save(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        mode = str(body.get("mode") or "")
        if mode not in catalog.INTENT_MODES:
            return self._error("意图识别只能选“不用插件”或“用插件”", 400)
        merged = await self._blocking(self._merged)
        if pages.llm_kind(merged) == "cli" and mode != "nointent":
            return self._error("使用 Claude Code 时只能选“不用插件”", 400)
        notes = []
        try:
            if "functions" in body:
                changed = await self._blocking(pages.save_intent_plugins, body["functions"], merged, self.config_path)
                if changed and mode == "function_call":
                    merged = await self._blocking(self._merged)
                    name = pages.intent_entry_name(merged, "function_call")
                    if (merged.get("selected_module") or {}).get("Intent") == name:
                        notes.append((await self._apply("Intent"))["note"])
            if pages.llm_kind(merged) != "cli":
                await self._blocking(pages.remember_api_intent, mode, self.config_path)
                # 设备切到非默认的 API 模型时按它选意图识别（llm_router.intent_mode），要马上用上新的选择
                self.config.setdefault("admin", {})["api_intent"] = mode
            result = await self._switch("Intent", pages.intent_entry_name(merged, mode))
        except KeyError:
            return self._error(f"配置里没有 {mode}", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        if not result["ok"]:
            return self._error(result["note"], 400)
        if result["note"] == "已经在使用" and notes:
            result["note"] = notes[-1]
        return self._json(result)

    # ---------- 插件设置 ----------

    async def handle_plugin_settings(self, request: web.Request):
        self._require_login(request)
        merged = await self._blocking(self._merged)
        try:
            return self._json({"ok": True, **plugin_settings.describe(merged, request.match_info["id"])})
        except KeyError:
            return self._error("没有这个插件设置", 404)

    async def handle_plugin_settings_save(self, request: web.Request):
        """保存后马上同步进运行中的配置和每个在线连接：插件每次调用都读 conn.config，不用重连。"""
        self._require_login(request)
        settings_id = request.match_info["id"]
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            changed = await self._blocking(plugin_settings.save, settings_id, body, merged, self.config_path)
            key = plugin_settings.config_key(settings_id)
        except KeyError:
            return self._error("没有这个插件设置", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        if not changed:
            return self._json({"ok": True, "changed": [], "note": "没有修改",
                               "configured": plugin_settings.configured(merged, settings_id)})
        merged = await self._blocking(self._merged)
        fresh = (merged.get("plugins") or {}).get(key) or {}
        self.config.setdefault("plugins", {})[key] = copy.deepcopy(fresh)
        for conn in connections.all_connections():
            if isinstance(getattr(conn, "config", None), dict):
                conn.config.setdefault("plugins", {})[key] = copy.deepcopy(fresh)
        self.logger.bind(tag=TAG).info(f"管理后台更新了插件设置 {settings_id}: {', '.join(changed)}")
        return self._json({"ok": True, "changed": changed, "note": "已保存，马上生效",
                           "configured": plugin_settings.configured(merged, settings_id)})

    async def handle_plugin_settings_test(self, request: web.Request):
        self._require_login(request)
        body = await self._read_json(request)
        try:
            merged = await self._blocking(self._merged)
            result = await plugin_settings.run_test(request.match_info["id"], body, merged)
        except KeyError:
            return self._error("这个插件没有测试", 404)
        except ValueError as e:
            return self._error(str(e), 400)
        return self._json({"ok": True, **result})

    # ---------- 在线设备与表情测试 ----------

    def _emotion_progress(self, session_id: str):
        run = self._emotion_runs.get(session_id)
        if not run:
            return None
        task = run["task"]
        return {"running": not task.done(), "stopped": task.cancelled(), "index": run["index"], "total": run["total"],
                "emotion": run["emotion"], "emoji": EMOTION_EMOJI.get(run["emotion"], "")}

    # ---------- 费用（core/billing） ----------

    async def handle_billing(self, request: web.Request):
        """今日、本月、累计的费用和 token，近 30 天，按模型、设备、用途，单价表和额度。"""
        self._require_login(request)
        merged = await self._blocking(self._merged)
        data = await self._blocking(billing.summary, merged)
        data["entries"] = [{"entry": n, "label": llm_router.model_label(n)}
                           for n, c in (merged.get("LLM") or {}).items()
                           if isinstance(c, dict) and llm_router.model_ready(merged, n)]
        return self._json({"ok": True, **data})

    async def handle_billing_save(self, request: web.Request):
        """{"prices"?: [...], "quota"?: {...}, "settings"?: {...}}：保存后马上生效。"""
        self._require_login(request)
        body = await self._read_json(request)
        try:
            update = _billing_update(body)
        except ValueError as e:
            return self._error(str(e), 400)

        def save():
            with config_store.edit_custom(self.config_path) as data:
                cur = dict(data.get("billing") or {})
                cur.update(update)
                data["billing"] = cur
            return dict((self._merged().get("billing") or {}))
        value = await self._blocking(save)
        self._push_config("billing", value)
        billing.configure(self.config)
        return self._json({"ok": True})

    # ---------- [xiaozhi-hub] 费用分析和单价同步（设计画布第 20 块） ----------

    def _device_names(self) -> dict:
        from core.utils import device_settings
        return {k: v.get("name", "") for k, v in device_settings.all_devices().items() if v.get("name")}

    async def handle_billing_analytics(self, request: web.Request):
        """?range=today|24h|yesterday|7d|30d|month|custom&bucket=auto|hour|day&model=&device=&purpose=&start=&end="""
        self._require_login(request)
        from core.billing import analytics

        q = request.query
        merged = await self._blocking(self._merged)
        cfg = billing.settings(merged)
        names = self._device_names()
        try:
            data = await self._blocking(analytics.analyze, billing.db(), cfg, q.get("range", "today"), q.get("bucket", "auto"),
                                        {k: q.get(k, "") for k in ("model", "device", "purpose")}, q.get("start", ""),
                                        q.get("end", ""), None, names)
        except ValueError as e:
            return self._error(str(e), 400)
        data["options"] = await self._blocking(analytics.options, billing.db(), time.time(), names)
        data["currencies"] = billing.pricing.CURRENCIES
        data["pending"] = self._price_pending
        return self._json({"ok": True, **data})

    _price_pending = {}   # 上次同步没认准的模型 -> 候选（只在内存里：再同步一次就有）

    async def handle_prices_sync(self, request: web.Request):
        """依次下载 models.dev、LiteLLM、OpenRouter，补上没有单价的模型（见 core/billing/price_sync.py）。"""
        self._require_login(request)
        import aiohttp
        from core.billing import price_sync

        merged = await self._blocking(self._merged)
        cfg = billing.settings(merged)
        sources, failed = {}, []
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as s:
            async def get(name):
                try:
                    async with s.get(price_sync.URLS[name]) as r:
                        if r.status != 200:
                            raise ValueError(f"HTTP {r.status}")
                        sources[name] = await r.json(content_type=None)
                except Exception as e:  # noqa: BLE001
                    failed.append(f"{name}（{e.__class__.__name__}）")
            await asyncio.gather(*(get(n) for n in price_sync.SOURCES))
        if not sources:
            return self._error("三个来源都连不上，单价没动：" + "、".join(failed), 502)
        # 要找单价的模型：最近 90 天用过的，加上配置里各条目的模型名
        models = {m: e for m, (n, e) in (await self._blocking(billing.db().models_with_counts, time.time() - 90 * 86400)).items()}
        for section in ("LLM", "VLLM"):
            for name, e in (merged.get(section) or {}).items():
                if isinstance(e, dict) and e.get("type") == "openai" and e.get("model_name") and "你" not in str(e.get("model_name")):
                    models.setdefault(str(e["model_name"]), name)
        rules, added, updated, pending = price_sync.plan(billing.pricing.rules(cfg), models, sources)
        if added or updated:
            def save():
                with config_store.edit_custom(self.config_path) as data:
                    cur = dict(data.get("billing") or {})
                    cur["prices"] = rules
                    data["billing"] = cur
                return dict((self._merged().get("billing") or {}))
            self._push_config("billing", await self._blocking(save))
            billing.configure(self.config)
        AdminHandler._price_pending = pending
        self.logger.bind(tag=TAG).info(f"同步单价：加了 {added}，更新了 {updated}，待确认 {list(pending)}，失败 {failed}")
        return self._json({"ok": True, "added": added, "updated": updated, "pending": pending, "failed": failed,
                           "checked": len(models)})

    async def handle_prices_accept(self, request: web.Request):
        """{"model", "index"}：待确认里选一个候选，加成这个模型的单价。"""
        self._require_login(request)
        from core.billing import price_sync

        body = await self._read_json(request)
        model = str(body.get("model") or "")
        cands = self._price_pending.get(model) or []
        try:
            cand = cands[int(body.get("index", -1))]
        except (ValueError, IndexError, TypeError):
            return self._error("没有这个候选，再同步一次", 404)
        merged = await self._blocking(self._merged)
        rules = [dict(r) for r in billing.pricing.rules(billing.settings(merged))] + [price_sync.rule_for(model, cand)]

        def save():
            with config_store.edit_custom(self.config_path) as data:
                cur = dict(data.get("billing") or {})
                cur["prices"] = rules
                data["billing"] = cur
            return dict((self._merged().get("billing") or {}))
        self._push_config("billing", await self._blocking(save))
        billing.configure(self.config)
        AdminHandler._price_pending = {k: v for k, v in self._price_pending.items() if k != model}
        return self._json({"ok": True})

    async def handle_billing_clear(self, request: web.Request):
        self._require_login(request)
        await self._blocking(billing.db().clear)
        logger.bind(tag=TAG).info("费用记录已在管理后台清空")
        return self._json({"ok": True})

    async def handle_kiosk_billing(self, request: web.Request):
        """本机设备接口：设备设置页显示的今日、本月、累计费用和额度。"""
        if not self._from_this_machine(request):
            return self._error("仅限本机", 403)
        merged = await self._blocking(self._merged)
        return self._json({"ok": True, **await self._blocking(billing.brief, merged)})

    # ---------- 记忆（聊天记录总结） ----------

    async def handle_memory(self, request: web.Request):
        """每台设备的记忆全文、更新时间、存了哪些模型的记录。"""
        self._require_login(request)
        merged = await self._blocking(self._merged)
        cfg = chat_history.settings(merged)
        online = {d["device_id"] for d in connections.snapshot() if d.get("device_id")}
        devices = await self._blocking(chat_history.describe_memories, merged)
        for d in devices:
            d["online"] = d["device"] in online
        return self._json({"ok": True, "devices": devices,
                           "settings": {k: cfg[k] for k in ("enabled", "summary", "max_messages", "max_tokens",
                                                            "summary_min", "summary_chars")}})

    async def handle_memory_save(self, request: web.Request):
        """{"device", "summary", "version"?}：保存手改的记忆（summary 为空就是清空），下一次请求就用新的。
        带 version 时，打开编辑后自动总结更新过就不保存，返回 409 和现在的记忆。"""
        self._require_login(request)
        body = await self._read_json(request)
        device = str(body.get("device") or "")
        summary = body.get("summary")
        if not device or not isinstance(summary, str):
            return self._error("缺少 device 或 summary", 400)
        if len(summary) > 5000:
            return self._error("记忆最多 5000 字", 400)
        version = body.get("version")
        ok, memory = await self._blocking(chat_history.set_memory, device, summary,
                                          int(version) if isinstance(version, int) else None)
        if not ok:
            return self._json({"ok": False, "error": "你编辑期间记忆被自动总结更新了，请看过新内容再改", "memory": memory}, 409)
        return self._json({"ok": True, "memory": memory})

    async def handle_devices(self, request: web.Request):
        self._require_login(request)
        devices = connections.snapshot()
        from core.agent import llm_router
        from core.utils import device_homes

        for d in devices:
            d["emotion_test"] = self._emotion_progress(d["session_id"])
            # 这台设备此刻在跟谁说话（呼名切到的模型）；和大模型页的全局默认是两回事
            d["model_label"] = ("Claude Code" if d.get("model") == llm_router.CLAUDE_CLI_ENTRY
                                else "DSH" if d.get("model") == llm_router.DSH_ENTRY
                                else llm_router.model_label(d["model"])) if d.get("model") else ""
            home = device_homes.get(d.get("device_id") or "")
            d["home"] = home["name"] if home else ""
        from core.utils import device_settings

        names = {k: v.get("name", "") for k, v in device_settings.all_devices().items()}
        for d in devices:
            d["name"] = names.get(d.get("device_id") or "", "")
        seen = presence.snapshot(self._connected_ids())
        for d in seen:
            d["name"] = names.get(d["device_id"], "")
            d["trouble"] = device_health.trouble(d["device_id"])   # 侧栏心跳的黄点（设计画布第 83 块）
        return self._json({"ok": True, "devices": devices, "now": int(time.time()),
                           "seen": seen,
                           "emotions": [{"emotion": name, "emoji": emoji, "label": catalog.EMOTION_LABELS.get(name, name)}
                                        for emoji, name in EMOJI_MAP.items()]})

    @staticmethod
    async def _send_emotion(conn, emotion: str):
        await conn.websocket.send(json.dumps(
            {"type": "llm", "text": EMOTION_EMOJI[emotion], "emotion": emotion, "session_id": conn.session_id}
        ))

    def _online(self, session_id: str):
        conn = connections.get(session_id)
        return conn if conn is not None and getattr(conn, "websocket", None) is not None else None

    def _stop_emotion_test(self, session_id: str) -> bool:
        run = self._emotion_runs.get(session_id)
        if run and not run["task"].done():
            run["task"].cancel()
            return True
        return False

    async def handle_emotion_one(self, request: web.Request):
        """给设备单独发一个表情。"""
        self._require_login(request)
        session_id = request.match_info["session_id"]
        conn = self._online(session_id)
        if conn is None:
            return self._error("设备不在线", 404)
        body = await self._read_json(request)
        emotion = str(body.get("emotion") or "")
        if emotion not in EMOTION_EMOJI:
            return self._error("不支持这个表情", 400)
        self._stop_emotion_test(session_id)
        try:
            await self._send_emotion(conn, emotion)
        except Exception as e:
            return self._error(f"发送失败：{e}", 502)
        return self._json({"ok": True})

    async def handle_emotion_test(self, request: web.Request):
        """依次给设备发送全部情绪消息，用来查看固件实际支持哪些表情。"""
        self._require_login(request)
        session_id = request.match_info["session_id"]
        conn = self._online(session_id)
        if conn is None:
            return self._error("设备不在线", 404)
        body = await self._read_json(request)
        try:
            interval = min(max(float(body.get("interval") or 2), 0.5), 10)
        except (TypeError, ValueError):
            return self._error("interval 需要是数字（秒）", 400)
        self._stop_emotion_test(session_id)
        sequence = [{"emoji": e, "emotion": name} for e, name in EMOJI_MAP.items()]
        run = {"index": 0, "total": len(sequence), "emotion": ""}

        async def play():
            try:
                for i, item in enumerate(sequence, 1):
                    run["index"], run["emotion"] = i, item["emotion"]
                    await self._send_emotion(conn, item["emotion"])
                    await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # 测试中途设备断开等
                self.logger.bind(tag=TAG).info(f"表情测试已中止：{e}")

        run["task"] = asyncio.get_running_loop().create_task(play())
        self._emotion_runs = {sid: r for sid, r in self._emotion_runs.items() if connections.get(sid) is not None}
        self._emotion_runs[session_id] = run
        self.logger.bind(tag=TAG).info(f"开始表情测试：设备 {conn.device_id}，共 {len(sequence)} 种，间隔 {interval} 秒")
        return self._json({"ok": True})

    async def handle_emotion_stop(self, request: web.Request):
        self._require_login(request)
        self._stop_emotion_test(request.match_info["session_id"])
        return self._json({"ok": True})


def _billing_update(body: dict) -> dict:
    """费用设置的取值校验（单价、额度、时区、节假日），返回要写进 billing 的键。"""
    import datetime
    import re
    from zoneinfo import ZoneInfo
    out = {}

    def money(v, name):
        try:
            x = float(v or 0)
        except (TypeError, ValueError):
            raise ValueError(f"{name}要填数字")
        if x < 0 or x > 1e6:
            raise ValueError(f"{name}超出范围")
        return x

    def days(v, name):
        items = [str(d).strip() for d in (v or []) if str(d).strip()]
        for d in items:
            try:
                datetime.date.fromisoformat(d)
            except ValueError:
                raise ValueError(f"{name}里的 {d} 不是 YYYY-MM-DD 日期")
        return sorted(set(items))

    hours_re = re.compile(r"^\s*(\d\d:\d\d-\d\d:\d\d)(\s*[,，]\s*\d\d:\d\d-\d\d:\d\d)*\s*$")
    days_re = re.compile(r"^(all|workday|weekend|[1-7](-[1-7])?([,，][1-7](-[1-7])?)*)$")
    if "prices" in body:
        rules = []
        for r in body.get("prices") or []:
            if not isinstance(r, dict) or not str(r.get("match") or "").strip():
                raise ValueError("每条单价都要填模型名")
            rule = {"match": str(r["match"]).strip()[:300], "label": str(r.get("label") or "")[:60],
                    "currency": r.get("currency") if r.get("currency") in billing.pricing.CURRENCIES else "CNY",
                    **{k: money(r.get(k), "单价") for k in billing.pricing.PRICE_KEYS}, "tiers": []}
            if r.get("checked"):
                rule["checked"] = str(r["checked"])[:120]
            # [xiaozhi-hub] 同步来的单价：记着来源，下次同步可以更新；页面上手改过就不带这些，变成手动的
            if r.get("source") in billing.price_sync.SOURCES:
                rule.update({"source": r["source"], "provider": str(r.get("provider") or "")[:40],
                             "synced_at": str(r.get("synced_at") or "")[:20]})
            for t in r.get("tiers") or []:
                d, h = str(t.get("days") or "all").strip(), str(t.get("hours") or "").strip()
                if not days_re.match(d):
                    raise ValueError(f"时段的日期 {d} 要写 all / workday / weekend 或 1-5 这样的星期")
                if h and not hours_re.match(h):
                    raise ValueError(f"时段 {h} 要写成 09:00-12:00,14:00-18:00")
                rule["tiers"].append({"name": str(t.get("name") or "时段")[:20], "days": d, "hours": h,
                                      **{k: money(t.get(k), "时段单价") for k in billing.pricing.PRICE_KEYS}})
            rules.append(rule)
        out["prices"] = rules
    if "quota" in body:
        q = body.get("quota") or {}
        if q.get("action", "block") not in ("block", "downgrade"):
            raise ValueError("超额后的做法只能是 block 或 downgrade")
        out["quota"] = {"currency": q.get("currency") if q.get("currency") in billing.pricing.CURRENCIES else "CNY",
                        "daily": money(q.get("daily"), "每天额度"), "monthly": money(q.get("monthly"), "每月额度"),
                        "device_daily": money(q.get("device_daily"), "每台设备每天额度"),
                        "action": q.get("action", "block"), "downgrade_to": str(q.get("downgrade_to") or "")[:80]}
    if "settings" in body:
        st = body.get("settings") or {}
        if "timezone" in st:
            try:
                ZoneInfo(str(st["timezone"]))
            except Exception:
                raise ValueError(f"没有这个时区：{st['timezone']}")
            out["timezone"] = str(st["timezone"])
        if "holidays" in st:
            out["holidays"] = days(st["holidays"], "节假日")
        if "workdays" in st:
            out["workdays"] = days(st["workdays"], "调休上班日")
        if "count_claude_code" in st:
            out["count_claude_code"] = bool(st["count_claude_code"])
    return out


def _test_image() -> bytes:
    """看图模型的测试图：白底上一个红色圆（PNG，用 zlib 现画，不依赖图像库）。"""
    import struct
    import zlib

    w = h = 96
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            inside = (x - 48) ** 2 + (y - 48) ** 2 < 30 ** 2
            row += bytes((220, 40, 40) if inside else (255, 255, 255))
        rows.append(bytes(row))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


def _lunar_today() -> dict:
    """农历月日（九月十九）、节气、节日。cnlunar 算不出来时返回空的。"""
    import datetime

    try:
        import cnlunar

        lu = cnlunar.Lunar(datetime.datetime.now(), godType="8char")
        festivals = [f for f in (lu.get_legalHolidays(), lu.get_otherHolidays(), lu.get_otherLunarHolidays()) if f]
        return {"text": f"{lu.lunarMonthCn[:-1]}{lu.lunarDayCn}", "term": lu.todaySolarTerms if lu.todaySolarTerms != "无" else "",
                "festival": "、".join(festivals)}
    except Exception:
        return {"text": "", "term": "", "festival": ""}
