"""[xiaozhi-hub] 家庭相册的远程来源：NAS 上的 SMB 或 WebDAV 文件夹、Immich 的一个相册（不用先把 NAS 挂到网关上）。

想法来自 fubin0478/thinksmart-view 的电子相框（GPL-3.0，device/system/bin/thinksmart_photos.py）：子文件夹最多看 4 层、
500 个目录、60 秒，跳过群晖 / 飞牛的缩略图目录；列表没列全（超时、超上限）时不删已经收进来的照片；Immich 按相册取，
加进、移出相册的照片下次同步时跟上。这里和那边不同的是：照片收进网关的家庭相册（album.py 缩到长边 2560 存一份），
所以不边播边取；Immich 直接取它做好的预览图（JPEG），HEIC 也不用解；SMB、WebDAV 上的 HEIC 用 libheif 的
heif-thumbnailer 转。SMB 用曲库带的 smbclient（core/agent/nasmusic），主机校验和曲库一样（不许指向本机）。
listing() / fetch() 都是阻塞的，在 album.py 的扫描线程里跑。
"""
import base64
import json
import os
import posixpath
import re
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime

KINDS = ("smb", "webdav", "immich")
EXTS = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")
MAX_DEPTH = 4
MAX_DIRS = 500
SCAN_SECONDS = 60
MAX_FILE = 60 * 1024 * 1024
MAX_LIST_BYTES = 16 * 1024 * 1024       # Immich 2.x 一次给整本相册，一张约 2 KB
TIMEOUT = 15
IMMICH_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
SKIP_DIRS = {"thumbnails", ".thumbnails", "@eadir", "#recycle", "$recycle.bin", "#snapshot", ".@__thumb", "lost+found"}


class RemoteError(Exception):
    pass


@dataclass
class Item:
    key: str                  # 认同一张用（来源、路径、大小、时间；Immich 是资产 id）
    name: str
    album: str = ""           # 子文件夹名 / Immich 相册名：当家庭相册里的相册
    ref: str = ""             # SMB、WebDAV 的路径；Immich 的资产 id
    size: int = 0
    mtime: float = 0.0


@dataclass
class Listing:
    items: list = field(default_factory=list)
    complete: bool = True     # 没列全：不删已收进来的
    note: str = ""


def _nasmusic():
    from core.agent import nasmusic  # noqa: F401  (sys.path)
    import thinksmart_smb_music as smbm
    import thinksmart_subsonic as ss
    return smbm, ss


def _skip_dir(name: str) -> bool:
    return name.startswith((".", "@", "#")) or name.lower() in SKIP_DIRS


def _photo(name: str) -> bool:
    return name.lower().endswith(EXTS) and not name.startswith((".", "._"))


def check_http_url(url: str) -> str:
    """http(s)://host[:port]/path：规整后返回；不对或指向本机抛 RemoteError。"""
    url = str(url or "").strip()
    try:
        sp = urllib.parse.urlsplit(url)
    except ValueError:
        raise RemoteError("地址格式不对")
    if sp.scheme not in ("http", "https") or not sp.hostname:
        raise RemoteError("地址要以 http:// 或 https:// 开头，比如 http://192.168.1.10:5005/photo")
    if sp.username or sp.password:
        raise RemoteError("账号密码填在下面，不要写在地址里")
    _, ss = _nasmusic()
    if not ss._is_allowed_subsonic_host(sp.hostname, resolve_dns=True):
        raise RemoteError("地址不能指向网关自己")
    return urllib.parse.urlunsplit((sp.scheme, sp.netloc, sp.path.rstrip("/") or "/", "", ""))


def normalize(cfg: dict) -> dict:
    """后台填的 → 存的样子；不对抛 RemoteError。密码 / Key 原样留着（album.py 存成 0600）。"""
    kind = cfg.get("kind")
    if kind not in KINDS:
        raise RemoteError("选 SMB、WebDAV 或 Immich")
    url = str(cfg.get("url") or "").strip()
    if kind == "smb":
        smbm, _ = _nasmusic()
        norm, err = smbm.validate_smb_url(url, resolve_dns=False)
        if err or not norm:
            raise RemoteError(err or "SMB 地址要像 smb://192.168.1.10/photo")
        url = norm
    else:
        url = check_http_url(url)
    album = str(cfg.get("album") or "").strip()
    if kind == "immich" and album and not IMMICH_UUID.fullmatch(album):
        raise RemoteError("Immich 相册的编号不对")
    return {"kind": kind, "url": url, "user": str(cfg.get("user") or "").strip()[:100],
            "password": str(cfg.get("password") or "")[:300], "album": album}


# ---------------------------------------------------------------- HTTP（WebDAV、Immich）

def _request(cfg: dict, url: str, method="GET", body=None, headers=None, limit=MAX_LIST_BYTES):
    h = dict(headers or {})
    if cfg["kind"] == "immich":
        h["x-api-key"] = cfg["password"]
        h["Accept"] = h.get("Accept", "application/json")
    elif cfg.get("user") or cfg.get("password"):
        h["Authorization"] = "Basic " + base64.b64encode(f"{cfg['user']}:{cfg['password']}".encode()).decode()
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 家里的 NAS：不走代理
    try:
        with opener.open(req, timeout=TIMEOUT) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RemoteError("账号、密码或 Key 不对（NAS 拒绝了）")
        if e.code == 404:
            raise RemoteError("NAS 上没有这个地址（404），检查路径")
        raise RemoteError(f"NAS 回了 {e.code}")
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        reason = getattr(e, "reason", e)
        if "CERTIFICATE_VERIFY_FAILED" in str(reason):
            raise RemoteError("NAS 的 https 证书不受信任：家里的网络可以改用 http:// 地址")
        raise RemoteError(f"连不上 NAS：{reason}")
    if len(data) > limit:
        raise RemoteError("NAS 返回的内容太大")
    return data


# ---------------------------------------------------------------- WebDAV

PROPFIND = (b'<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop>'
            b"<d:resourcetype/><d:getcontentlength/><d:getlastmodified/></d:prop></d:propfind>")


def _dav_list(cfg: dict, url: str):
    """一层：[(href 的路径, 是不是目录, 大小, 修改时间)]（不含它自己）。"""
    raw = _request(cfg, url if url.endswith("/") else url + "/", "PROPFIND", PROPFIND,
                   {"Depth": "1", "Content-Type": "application/xml"})
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise RemoteError("WebDAV 回的不是目录列表（地址对吗？）")
    me = urllib.parse.unquote(urllib.parse.urlsplit(url).path).rstrip("/")
    out = []
    for resp in root.iter("{DAV:}response"):
        href = urllib.parse.unquote(urllib.parse.urlsplit(resp.findtext("{DAV:}href") or "").path)
        if not href or href.rstrip("/") == me:
            continue
        is_dir = resp.find(".//{DAV:}resourcetype/{DAV:}collection") is not None
        try:
            size = int(resp.findtext(".//{DAV:}getcontentlength") or 0)
        except ValueError:
            size = 0
        mtime = 0.0
        lm = resp.findtext(".//{DAV:}getlastmodified")
        if lm:
            try:
                mtime = datetime.strptime(lm.strip(), "%a, %d %b %Y %H:%M:%S %Z").timestamp()
            except ValueError:
                pass
        out.append((href.rstrip("/"), is_dir, size, mtime))
    return out


def _walk(list_dir, root: str, base_name):
    """逐层看：list_dir(path) → [(path, is_dir, size, mtime)]。最多 MAX_DEPTH 层、MAX_DIRS 个目录、SCAN_SECONDS 秒。"""
    out, todo, dirs, started, complete = [], [(root, 0)], 0, time.monotonic(), True
    while todo:
        path, depth = todo.pop(0)
        if dirs >= MAX_DIRS or time.monotonic() - started > SCAN_SECONDS:
            complete = False
            break
        dirs += 1
        for p, is_dir, size, mtime in list_dir(path):
            name = base_name(p)
            if is_dir:
                if _skip_dir(name):
                    continue
                if depth + 1 <= MAX_DEPTH:
                    todo.append((p, depth + 1))
                else:
                    complete = False
            elif _photo(name) and 2048 < size <= MAX_FILE:
                out.append((p, size, mtime))
    return out, complete


def _album_of(rel: str) -> str:
    """相对路径的第一层子文件夹名当相册名（和「网关上的文件夹」一样）。"""
    parts = [x for x in rel.split("/") if x]
    return parts[0] if len(parts) > 1 else ""


def _webdav_listing(cfg: dict) -> Listing:
    sp = urllib.parse.urlsplit(cfg["url"])
    root = urllib.parse.unquote(sp.path).rstrip("/") or ""
    origin = f"{sp.scheme}://{sp.netloc}"

    def list_dir(path):
        return _dav_list(cfg, origin + urllib.parse.quote(path + "/"))
    files, complete = _walk(list_dir, root, posixpath.basename)
    items = []
    for p, size, mtime in files:
        rel = p[len(root):].lstrip("/")
        items.append(Item(f"webdav:{rel}:{size}:{int(mtime)}", posixpath.basename(p), _album_of(rel), p, size, mtime))
    return Listing(items, complete)


# ---------------------------------------------------------------- SMB

def _smb(cfg: dict):
    smbm, _ = _nasmusic()
    smbclient = smbm._import_smbclient()
    try:
        host, port, share, sub = smbm._parse_smb_target(cfg["url"], resolve_dns=True)
    except Exception as e:  # noqa: BLE001 —— SmbError：地址不对、主机找不到
        raise RemoteError(str(e))
    kw = {"port": port, "connection_timeout": TIMEOUT}
    if cfg.get("user"):
        kw.update(username=cfg["user"], password=cfg.get("password") or "")
    return smbclient, host, share, sub, kw


def _smb_error(e: Exception) -> RemoteError:
    s = str(e)
    if "STATUS_LOGON_FAILURE" in s or "LOGON_FAILURE" in s:
        return RemoteError("SMB 账号或密码不对")
    if "STATUS_BAD_NETWORK_NAME" in s:
        return RemoteError("NAS 上没有这个共享文件夹")
    if "STATUS_OBJECT_NAME_NOT_FOUND" in s or "STATUS_OBJECT_PATH_NOT_FOUND" in s:
        return RemoteError("共享里没有这个文件夹")
    if "STATUS_ACCESS_DENIED" in s:
        return RemoteError("这个账号没有权限看这个文件夹")
    return RemoteError(f"SMB 出错：{s[:120]}")


def _smb_listing(cfg: dict) -> Listing:
    smbclient, host, share, sub, kw = _smb(cfg)
    base = f"\\\\{host}\\{share}"

    def full(rel):
        return base + ("\\" + rel.replace("/", "\\") if rel else "")

    def list_dir(rel):
        out = []
        try:
            for e in smbclient.scandir(full(rel), **kw):
                st = e.stat()
                out.append(((rel + "/" + e.name).lstrip("/"), e.is_dir(), int(st.st_size), float(st.st_mtime)))
        except Exception as e:  # noqa: BLE001 —— 子目录没权限：跳过，别的照样
            if not rel or rel == sub:
                raise _smb_error(e)
            return []
        return out
    files, complete = _walk(list_dir, sub, posixpath.basename)
    items = []
    for p, size, mtime in files:
        rel = p[len(sub):].lstrip("/") if sub else p
        items.append(Item(f"smb:{rel}:{size}:{int(mtime)}", posixpath.basename(p), _album_of(rel), p, size, mtime))
    return Listing(items, complete)


# ---------------------------------------------------------------- Immich

def _immich_api(cfg: dict, path: str):
    raw = _request(cfg, cfg["url"].rstrip("/") + "/api" + path)
    try:
        return json.loads(raw)
    except ValueError:
        raise RemoteError("Immich 回的不是 JSON（地址对吗？要填到端口为止，比如 http://192.168.1.10:2283）")


def immich_albums(cfg: dict) -> list:
    """Immich 里的相册（后台挑一个）：[{id, name, count}]。"""
    rows = _immich_api(cfg, "/albums")
    if not isinstance(rows, list):
        raise RemoteError("Immich 没给相册列表")
    return [{"id": a.get("id"), "name": str(a.get("albumName") or "")[:40], "count": int(a.get("assetCount") or 0)}
            for a in rows if isinstance(a, dict) and IMMICH_UUID.fullmatch(str(a.get("id") or ""))]


def _immich_listing(cfg: dict) -> Listing:
    if not cfg.get("album"):
        raise RemoteError("先选一个 Immich 相册")
    a = _immich_api(cfg, f"/albums/{cfg['album']}")
    if not isinstance(a, dict):
        raise RemoteError("Immich 没给这个相册")
    name = str(a.get("albumName") or "Immich")[:20]
    items = []
    for x in a.get("assets") or []:
        if not isinstance(x, dict) or x.get("type") != "IMAGE" or not IMMICH_UUID.fullmatch(str(x.get("id") or "")):
            continue
        when = x.get("localDateTime") or x.get("fileCreatedAt") or ""
        try:
            mtime = datetime.fromisoformat(str(when).replace("Z", "+00:00")).timestamp()
        except ValueError:
            mtime = 0.0
        items.append(Item(f"immich:{x['id']}", str(x.get("originalFileName") or "照片")[:80], name, x["id"], 0, mtime))
    return Listing(items, True)


# ---------------------------------------------------------------- 对外

def listing(cfg: dict) -> Listing:
    return {"smb": _smb_listing, "webdav": _webdav_listing, "immich": _immich_listing}[cfg["kind"]](cfg)


def fetch(cfg: dict, item: Item, dst: str) -> str:
    """把这张取到 dst（临时文件）。返回能交给 ffmpeg 的文件（HEIC 已转成 PNG）。"""
    if cfg["kind"] == "immich":
        data = _request(cfg, cfg["url"].rstrip("/") + f"/api/assets/{item.ref}/thumbnail?size=preview",
                        headers={"Accept": "image/*"}, limit=MAX_FILE)
    elif cfg["kind"] == "webdav":
        sp = urllib.parse.urlsplit(cfg["url"])
        data = _request(cfg, f"{sp.scheme}://{sp.netloc}" + urllib.parse.quote(item.ref), headers={"Accept": "*/*"},
                        limit=MAX_FILE)
    else:
        smbclient, host, share, _, kw = _smb(cfg)
        try:
            with smbclient.open_file(f"\\\\{host}\\{share}\\" + item.ref.replace("/", "\\"), mode="rb", **kw) as f:
                data = f.read(MAX_FILE + 1)
        except Exception as e:  # noqa: BLE001
            raise _smb_error(e)
        if len(data) > MAX_FILE:
            raise RemoteError("这张太大")
    with open(dst, "wb") as f:
        f.write(data)
    return heic_to_png(dst) if is_heif(data[:64]) else dst


def is_heif(head: bytes) -> bool:
    return len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis")


def heic_to_png(src: str, long_side: int = 2560) -> str:
    """HEIC → PNG（libheif 的 heif-thumbnailer，从主图按长边 long_side 渲染）。没有这个工具抛 RemoteError。"""
    out = src + ".png"
    try:
        r = subprocess.run(["heif-thumbnailer", "-s", str(long_side), "-p", src, out], capture_output=True, timeout=90)
    except FileNotFoundError:
        raise RemoteError("网关上没有 HEIC 解码工具（heif-thumbnailer）")
    except subprocess.TimeoutExpired:
        raise RemoteError("这张 HEIC 转太久了")
    if r.returncode or not os.path.isfile(out) or not os.path.getsize(out):
        raise RemoteError("这张 HEIC 转不了")
    return out


def heif_exif(path: str):
    """HEIC 里 EXIF 那段（TIFF，从 Exif\\0\\0 后面开始）；找不到给 b""。"""
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_FILE)
    except OSError:
        return b""
    for sig in (b"Exif\x00\x00MM\x00*", b"Exif\x00\x00II*\x00"):
        i = data.find(sig)
        if i >= 0:
            return data[i + 6:i + 6 + 128 * 1024]
    return b""
