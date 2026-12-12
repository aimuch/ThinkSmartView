

def test_timezone_search_uses_the_system_layer_module(tmp_path, monkeypatch):
    """设置 → 系统 → 时区（上游 issue #15）：搜索交给系统层的 thinksmart_tz；系统层太旧没有它时返回空。"""
    from thinksmart_client import netcfg
    mod = tmp_path / 'thinksmart_tz.py'
    mod.write_text("def search_timezones(q, limit):\n    return [{'timezone': 'America/Toronto', 'name': '多伦多', 'q': q, 'limit': limit}]\n")
    monkeypatch.setattr(netcfg, 'TZ_MODULE', str(mod))
    monkeypatch.setattr(netcfg.tz_search, 'mod', None)
    assert netcfg.tz_search('Toronto', 5) == [{'timezone': 'America/Toronto', 'name': '多伦多', 'q': 'Toronto', 'limit': 5}]
    monkeypatch.setattr(netcfg, 'TZ_MODULE', str(tmp_path / 'missing.py'))
    assert netcfg.tz_search('x') == []
    assert {'get-timezone', 'set-timezone'} <= set(netcfg.ACTIONS)
