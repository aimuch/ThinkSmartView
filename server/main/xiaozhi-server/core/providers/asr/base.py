import os
import io
import wave
import uuid
import json
import time
import queue
import shutil
import asyncio
import tempfile
import traceback
import threading

from abc import ABC, abstractmethod
from config.logger import setup_logging
from core.agent import health
from core.providers.asr.dto.dto import InterfaceType
from core.handle.receiveAudioHandle import startToChat
from core.handle.reportHandle import enqueue_asr_report
from core.utils.util import remove_punctuation_and_length
from core.handle.receiveAudioHandle import handleAudioMessage
from core.agent.asr_text import correct_and_record  # [xiaozhi-hub]
from core.utils import reply_echo, turn_gen  # [xiaozhi-hub]
from typing import Optional, Tuple, List, NamedTuple, TYPE_CHECKING

import numpy as np


if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

ASR_TAIL_BYTES = 16000 * 2 * 3 // 10  # [xiaozhi-hub] 送去识别的尾部静音：0.3 秒 16kHz 16 位
# [xiaozhi-hub] 开始说话前保留的音频：0.6 秒。原来固定留 10 帧，按上游 60 ms 一帧是 0.6 秒，
# 我们的客户端一帧 20 ms 只剩 0.2 秒，快说的"你好"（有声约 0.3 秒）凑不满下面 0.9 秒的"太短不识别"门槛
ASR_PREROLL_BYTES = 16000 * 2 * 6 // 10
SEGMENT_MIN_BYTES = 16000 * 2  # [xiaozhi-hub] 边说边识别：不到 1 秒的段不单独识别（太短没有上下文）
# [xiaozhi-hub] 切在最后有声音之后 0.15 秒：停顿确认时（静音满 segment_pause_ms）下一个字可能已经开头了，
# VAD 判定有声音要滞后约 0.1 秒，切在当下会把它的开头切进上一段（"我， 我要"）
SEGMENT_CUT_BYTES = 16000 * 2 * 15 // 100
# [xiaozhi-hub] 提前识别（early_ms）：只对 0.9～15 秒的话做。太短的本来就不识别，太长的每停一下都要从头认一遍，不划算
EARLY_MIN_BYTES = 1920 * 15
EARLY_MAX_BYTES = 16000 * 2 * 15
EARLY_FLOOR = 60        # 尾音响度（均方根）低于这个一律算安静


class EarlyResult(NamedTuple):
    """[xiaozhi-hub] 停顿刚开始时就送去识别的整句。"""
    voice_end: int      # 送去时最后有声音的位置（asr_voice_end）；之后又说话了就变了
    tail: bytes         # 送去时后面已经有的静音
    future: object


def _rms(pcm: bytes) -> float:
    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    return float(np.sqrt(np.mean(x * x))) if len(x) else 0.0


async def send_vad_event(conn: "ConnectionHandler", state: str, reason: str = None):
    """[xiaozhi-hub] 给 hello 里声明了 features.vad_end 的客户端发 {"type": "vad", "state": ...}：
    end = 判定说完、开始识别（界面显示"正在识别"）；empty = 这句什么也没识别出来（咳嗽、太短、只有回声、
    识别出错），客户端不用再等文字，马上提示"没听清"。"""
    if not (conn.features or {}).get("vad_end"):
        return
    try:
        msg = {"type": "vad", "state": state, "session_id": conn.session_id}
        if reason:
            msg["reason"] = reason      # [xiaozhi-hub] wake / filler / close / other_speaker（turn_filter）
        await conn.websocket.send(json.dumps(msg))
    except Exception:
        pass


def keep_last_bytes(frames, size):
    """[xiaozhi-hub] 最后几帧，凑够 size 字节为止（帧长随客户端而定）。"""
    total = 0
    for i in range(len(frames) - 1, -1, -1):
        total += len(frames[i])
        if total >= size:
            return frames[i:]
    return frames


def join_segments(texts: List[str]) -> str:
    """[xiaozhi-hub] 拼接分段识别的文字：前一段末尾的句号换成逗号（停顿处多半是一句话中间）。"""
    out = ""
    for t in texts:
        t = (t or "").strip()
        if not t:
            continue
        if out:
            out = out.rstrip("。.")
            if out and out[-1] not in "，,？?！!；;、":
                out += "，"
            out += " "
        out += t
    return out


class ASRProviderBase(ABC):
    def __init__(self):
        pass

    # 打开音频通道
    async def open_audio_channels(self, conn: "ConnectionHandler"):
        conn.asr_priority_thread = threading.Thread(
            target=self.asr_text_priority_thread, args=(conn,), daemon=True
        )
        conn.asr_priority_thread.start()

    # 有序处理ASR音频
    def asr_text_priority_thread(self, conn: "ConnectionHandler"):
        while not conn.stop_event.is_set():
            try:
                message = conn.asr_audio_queue.get(timeout=1)
                future = asyncio.run_coroutine_threadsafe(
                    handleAudioMessage(conn, message),
                    conn.loop,
                )
                future.result()
            except queue.Empty:
                continue
            except Exception as e:
                logger.bind(tag=TAG).error(
                    f"处理ASR文本失败: {str(e)}, 类型: {type(e).__name__}, 堆栈: {traceback.format_exc()}"
                )
                continue

    # 接收音频
    async def receive_audio(self, conn: "ConnectionHandler", pcm_frame, audio_have_voice):
        if conn.client_listen_mode == "manual":
            # 手动模式：缓存音频用于ASR识别
            conn.asr_audio.append(pcm_frame)
        else:
            # 自动/实时模式：使用VAD检测
            conn.asr_audio.append(pcm_frame)
            if audio_have_voice:
                conn.asr_voice_end = len(conn.asr_audio)  # [xiaozhi-hub] 最后一帧有声音的位置
                warm = getattr(getattr(conn, "tts", None), "warm", None)
                if warm:
                    warm()      # [xiaozhi-hub] 开口了：语音合成的连接先建好，回话时不用等

            # 如果没有语音，且之前也没有声音，缓存部分音频
            if not audio_have_voice and not conn.client_have_voice:
                conn.asr_audio = keep_last_bytes(conn.asr_audio, ASR_PREROLL_BYTES)
                return

            if conn.asr.interface_type != InterfaceType.STREAM and not conn.client_voice_stop:
                self._maybe_decode_segment(conn)
                self._maybe_recognise_early(conn, audio_have_voice)

            # 自动模式下通过VAD检测到语音停止时触发识别
            if conn.asr.interface_type != InterfaceType.STREAM and conn.client_voice_stop:
                await send_vad_event(conn, "end")  # [xiaozhi-hub]
                # [xiaozhi-hub] 判定说完要等约 0.8 秒静音，这段静音不用识别：只留最后有声音之后的 0.3 秒
                # （识别耗时和音频长短成正比，板子上约省 0.25 秒；0.3 秒以内结尾的字不受影响）
                voice_end = getattr(conn, "asr_voice_end", 0) or len(conn.asr_audio)
                pcm_bytes = b"".join(conn.asr_audio[:voice_end]) + b"".join(conn.asr_audio[voice_end:])[:ASR_TAIL_BYTES]
                # 检查是否有足够的音频数据（每帧1920字节，15帧约28800字节）
                if len(pcm_bytes) > 1920 * 15:
                    segments = getattr(conn, "asr_segments", None) or []
                    start = getattr(conn, "asr_segment_start", 0)
                    # 最后一段切完后没再说话：剩下的只是静音，不用再识别
                    done = len(pcm_bytes) if segments and voice_end <= start else \
                        sum(len(f) for f in conn.asr_audio[:start])
                    heard = getattr(conn, "vad_last_voice_time", 0)
                    conn.quiet_ms = max(0, round(time.time() * 1000 - heard)) if heard else None    # 等静音等了多久（health.stages）
                    early = self._take_early(conn, voice_end)
                    await self.handle_voice_stop(conn, [pcm_bytes], segments=segments, segmented_bytes=done,
                                                 **({"early": early} if early else {}))
                else:
                    await send_vad_event(conn, "empty")  # [xiaozhi-hub] 太短（咳一声）：不识别
                conn.reset_audio_states()

    def _maybe_decode_segment(self, conn: "ConnectionHandler"):
        """[xiaozhi-hub] 边说边识别：句中停顿够长（segment_pause_ms）就把这一段先送去识别，
        说完时只剩最后一段要识别。识别耗时和音频长短成正比，长句说完后快 1.5～3 秒；
        代价是跨段没有上下文，偶尔认错同音字（如"她"认成"他"）。只用于能直接识别 PCM 的本地模型。"""
        pause_ms = getattr(self, "segment_pause_ms", 0)
        if not pause_ms or not hasattr(self, "recognize_pcm") or not conn.client_have_voice:
            return
        start = getattr(conn, "asr_segment_start", 0)
        voice_end = getattr(conn, "asr_voice_end", 0)
        if voice_end <= start:
            return  # 这次停顿已经切过了，或者上次切完还没再说话
        silent = sum(len(f) for f in conn.asr_audio[voice_end:])
        if silent < pause_ms * 32:
            return
        end, kept = voice_end, 0
        while end < len(conn.asr_audio) and kept < SEGMENT_CUT_BYTES:
            kept += len(conn.asr_audio[end])
            end += 1
        pcm = b"".join(conn.asr_audio[start:end])
        if len(pcm) < SEGMENT_MIN_BYTES:
            return
        future = asyncio.get_running_loop().run_in_executor(None, self.recognize_pcm, pcm)
        conn.asr_segments = (getattr(conn, "asr_segments", None) or []) + [future]
        conn.asr_segment_start = end
        logger.bind(tag=TAG).debug(f"边说边识别：第 {len(conn.asr_segments)} 段 {len(pcm) / 32000:.1f} 秒")

    def _maybe_recognise_early(self, conn: "ConnectionHandler", have_voice: bool):
        """[xiaozhi-hub] 提前识别：刚停顿 early_ms 就把整句先送去识别，不等 VAD 判定说完；真说完了，结果多半已经好了。
        接着又说话，这次的结果就作废，下次停顿再来。和「边说边识别」不同：每次都认整句，不切段，不丢上下文。
        一个连接同时只算一份。只用于能直接识别 PCM 的本地模型；要留录音文件时不做（录音是整句识别时存的）。"""
        early_ms = getattr(self, "early_ms", 0)
        if have_voice or not early_ms or getattr(self, "segment_pause_ms", 0) or not hasattr(self, "recognize_pcm") \
                or not getattr(self, "delete_audio_file", True):
            return
        voice_end = getattr(conn, "asr_voice_end", 0)
        if not voice_end or sum(len(f) for f in conn.asr_audio[voice_end:]) < early_ms * 32:
            return
        last = getattr(conn, "asr_early", None)
        if last and (last.voice_end == voice_end or not last.future.done()):
            return      # 这次停顿送过了，或者上一份还没算完
        voice, tail = b"".join(conn.asr_audio[:voice_end]), b"".join(conn.asr_audio[voice_end:])
        if not EARLY_MIN_BYTES < len(voice) + ASR_TAIL_BYTES <= EARLY_MAX_BYTES:
            return
        # 尾部凑够和正式识别一样的 0.3 秒：接着重复已经收到的静音。补零不行，识别会漏掉句末标点
        padded = (tail * (ASR_TAIL_BYTES // len(tail) + 1))[:ASR_TAIL_BYTES]
        future = asyncio.get_running_loop().run_in_executor(None, self.recognize_pcm, voice + padded)
        future.add_done_callback(lambda f: f.cancelled() or f.exception())     # 作废的那份出错不用报
        conn.asr_early = EarlyResult(voice_end, tail, future)

    def _take_early(self, conn: "ConnectionHandler", voice_end: int):
        """判定说完了：提前识别的那份还能用就给它的 future，不能用返回 None（照常识别）。"""
        early = getattr(conn, "asr_early", None)
        conn.asr_early = None
        if not early or early.voice_end != voice_end:
            return None
        rest = b"".join(conn.asr_audio[voice_end:])[len(early.tail):ASR_TAIL_BYTES]
        if _rms(rest) > max(EARLY_FLOOR, 2 * _rms(early.tail)):
            logger.bind(tag=TAG).info("提前识别作废：后面的静音里还有声音，整句重新识别")
            return None
        return early.future

    async def _early_or_again(self, early, asr_audio_task, session_id):
        try:
            text = await early
        except Exception as e:  # noqa: BLE001
            logger.bind(tag=TAG).warning(f"提前识别出错，重新识别: {e}")
            text = ""
        if text:
            health.record("asr", True)
            return text, None
        return await self.speech_to_text_wrapper(asr_audio_task, session_id)

    # 处理语音停止
    async def handle_voice_stop(self, conn: "ConnectionHandler", asr_audio_task: List[bytes],
                                segments=None, segmented_bytes: int = 0, early=None):
        """并行处理ASR和声纹识别

        [xiaozhi-hub] segments：说话期间已经送去识别的前几段（future），asr_audio_task 的前 segmented_bytes
        字节就是它们；这里只识别剩下的部分，再按顺序拼起来。
        early：停顿刚开始时就送去识别的整句（future，见 _maybe_recognise_early），没认出字时照常识别。"""
        reject_reason = None      # [xiaozhi-hub] turn_filter 拦下这句的原因
        try:
            total_start_time = time.monotonic()
            conn.said_at = total_start_time   # [xiaozhi-hub] 说完的时刻：状态页「说完到开始回话」从这里算
            # [xiaozhi-hub] 识别要 1～2 秒，期间设备可能打断了这一句（唤醒词、按钮）：识别完代次变了就丢掉
            gen = turn_gen.current(conn)

            # 数据已经是PCM直接使用
            pcm_data = asr_audio_task
            combined_pcm_data = b"".join(pcm_data)
            if segments:
                asr_audio_task = [combined_pcm_data[segmented_bytes:]]

            # 预先准备WAV数据
            wav_data = None
            if conn.voiceprint_provider and combined_pcm_data:
                wav_data = self._pcm_to_wav(combined_pcm_data)

            # 定义ASR任务
            if segments and len(asr_audio_task[0]) < 3200:
                # [xiaozhi-hub] 最后的停顿处已经切过段：全都识别过了
                async def nothing():
                    return "", None
                asr_task = nothing()
            elif early is not None:
                asr_task = self._early_or_again(early, asr_audio_task, conn.session_id)
            else:
                asr_task = self.speech_to_text_wrapper(
                    asr_audio_task, conn.session_id
                )

            if conn.voiceprint_provider and wav_data:
                voiceprint_task = conn.voiceprint_provider.identify_speaker(
                    wav_data, conn.session_id
                )
                # 并发等待两个结果
                asr_result, voiceprint_result = await asyncio.gather(
                    asr_task, voiceprint_task, return_exceptions=True
                )
            else:
                asr_result = await asr_task
                voiceprint_result = None

            if early is not None:
                logger.bind(tag=TAG).info(f"提前识别：判定说完后又等了 {(time.monotonic() - total_start_time) * 1000:.0f} 毫秒")

            # 记录识别结果 - 检查是否为异常
            if isinstance(asr_result, Exception):
                logger.bind(tag=TAG).error(f"ASR识别失败: {asr_result}")
                raw_text = ""
            else:
                raw_text, _ = asr_result
            if segments:
                earlier = await asyncio.gather(*segments, return_exceptions=True)
                texts = ["" if isinstance(t, Exception) else t for t in earlier]
                raw_text = join_segments(texts + [raw_text or ""])
                logger.bind(tag=TAG).info(
                    f"边说边识别：{len(segments)} 段说话时已识别，说完只识别最后 "
                    f"{len(asr_audio_task[0]) / 32000:.1f} 秒，用时 {time.monotonic() - total_start_time:.2f} 秒")
            # [xiaozhi-hub] 识别后纠错替换（如 cloud code → Claude Code），并记一条最近识别记录供管理后台查看
            raw_text = correct_and_record(conn, raw_text)

            if isinstance(voiceprint_result, Exception):
                logger.bind(tag=TAG).error(f"声纹识别失败: {voiceprint_result}")
                speaker_name = ""
            else:
                speaker_name = voiceprint_result

            # 判断 ASR 结果类型
            if isinstance(raw_text, dict):
                # FunASR 返回的 dict 格式
                if speaker_name:
                    raw_text["speaker"] = speaker_name

                # 记录识别结果
                if raw_text.get("language"):
                    logger.bind(tag=TAG).info(f"识别语言: {raw_text['language']}")
                if raw_text.get("emotion"):
                    logger.bind(tag=TAG).info(f"识别情绪: {raw_text['emotion']}")
                if raw_text.get("content"):
                    logger.bind(tag=TAG).info(f"识别文本: {raw_text['content']}")
                if speaker_name:
                    logger.bind(tag=TAG).info(f"识别说话人: {speaker_name}")

                # 转换为 JSON 字符串用于下游
                enhanced_text = json.dumps(raw_text, ensure_ascii=False)
                content_for_length_check = raw_text.get("content", "")
            else:
                # 其他 ASR 返回的纯文本
                if raw_text:
                    logger.bind(tag=TAG).info(f"识别文本: {raw_text}")
                if speaker_name:
                    logger.bind(tag=TAG).info(f"识别说话人: {speaker_name}")

                # [xiaozhi-hub] 只有唤醒词、只有「嗯」「好的」、「谢谢」「好了」、接着听时别人说的：不交给大模型（设计画布第 52 块）
                if raw_text and (conn.features or {}).get("turn_filter"):
                    from core.utils import turn_filter
                    follow_up = bool(getattr(conn, "follow_up", False))
                    heard = raw_text
                    verdict, raw_text = turn_filter.judge(raw_text, (conn.features or {}).get("wake_words") or [], follow_up)
                    if verdict is None and turn_filter.other_speaker(
                            follow_up, getattr(conn, "follow_lock", False), getattr(conn, "turn_speaker", None), speaker_name):
                        verdict = "other_speaker"
                    if verdict:
                        logger.bind(tag=TAG).info(f"不交给大模型（{verdict}）: {heard}")
                        reject_reason = verdict
                        raw_text = ""
                    elif not follow_up:
                        conn.turn_speaker = speaker_name or None      # 这一轮是谁问的：接着听时只认他

                # 构建包含说话人信息的JSON字符串
                enhanced_text = self._build_enhanced_text(raw_text, speaker_name)
                content_for_length_check = raw_text

            # 性能监控
            total_time = time.monotonic() - total_start_time
            logger.bind(tag=TAG).debug(f"总处理耗时: {total_time:.3f}s")

            # 检查文本长度
            text_len, _ = remove_punctuation_and_length(content_for_length_check)
            self.stop_ws_connection()

            # [xiaozhi-hub] 回复期间识别出的是回复自己的回声（开着回声消除时麦克风不关）就丢掉
            if text_len > 0 and reply_echo.during_reply(conn):
                logger.bind(tag=TAG).info(
                    f"回复期间识别: {content_for_length_check} | 峰值 {reply_echo.level_db(pcm_data):.1f} dBFS")
                if reply_echo.is_echo(conn, content_for_length_check):
                    logger.bind(tag=TAG).info(f"忽略回声识别: {content_for_length_check}")
                    text_len = 0

            if text_len > 0 and turn_gen.stale(conn, gen):
                logger.bind(tag=TAG).info(f"识别中被打断，丢掉这句: {content_for_length_check}")
                text_len = 0

            if text_len > 0:
                audio_snapshot = pcm_data.copy()
                enqueue_asr_report(conn, enhanced_text, audio_snapshot)
                # 使用自定义模块进行上报
                await startToChat(conn, enhanced_text, gen=gen)
            elif not turn_gen.stale(conn, gen):
                # 被打断丢掉的不用说：设备已经在听下一句了
                await send_vad_event(conn, "empty", reject_reason)  # [xiaozhi-hub] 没识别出字、回声，或上面拦下的
        except Exception as e:
            logger.bind(tag=TAG).error(f"处理语音停止失败: {e}")
            await send_vad_event(conn, "empty")  # [xiaozhi-hub]
            import traceback

            logger.bind(tag=TAG).debug(f"异常详情: {traceback.format_exc()}")

    def _build_enhanced_text(self, text: str, speaker_name: Optional[str]) -> str:
        """构建包含说话人信息的文本（仅用于纯文本ASR）"""
        if speaker_name and speaker_name.strip():
            return json.dumps(
                {"speaker": speaker_name, "content": text}, ensure_ascii=False
            )
        else:
            return text

    def _pcm_to_wav(self, pcm_data: bytes) -> bytes:
        """将PCM数据转换为WAV格式"""
        if len(pcm_data) == 0:
            logger.bind(tag=TAG).warning("PCM数据为空，无法转换WAV")
            return b""

        # 确保数据长度是偶数（16位音频）
        if len(pcm_data) % 2 != 0:
            pcm_data = pcm_data[:-1]

        # 创建WAV文件头
        wav_buffer = io.BytesIO()
        try:
            with wave.open(wav_buffer, "wb") as wav_file:
                wav_file.setnchannels(1)  # 单声道
                wav_file.setsampwidth(2)  # 16位
                wav_file.setframerate(16000)  # 16kHz采样率
                wav_file.writeframes(pcm_data)

            wav_buffer.seek(0)
            wav_data = wav_buffer.read()

            return wav_data
        except Exception as e:
            logger.bind(tag=TAG).error(f"WAV转换失败: {e}")
            return b""

    def stop_ws_connection(self):
        pass

    async def close(self):
        pass

    class AudioArtifacts(NamedTuple):
        pcm_frames: List[bytes]
        """PCM音频帧列表"""
        pcm_bytes: bytes
        """合并后的PCM音频字节数据"""
        file_path: Optional[str]
        """WAV文件路径"""
        temp_path: Optional[str]
        """临时WAV文件路径"""

    def get_current_artifacts(self) -> Optional["ASRProviderBase.AudioArtifacts"]:
        return self._current_artifacts

    def requires_file(self) -> bool:
        """是否需要文件输入"""
        return False

    def prefers_temp_file(self) -> bool:
        """是否优先使用临时文件"""
        return False

    def build_temp_file(self, pcm_bytes: bytes) -> Optional[str]:
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp_file:
                temp_path = temp_file.name
            with wave.open(temp_path, "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(16000)
                wav_file.writeframes(pcm_bytes)
            return temp_path
        except Exception as e:
            logger.bind(tag=TAG).error(f"临时音频文件生成失败: {e}")
            return None

    def save_audio_to_file(self, pcm_data: List[bytes], session_id: str) -> str:
        """PCM数据保存为WAV文件"""
        module_name = __name__.split(".")[-1]
        file_name = f"asr_{module_name}_{session_id}_{uuid.uuid4()}.wav"
        file_path = os.path.join(self.output_dir, file_name)

        with wave.open(file_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)  # 2 bytes = 16-bit
            wf.setframerate(16000)
            wf.writeframes(b"".join(pcm_data))

        return file_path

    async def speech_to_text_wrapper(
        self, pcm_data: List[bytes], session_id: str
    ) -> Tuple[Optional[str], Optional[str]]:
        file_path = None
        temp_path = None
        try:
            combined_pcm_data = b"".join(pcm_data)

            free_space = shutil.disk_usage(self.output_dir).free
            if free_space < len(combined_pcm_data) * 2:
                raise OSError("磁盘空间不足")

            if self.requires_file() and self.prefers_temp_file():
                temp_path = self.build_temp_file(combined_pcm_data)

            if (hasattr(self, "delete_audio_file") and not self.delete_audio_file) or (
                self.requires_file() and not self.prefers_temp_file()
            ):
                file_path = self.save_audio_to_file(pcm_data, session_id)

            if len(combined_pcm_data) == 0:
                artifacts = None
            else:
                artifacts = ASRProviderBase.AudioArtifacts(
                    pcm_frames=pcm_data,
                    pcm_bytes=combined_pcm_data,
                    file_path=file_path,
                    temp_path=temp_path,
                )

            text, _ = await self.speech_to_text(
                pcm_data, session_id, artifacts
            )
            if text:
                health.record("asr", True)   # [xiaozhi-hub] 状态页「最近 24 小时」（设计画布第 68 块）
            return text, file_path
        except OSError as e:
            logger.bind(tag=TAG).error(f"文件操作错误: {e}")
            return None, None
        except Exception as e:
            logger.bind(tag=TAG).error(f"语音识别失败: {e}")
            health.record("asr", False)
            return None, None
        finally:
            try:
                if temp_path and os.path.exists(temp_path):
                    os.unlink(temp_path)
                if (
                    hasattr(self, "delete_audio_file")
                    and self.delete_audio_file
                    and file_path
                    and os.path.exists(file_path)
                ):
                    os.remove(file_path)
            except Exception as e:
                logger.bind(tag=TAG).error(f"文件清理失败: {e}")

    @abstractmethod
    async def speech_to_text(
        self,
        opus_data: List[bytes],
        session_id: str,
        artifacts: Optional[AudioArtifacts] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """将语音数据转换为文本

        :param opus_data: 输入的Opus音频数据
        :param session_id: 会话ID
        :param artifacts: 音频工件，包含PCM数据、文件路径等
        :return: 识别结果文本和文件路径（如果有）
        """
        pass
