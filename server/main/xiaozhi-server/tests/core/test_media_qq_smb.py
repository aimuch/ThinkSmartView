"""[xiaozhi-hub] 媒体的 QQ 音乐和 SMB 来源（来自 fubin0478/thinksmart-view）：id、开关、歌词、换成设备的曲目格式。"""
import asyncio
import types

from core.agent import media


def test_ids_and_refs_accept_qq_and_smb():
    assert media.split_id("q.003OUlho2HcRHC~000MkMni19ClKG") == ("q", "003OUlho2HcRHC~000MkMni19ClKG")
    assert media.split_id("s.smbt_abc123") == ("s", "smbt_abc123")
    assert media._ref({"type": "playlist", "id": "q.top.26", "name": "热歌榜"})["id"] == "q.top.26"


def test_qq_source_maps_tracks_and_lyrics(monkeypatch):
    fake = types.SimpleNamespace(
        qq_search=lambda q, n: [{"mid": "m1", "media_mid": "mm1", "title": "晴天", "artist": "周杰伦", "album": "叶惠美",
                                 "albummid": "A1b2C3d4", "duration": 269}],
        qq_lyric=lambda mid: [{"time": 1.0, "text": "故事的小黄花"}] if mid == "m1" else [])
    monkeypatch.setattr(media, "qq_module", lambda: fake)
    src = media.QQ()
    r = asyncio.run(src.search("晴天"))
    t = r["songs"][0]
    assert t["id"] == "q.m1~mm1" and t["cover"] == "q.A1b2C3d4" and t["duration"] == 269
    assert asyncio.run(src.lyrics("m1~mm1"))[0]["text"] == "故事的小黄花"


def test_local_lyrics_from_lrc(tmp_path):
    song = tmp_path / "01 晴天.mp3"
    song.write_bytes(b"ID3")
    (tmp_path / "01 晴天.lrc").write_text("[00:01.50]故事的小黄花\n[00:05.00]从出生那年就飘着\n", encoding="utf-8")
    lines = media._local_lyrics(song)
    assert [x["text"] for x in lines] == ["故事的小黄花", "从出生那年就飘着"] and lines[0]["time"] == 1.5
