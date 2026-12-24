"""[xiaozhi-hub] 后台页面和它的脚本、样式：压缩好放在内存里，脚本样式长期缓存。

页面里引用的地址带内容摘要（/admin/ui/x.js?v=摘要）：文件变了地址就变，浏览器可以一直用存下的那份；
页面本身每次都问一声有没有变（ETag），没变只回 304。所以更新网关以后刷新一次就是新页面，脚本和页面总是配套的。
要的版本和现在的文件对不上（更新的一瞬间，旧页面来要脚本）就给现在的文件，但不让浏览器存。
"""
import gzip
import hashlib
import re
import threading
from pathlib import Path
from typing import NamedTuple

FOREVER = "public, max-age=31536000, immutable"
_REF = re.compile(r'((?:src|href)=")(/admin/ui/([a-z-]+\.(?:js|css)))(")')


class Asset(NamedTuple):
    body: bytes
    packed: bytes     # gzip 过的
    tag: str          # 内容摘要


_lock = threading.Lock()
_files = {}           # 路径 → (改动时间, 大小, Asset)
_page = {}            # 页面路径 → (用到的各文件的摘要, Asset)


def _asset(body: bytes) -> Asset:
    return Asset(body, gzip.compress(body, 9, mtime=0), hashlib.sha256(body).hexdigest()[:16])


def load(path: Path) -> Asset:
    """文件没变就用内存里的。"""
    st = path.stat()
    with _lock:
        old = _files.get(path)
        if old and old[:2] == (st.st_mtime_ns, st.st_size):
            return old[2]
        a = _asset(path.read_bytes())
        _files[path] = (st.st_mtime_ns, st.st_size, a)
        return a


def page(path: Path) -> Asset:
    """页面，里面的脚本和样式地址都带上内容摘要。"""
    raw = load(path)
    html = raw.body.decode("utf-8")
    tags = {m[3]: load(path.parent / "ui" / m[3]).tag for m in _REF.finditer(html)}
    want = (raw.tag, tuple(sorted(tags.items())))
    with _lock:
        old = _page.get(path)
        if old and old[0] == want:
            return old[1]
        a = _asset(_REF.sub(lambda m: f"{m[1]}{m[2]}?v={tags[m[3]]}{m[4]}", html).encode("utf-8"))
        _page[path] = (want, a)
        return a


def takes_gzip(accept: str) -> bool:
    """Accept-Encoding 里有没有 gzip（gzip;q=0 是不要）。"""
    for part in (accept or "").lower().split(","):
        name, _, q = part.strip().partition(";")
        if name.strip() == "gzip":
            return not re.fullmatch(r"\s*q=0(?:\.0*)?\s*", q)
    return False
