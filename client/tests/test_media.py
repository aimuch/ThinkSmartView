"""电台清单从网关来（设计画布第 56 块）：media.set_stations 原地换 STATIONS，空的或不对就回到自带的。

Run like test_barge_in.py.
"""
import pytest

from thinksmart_client import media


@pytest.fixture(autouse=True)
def builtin():
    yield
    media.set_stations([])


def test_hub_list_replaces_and_falls_back():
    same = media.STATIONS
    assert media.set_stations([{'id': 'zgzs', 'name': '中国之声', 'url': 'http://a/zgzs.m3u8'},
                               {'id': 'c1a2b3', 'name': '上海交通广播', 'url': 'http://x/shjt.m3u8'},
                               {'id': 'bad', 'name': '坏的', 'url': 'ftp://x'}, 'junk']) is True
    assert media.STATIONS is same and list(media.STATIONS) == ['zgzs', 'c1a2b3']
    assert media.find_station('上海交通广播') == 'c1a2b3' and media.find_station('上海交通') == 'c1a2b3'
    assert media.find_station('东方广播') is None          # 别名指向的台被关掉了
    assert media.set_stations([{'id': 'zgzs', 'name': '中国之声', 'url': 'http://a/zgzs.m3u8'},
                               {'id': 'c1a2b3', 'name': '上海交通广播', 'url': 'http://x/shjt.m3u8'}]) is False   # 没变
    assert media.set_stations(None) is True and media.STATIONS == media.BUILTIN
    assert media.find_station('东方广播') == 'dfgb'


def test_colored_noises_differ_and_tilt_down():
    """白、粉红、褐噪音的频谱：2～8 kHz 比 100～500 Hz 低多少（每倍频程降 0 / 3 / 6 dB；想法来自 fubin0478/thinksmart-view v1.2.5）。"""
    import numpy as np
    tilt, level = {}, {}
    for kind in ('white', 'pink', 'brown'):
        x = media.Noise(kind, seed=1).next(media.RATE * 4)
        p = np.abs(np.fft.rfft(x)) ** 2
        f = np.fft.rfftfreq(len(x), 1 / media.RATE)
        band = lambda lo, hi: 10 * np.log10(p[(f >= lo) & (f < hi)].mean())
        tilt[kind] = band(2000, 8000) - band(100, 500)
        level[kind] = float(np.sqrt(np.mean(x ** 2)))
    assert tilt['white'] > -3                      # 平的
    assert -20 < tilt['pink'] < -9                 # 约 -3 dB/倍频程（4 个多倍频程）
    assert tilt['brown'] < -21                     # 约 -6 dB/倍频程
    assert level['white'] < level['pink'] < level['brown'] < 0.1
    assert media.find_sound('粉红噪音') == 'pink' and media.find_sound('布朗噪音') == 'brown'
