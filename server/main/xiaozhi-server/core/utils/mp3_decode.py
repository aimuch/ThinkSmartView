"""[xiaozhi-hub] 进程内解码 MP3（系统的 libmpg123，ctypes 调用），代替每段起一次 ffmpeg。

在 ThinkSmart View 这类小设备上，pydub 每段都要启动一次 ffmpeg，2 秒的语音解码要 1.3 秒，
大半是进程启动开销；一轮回复切成好几段，每段都白等这么久，句间停顿就长。
libmpg123 解同样一段只要几十毫秒。系统里没有 libmpg123、或者采样率换算不是简单整数比时返回 None，
调用方退回原来的 pydub/ffmpeg。
"""

import ctypes
import ctypes.util
import math
from functools import lru_cache
from typing import Optional

import numpy as np

from config.logger import setup_logging

TAG = __name__
logger = setup_logging()

MPG123_OK = 0
MPG123_NEED_MORE = -10
MPG123_NEW_FORMAT = -11
MPG123_DONE = -12
MPG123_MONO = 1
MPG123_STEREO = 2
MPG123_ENC_SIGNED_16 = 0xD0
_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
# 重采样的上采样倍数超过这个就不在这里做（如 22050→16000 要 ×320），交给 ffmpeg
_MAX_UP = 8


@lru_cache(maxsize=1)
def _lib():
    name = ctypes.util.find_library("mpg123")
    if not name:
        return None
    try:
        lib = ctypes.CDLL(name)
        lib.mpg123_new.restype = ctypes.c_void_p
        lib.mpg123_new.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
        lib.mpg123_delete.argtypes = [ctypes.c_void_p]
        lib.mpg123_open_feed.argtypes = [ctypes.c_void_p]
        lib.mpg123_format_none.argtypes = [ctypes.c_void_p]
        lib.mpg123_format.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_int, ctypes.c_int]
        lib.mpg123_decode.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                      ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        lib.mpg123_getformat.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_long),
                                         ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
        lib.mpg123_init()  # 1.27 起是空操作，老版本必须先调
        return lib
    except (OSError, AttributeError) as e:
        logger.bind(tag=TAG).warning(f"libmpg123 不可用，MP3 用 ffmpeg 解码: {e}")
        return None


def available() -> bool:
    """这台机器能不能在进程内解码（有 libmpg123）。"""
    return _lib() is not None


class Mp3Stream:
    """边收边解：feed 一块 MP3，返回到现在为止能解出来的 16 位样本（交错声道）。

    一块一块喂和整段一次喂，解出来的样本完全一样。第一块解出声音后 rate、channels 才有值。
    用完要 close()（或者用 with）。"""

    def __init__(self):
        self._lib, self._mh = _lib(), None
        self.rate = self.channels = 0
        if self._lib is None:
            raise RuntimeError("没有 libmpg123")
        self._mh = self._lib.mpg123_new(None, ctypes.byref(ctypes.c_int()))
        if not self._mh:
            raise RuntimeError("libmpg123 初始化失败")
        self._lib.mpg123_format_none(self._mh)
        for r in _RATES:
            self._lib.mpg123_format(self._mh, r, MPG123_MONO | MPG123_STEREO, MPG123_ENC_SIGNED_16)
        if self._lib.mpg123_open_feed(self._mh) != MPG123_OK:
            self.close()
            raise RuntimeError("libmpg123 打开失败")
        self._out = ctypes.create_string_buffer(65536)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        mh, self._mh = self._mh, None
        if mh:
            self._lib.mpg123_delete(mh)

    def feed(self, data: bytes) -> bytes:
        lib, out, done = self._lib, self._out, ctypes.c_size_t()
        src, size = ctypes.create_string_buffer(data, len(data)), len(data)
        chunks = []
        while True:
            ret = lib.mpg123_decode(self._mh, src, size, out, len(out), ctypes.byref(done))
            src, size = None, 0
            if done.value:
                chunks.append(ctypes.string_at(out, done.value))
            if ret == MPG123_NEW_FORMAT:
                rate, channels, enc = ctypes.c_long(), ctypes.c_int(), ctypes.c_int()
                lib.mpg123_getformat(self._mh, ctypes.byref(rate), ctypes.byref(channels), ctypes.byref(enc))
                self.rate, self.channels = rate.value, channels.value
            elif ret in (MPG123_NEED_MORE, MPG123_DONE):
                return b"".join(chunks)
            elif ret != MPG123_OK:
                raise ValueError(f"MP3 解码失败（{ret}）")


def _decode(data: bytes):
    """MP3 → (float32 单声道样本, 采样率)；失败返回 None。"""
    if _lib() is None or not data:
        return None
    try:
        with Mp3Stream() as stream:
            pcm = np.frombuffer(stream.feed(data), dtype=np.int16)
            rate, channels = stream.rate, stream.channels
    except (RuntimeError, ValueError):
        return None
    if not len(pcm) or not rate:
        return None
    if channels == 2:
        pcm = pcm.reshape(-1, 2).mean(axis=1)
    return pcm.astype(np.float32), rate


@lru_cache(maxsize=8)
def _filter(up: int, down: int, taps_per_phase: int = 24):
    """整数比重采样的低通滤波器（加窗 sinc），截止在两边较低奈奎斯特频率的 0.9 倍。"""
    n = taps_per_phase * up + 1  # 奇数长度：群延迟是整数个样本，输出和输入对齐
    cutoff = 0.9 * 0.5 / max(up, down)  # 相对上采样后的采样率
    t = np.arange(n) - (n - 1) / 2
    h = 2 * cutoff * np.sinc(2 * cutoff * t) * np.kaiser(n, 8.0)
    return (h * up / h.sum()).astype(np.float32)


def _resample(x: np.ndarray, rate_in: int, rate_out: int) -> Optional[np.ndarray]:
    if rate_in == rate_out:
        return x
    g = math.gcd(rate_in, rate_out)
    up, down = rate_out // g, rate_in // g
    if up > _MAX_UP:
        return None
    h = _filter(up, down)
    # 多相实现：第 m 个输出 = 上采样序列在 m*down 处与滤波器的卷积，只算要用的那一相
    n_out = len(x) * up // down
    delay = (len(h) - 1) // 2
    y = np.empty(n_out, dtype=np.float32)
    pos = np.arange(n_out) * down + delay  # 在上采样（补零）序列里的位置
    for p in range(up):
        hp = h[p::up]  # 这一相的系数：作用在 x[k] 上，k = (pos - p) / up - j
        sel = np.where(pos % up == p)[0]
        if not len(sel):
            continue
        full = np.convolve(x, hp)
        idx = (pos[sel] - p) // up
        ok = idx < len(full)
        y[sel[ok]] = full[idx[ok]]
        y[sel[~ok]] = 0
    return y


def decode_mp3(data: bytes, sample_rate: int) -> Optional[bytes]:
    """MP3 → 指定采样率的 16 位单声道 PCM 字节；做不到时返回 None（调用方改用 ffmpeg）。"""
    try:
        got = _decode(data)
        if got is None:
            return None
        x, rate = got
        y = _resample(x, rate, sample_rate)
        if y is None:
            return None
        return np.clip(np.round(y), -32768, 32767).astype(np.int16).tobytes()
    except Exception as e:
        logger.bind(tag=TAG).warning(f"libmpg123 解码失败，改用 ffmpeg: {e}")
        return None
