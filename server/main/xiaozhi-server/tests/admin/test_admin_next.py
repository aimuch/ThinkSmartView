"""新后台（React + shadcn/ui，core/admin/next 构建到 static/next）：网关在 /admin/next 提供。
入口页不缓存、带安全头；assets 下带哈希的文件长期缓存；别的路径回入口页；路径跳不出 static/next；没构建时 404。"""
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from core.admin import admin_handler as ah


@pytest.fixture
async def client(tmp_path, monkeypatch):
    static = tmp_path / "static"
    (static / "next" / "assets").mkdir(parents=True)
    (static / "next" / "index.html").write_text('<!doctype html><div id="root"></div>', encoding="utf-8")
    (static / "next" / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (static / "secret.txt").write_text("no", encoding="utf-8")
    monkeypatch.setattr(ah, "STATIC_DIR", static)
    cfg = tmp_path / ".config.yaml"
    cfg.write_text("selected_module: {}\n", encoding="utf-8")
    app = web.Application()
    ah.AdminHandler({"selected_module": {}}, ws_server=None, config_path=cfg).register(app)
    async with TestClient(TestServer(app)) as c:
        c.static = static
        yield c


async def test_index_and_spa_fallback(client):
    for path in ("/admin/next", "/admin/next/", "/admin/next/devices"):
        r = await client.get(path)
        assert r.status == 200 and 'id="root"' in await r.text(), path
        assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Frame-Options"] == "DENY"


async def test_assets_are_cached_long(client):
    r = await client.get("/admin/next/assets/index-abc123.js")
    assert r.status == 200 and await r.text() == "console.log(1)"
    assert "immutable" in r.headers["Cache-Control"]
    assert (await client.get("/admin/next/assets/missing.js")).status == 404


async def test_cannot_escape_the_build_folder(client):
    for path in ("/admin/next/assets/../../secret.txt", "/admin/next/assets/%2e%2e/%2e%2e/secret.txt"):
        r = await client.get(path)
        assert r.status in (200, 404) and "no" != (await r.text()).strip(), path


async def test_not_built_yet(client):
    (client.static / "next" / "index.html").unlink()
    r = await client.get("/admin/next")
    assert r.status == 404 and "pnpm build" in await r.text()
