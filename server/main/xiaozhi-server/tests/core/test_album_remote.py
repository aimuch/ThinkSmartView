"""家庭相册的远程来源（core/agent/album_remote.py）：WebDAV、Immich 的列目录和下载，同步进相册、那边没了就去掉。

假的 NAS 是本机起的 HTTP 服务；album_remote 不许地址指向本机（防 SSRF），测试里把这一步换掉。
"""
import http.server
import json
import os
import shutil
import subprocess
import threading
import urllib.parse

import pytest

from core.agent import album, album_remote

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="没有 ffmpeg")
ASSET = "1d5c0f9a-1111-4222-8333-444455556666"
ALBUM = "9a8b7c6d-aaaa-4bbb-8ccc-ddddeeeeffff"


def _jpeg(w=64, h=48) -> bytes:
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s={w}x{h}", "-frames:v", "1",
                        "-f", "mjpeg", "-"], capture_output=True, check=True)
    return r.stdout + b"\0" * 3000                  # 大于 2 KB 才算照片


class NAS(http.server.BaseHTTPRequestHandler):
    files = {}            # WebDAV 的路径 → 内容（目录由路径推出来）
    immich = {}           # Immich 的相册
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="application/octet-stream"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PROPFIND(self):
        NAS.seen.append(("PROPFIND", self.headers.get("Authorization")))
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path).rstrip("/")
        kids = {}
        for f in NAS.files:
            if f.startswith(path + "/"):
                rest = f[len(path) + 1:].split("/")
                kids[path + "/" + rest[0]] = len(rest) > 1
        if not kids and path not in ("", "/photo"):
            return self._send(404)
        rows = [f"<d:response><d:href>{urllib.parse.quote(path + '/')}</d:href><d:propstat><d:prop><d:resourcetype><d:collection/>"
                "</d:resourcetype></d:prop></d:propstat></d:response>"]
        for k, is_dir in kids.items():
            prop = "<d:resourcetype><d:collection/></d:resourcetype>" if is_dir else (
                f"<d:resourcetype/><d:getcontentlength>{len(NAS.files[k])}</d:getcontentlength>"
                "<d:getlastmodified>Sat, 19 Dec 2026 08:00:00 GMT</d:getlastmodified>")
            rows.append(f"<d:response><d:href>{urllib.parse.quote(k)}</d:href><d:propstat><d:prop>{prop}</d:prop></d:propstat></d:response>")
        self._send(207, ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">' + "".join(rows) + "</d:multistatus>").encode(),
                   "application/xml")

    def do_GET(self):
        sp = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(sp.path)
        if path.startswith("/api/"):
            if self.headers.get("x-api-key") != "k-123":
                return self._send(401)
            if path == "/api/albums":
                return self._send(200, json.dumps([{"id": ALBUM, "albumName": "旅行", "assetCount": 1}]).encode(), "application/json")
            if path == f"/api/albums/{ALBUM}":
                return self._send(200, json.dumps(NAS.immich).encode(), "application/json")
            if path == f"/api/assets/{ASSET}/thumbnail" and "size=preview" in sp.query:
                return self._send(200, _jpeg(80, 60), "image/jpeg")
            return self._send(404)
        if path in NAS.files:
            return self._send(200, NAS.files[path])
        self._send(404)


@pytest.fixture
def nas(tmp_path, monkeypatch):
    monkeypatch.setattr(album, "_root", lambda: str(tmp_path / "album"))
    monkeypatch.setattr(album, "_path", lambda: str(tmp_path / "album.json"))
    album._scan.update(running=False, done=0, total=0)
    _, ss = album_remote._nasmusic()
    monkeypatch.setattr(ss, "_is_allowed_subsonic_host", lambda host, resolve_dns=True: True)   # 假 NAS 在本机
    NAS.files, NAS.immich, NAS.seen = {}, {}, []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), NAS)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_normalize_checks_addresses(nas):
    with pytest.raises(album_remote.RemoteError):
        album_remote.normalize({"kind": "ftp", "url": nas})
    with pytest.raises(album_remote.RemoteError):
        album_remote.normalize({"kind": "webdav", "url": "ftp://x/y"})
    with pytest.raises(album_remote.RemoteError):
        album_remote.normalize({"kind": "webdav", "url": "http://u:p@192.168.1.10/x"})     # 账号不写在地址里
    with pytest.raises(album_remote.RemoteError):
        album_remote.normalize({"kind": "smb", "url": "smb://192.168.1.10"})               # 要有共享名
    with pytest.raises(album_remote.RemoteError):
        album_remote.normalize({"kind": "immich", "url": nas, "album": "not-a-uuid"})
    c = album_remote.normalize({"kind": "smb", "url": "smb://192.168.1.10/photo/2026", "user": " me ", "password": "pw"})
    assert c == {"kind": "smb", "url": "smb://192.168.1.10/photo/2026", "user": "me", "password": "pw", "album": ""}
    assert album_remote.normalize({"kind": "webdav", "url": nas + "/photo/"})["url"] == nas + "/photo"


@needs_ffmpeg
def test_webdav_sync_into_album(nas):
    jpg = _jpeg()
    NAS.files = {"/photo/2026/a.jpg": jpg, "/photo/2026/b.JPG": jpg + b"1", "/photo/c.png": jpg + b"2",
                 "/photo/@eaDir/a.jpg": jpg, "/photo/2026/notes.txt": b"x" * 4000, "/photo/tiny.jpg": b"x" * 100}
    album.apply({"op": "nas", "kind": "webdav", "url": nas + "/photo", "user": "me", "password": "pw"})
    album._scan.update(running=False)
    album.scan_nas()
    v = album.view()
    assert v["nas"]["error"] == "" and v["nas"]["count"] == 3 and v["nas"]["has_password"] and "password" not in v["nas"]
    names = {p["name"]: p for p in v["photos"]}
    assert set(names) == {"a.jpg", "b.JPG", "c.png"}                      # 缩略图目录、不是照片的、太小的都跳过
    assert [a["name"] for a in v["albums"]] == ["2026"] and names["a.jpg"]["albums"] and not names["c.png"]["albums"]
    assert NAS.seen[0][1].startswith("Basic ")
    assert oct(os.stat(album._path()).st_mode & 0o777) == "0o600"         # 存着密码
    # NAS 上删了一张：列全了，这边也去掉；没列全不删
    del NAS.files["/photo/2026/b.JPG"]
    album.scan_nas()
    assert {p["name"] for p in album.view()["photos"]} == {"a.jpg", "c.png"}
    del NAS.files["/photo/c.png"]
    real = album_remote.listing
    album_remote.listing = lambda cfg: album_remote.Listing(real(cfg).items, False)
    try:
        album.scan_nas()
    finally:
        album_remote.listing = real
    assert {p["name"] for p in album.view()["photos"]} == {"a.jpg", "c.png"} and "一部分" in album.view()["nas"]["note"]
    # 只关开关；重填时密码空着就留着原来的
    album.apply({"op": "nas", "on": False})
    assert album.load()["nas"]["on"] is False
    album.apply({"op": "nas", "kind": "webdav", "url": nas + "/photo", "user": "me", "password": ""})
    assert album.load()["nas"]["password"] == "pw"


def test_webdav_wrong_password(nas):
    class Deny(NAS):
        def do_PROPFIND(self):
            self._send(401)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Deny)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        album.apply({"op": "nas", "kind": "webdav", "url": f"http://127.0.0.1:{srv.server_address[1]}/photo"})
        album.scan_nas()
        assert "不对" in album.view()["nas"]["error"]
    finally:
        srv.shutdown()


@needs_ffmpeg
def test_immich_album(nas):
    with pytest.raises(album.AlbumError):
        album.immich_albums({"url": nas, "password": "wrong"})
    assert album.immich_albums({"url": nas, "password": "k-123"}) == [{"id": ALBUM, "name": "旅行", "count": 1}]
    NAS.immich = {"albumName": "旅行", "assets": [
        {"id": ASSET, "type": "IMAGE", "originalFileName": "IMG_1.HEIC", "localDateTime": "2026-10-01T09:30:00.000Z"},
        {"id": "2d5c0f9a-1111-4222-8333-444455556666", "type": "VIDEO", "originalFileName": "v.mov"}]}
    album.apply({"op": "nas", "kind": "immich", "url": nas, "password": "k-123", "album": ALBUM})
    album.scan_nas()
    v = album.view()
    assert v["nas"]["error"] == "" and [p["name"] for p in v["photos"]] == ["IMG_1.HEIC"]    # 视频不要；HEIC 取的是预览图
    assert v["photos"][0]["taken"] and [a["name"] for a in v["albums"]] == ["旅行"]
    NAS.immich["assets"] = []                                             # 移出了 Immich 相册
    album.scan_nas()
    assert album.view()["photos"] == []


def test_heif_sniff_and_exif():
    assert album_remote.is_heif(b"\0\0\0\x18ftypheic\0\0\0\0")
    assert not album_remote.is_heif(b"\xff\xd8\xff\xe0" + b"\0" * 12)
