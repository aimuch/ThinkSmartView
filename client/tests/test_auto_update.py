"""凌晨自动更新（来自 fubin0478/thinksmart-view）：什么时候替用户请求安装。"""
from thinksmart_client import update

AVAIL = {'enabled': True, 'available': {'version': '0.1.800'}, 'system': {'available': {'version': '0.2.30'}}}


def test_only_at_night_and_idle():
    assert update.nightly_request(AVAIL, 3 * 60 + 40, True) == ('0.1.800', '0.2.30')
    assert update.nightly_request(AVAIL, 3 * 60 + 40, False) is None      # 有人在用、在放东西、闹钟在响
    assert update.nightly_request(AVAIL, 12 * 60, True) is None           # 白天
    assert update.nightly_request(AVAIL, 4 * 60 + 30, True) is None       # 过了时段


def test_nothing_new_or_busy_or_needs_reflash():
    assert update.nightly_request({'available': None, 'system': {'available': None}}, 220, True) is None
    assert update.nightly_request({**AVAIL, 'job': {'state': 'installing'}}, 220, True) is None
    only_client = {'available': {'version': '0.1.800'}, 'system': {'available': {'version': '0.3.0', 'missing': ['x']}}}
    assert update.nightly_request(only_client, 220, True) == ('0.1.800', '')
