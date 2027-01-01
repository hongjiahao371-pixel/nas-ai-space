"""Store-only UI, permission choices and revocable extension access.

No app script, gallery or share API runs in the browser before an explicit choice.
The optional grant is local to this browser, and never replaces application auth.
"""
import hmac
import os
import json
import re
from pathlib import Path
import secrets
import time

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

import space_start

VERSION = "2027-01-01.1"
COOKIE = "nas_space_privacy"
LIFETIME = 30 * 86400
ROOT = Path(__file__).resolve().parent
LEGAL = ROOT / "legal"
NOTICES = Path("/usr/local/share/nas-ai-space/notices")
DOCUMENTS = ("privacy", "terms", "collected", "shared", "sdks")
HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                               "script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' data:; form-action 'none'",
}


def decorate(page, script):
    def edit(source, old, new):
        if source.count(old) != 1:
            raise RuntimeError("Store UI contract changed: " + old)
        return source.replace(old, new)

    settings = '<a class="store-settings" href="?privacy=settings">隐私设置</a>'
    report = '<a href="/legal/privacy#rights" rel="noopener" target="_blank">投诉与反馈</a>'
    links = '<div class="store-links">' + settings + report + '</div>'
    page = edit(page, '</head>', '<link rel="stylesheet" href="/legal/store.css?v=10"><script src="/legal/preferences.js" defer></script></head>')
    page = edit(page, '数据不出 NAS', '本地素材库')
    page = edit(page, '<div class="sidebar-foot">', '<div class="sidebar-foot">' + settings)
    page = edit(page, '<details id="tokenAdvanced">', links + '<details id="tokenAdvanced">')
    page = edit(page, '<div class="public-share-intro">', links + '<div class="public-share-intro">')
    page = edit(page, '<button class="secondary" id="openWorkspaceBranding"',
                settings + '<button class="secondary" id="openWorkspaceBranding"')
    page = edit(page, '<p class="capture-downloads">', '<p id="capturePermissionHint">创建密钥前请在' + settings +
                '中启用联网采集。仅访问有权使用的内容。</p><p class="capture-downloads">')
    page = edit(page, '<form class="ask-box"', '<p class="store-ai">回答由本地 AI 生成，请核实后使用。</p><form class="ask-box"')
    page, removed = re.subn(r'<article class="panel container-panel">.*?</article>', '', page, flags=re.S)
    if removed != 1:
        raise RuntimeError("Expected one container management panel")
    script = edit(script, "function showView(view, options = {}) {",
                  "function showView(view, options = {}) { if (view === 'people') view = 'library';")
    script = edit(script, "api('/api/people?limit=200')", "Promise.resolve({items: []})")
    script = edit(script, '<div class="artifact-content">', '<p class="store-ai">AI 生成内容，请核实后使用。</p><div class="artifact-content">')
    return page, script


class Choice:
    def __init__(self, main):
        self.main = main
        self.secret = main.settings.api_token.encode()
        if not self.secret:
            raise RuntimeError("Store runtime requires authentication")

    def sign(self, value):
        return hmac.digest(self.secret, ("privacy/" + VERSION + "/" + value).encode(), 'sha256').hex()

    @property
    def db(self):
        return self.main.state.database

    def init(self):
        with self.db.transaction() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS store_grants(
                id TEXT PRIMARY KEY, revision TEXT NOT NULL, expires INTEGER NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS store_capture(
                key_id INTEGER PRIMARY KEY REFERENCES project_capture_keys(id) ON DELETE CASCADE,
                grant_id TEXT NOT NULL REFERENCES store_grants(id) ON DELETE CASCADE)""")

    def selected(self, request):
        raw = request.cookies.get(COOKIE, "")
        value, _, sig = raw.rpartition(".")
        if not value or not sig.isascii() or not hmac.compare_digest(sig, self.sign(value)):
            return "", ""
        mode, deadline, grant = value.split(":")
        if int(deadline) <= time.time():
            return "", ""
        if mode == "capture" and not self.db.fetchone(
            "SELECT 1 FROM store_grants WHERE id=? AND revision=? AND expires>?", (grant, VERSION, int(time.time()))
        ):
            return "", ""
        return mode, grant

    def bind(self, conn, key_id, request):
        grant = getattr(request.state, "capture_grant", "")
        if not grant or not conn.execute("SELECT 1 FROM store_grants WHERE id=? AND revision=? AND expires>?",
                                        (grant, VERSION, int(time.time()))).fetchone():
            raise HTTPException(403, "请先在隐私设置中启用联网采集")
        conn.execute("INSERT INTO store_capture VALUES (?,?)", (key_id, grant))

    def check(self, key_id):
        if not self.db.fetchone("""SELECT 1 FROM store_capture c JOIN store_grants g ON g.id=c.grant_id
                                 WHERE c.key_id=? AND g.revision=? AND g.expires>?""",
                                (key_id, VERSION, int(time.time()))):
            raise HTTPException(403, "采集授权已失效，请在项目中重新授权")

    async def update(self, request, mode, grant):
        def response(status=200, **fields):
            return JSONResponse(fields, status_code=status, headers=HEADERS)

        if request.method == "GET":
            return response(mode=mode)
        # Permit TLS termination only with the exact public Host (including port).
        # Do not trust an arbitrary X-Forwarded-Host to resolve this comparison.
        origin = request.headers.get("origin")
        permitted = {str(request.base_url).rstrip("/"), "https://" + request.url.netloc}
        if (request.method != "POST" or request.headers.get("x-privacy-choice") != VERSION
                or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
                or (origin is not None and origin not in permitted)):
            return response(403, detail="请从本应用确认隐私设置")
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return response(415, detail="请选择处理范围")
        data = bytearray()
        async for chunk in request.stream():
            if len(chunk) + len(data) > 128:
                return response(413, detail="请求过大")
            data.extend(chunk)
        try:
            new = json.loads(data)["mode"]
        except (ValueError, KeyError, TypeError):
            new = None
        if new not in ("local", "capture", "withdraw"):
            return response(400, detail="请选择处理范围")
        now = int(time.time())
        deadline = now + LIFETIME
        identifier = secrets.token_hex(24) if new == "capture" else ""
        if new == "capture" and mode == "capture":
            return response(mode=mode)
        if grant or identifier:
            with self.db.transaction() as conn:
                conn.execute("""DELETE FROM project_capture_keys WHERE id IN (
                    SELECT key_id FROM store_capture c JOIN store_grants g ON g.id=c.grant_id
                    WHERE g.id=? OR g.expires<=? OR g.revision!=?)""", (grant, now, VERSION))
                conn.execute("DELETE FROM store_grants WHERE id=? OR expires<=? OR revision!=?", (grant, now, VERSION))
                if identifier:
                    conn.execute("INSERT INTO store_grants VALUES (?,?,?)", (identifier, VERSION, deadline))
        if new == "withdraw":
            result = response(mode="")
            session = request.cookies.get(self.main.SESSION_COOKIE)
            if session:
                self.db.delete_session(self.main.token_digest(session))
            for key in (COOKIE, self.main.SESSION_COOKIE, self.main.CSRF_COOKIE):
                result.delete_cookie(key, path="/")
            return result
        result = response(mode=new)
        value = f"{new}:{deadline}:{identifier}"
        result.set_cookie(COOKIE, value+"."+self.sign(value), max_age=LIFETIME, httponly=True,
                          secure=request.url.scheme == "https" or (origin or "").startswith("https://"), samesite="lax")
        return result


def legal_file(name):
    if name == "notices":
        import html
        files = "".join(f'<li><a href="/legal/notices/{html.escape(f.name)}">{html.escape(f.name)}</a></li>'
                        for f in sorted(NOTICES.glob("*")) if f.is_file())
        return HTMLResponse('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                            '<meta name="viewport" content="width=device-width,initial-scale=1">'
                            '<title>开源许可</title><h1>第三方组件和许可</h1><ul>'+files+'</ul></html>', headers=HEADERS)
    if name.startswith("notices/"):
        part = name[8:]
        if part and part.isascii() and "/" not in part and not part.startswith(".") and (NOTICES/part).is_file():
            return FileResponse(NOTICES/part, headers=HEADERS, media_type="text/plain")
    if name.removesuffix(".html") in DOCUMENTS:
        return FileResponse(LEGAL/(name.removesuffix(".html")+".html"), headers=HEADERS)
    if name in ("store.css", "choice.js", "preferences.js"):
        return FileResponse(LEGAL/name if (LEGAL/name).exists() else ROOT/name, headers=HEADERS)
    return JSONResponse({"detail":"页面不存在"},status_code=404,headers=HEADERS)


def create_app(expected):
    from app import main
    app = space_start.upk_app(expected, decorate=decorate)
    policy = Choice(main)
    main.state.capture_policy = policy
    from contextlib import asynccontextmanager
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original(application):
            policy.init()
            yield

    app.router.lifespan_context = lifespan

    @app.middleware("http")
    async def choose(request: Request, call_next):
        path = request.url.path
        if path.startswith("/legal/") and path != "/legal/choice":
            return legal_file(path[7:])
        if path in ("/api/health", "/api/ready"):
            return await call_next(request)
        if path.startswith("/api/capture/") and path != "/api/capture/extension":
            # Extension clients authenticate with an explicitly bound 7-day key.
            return await call_next(request)
        # A pre-authorized library read key is not a browser login. Keep the
        # original per-route and per-library checks inside require_auth.
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-api-token", "")
        if token.startswith("ais_read_") and main.allowed_request(request.method, path.rstrip("/")):
            return await call_next(request)
        mode, grant = policy.selected(request)
        if path == "/legal/choice":
            return await policy.update(request, mode, grant)
        if not mode or request.query_params.get("privacy") == "settings":
            if request.method == "GET" and not path.startswith("/api/"):
                choice = LEGAL/"choice.html" if (LEGAL/"choice.html").exists() else ROOT/"choice.html"
                return FileResponse(choice, headers=HEADERS)
            return JSONResponse({"detail":"请先选择本地处理或启用联网采集"},status_code=403,headers=HEADERS)
        if path.startswith(("/api/ops/containers","/api/people","/api/faces/")):
            return JSONResponse({"detail":"此安装包未启用该组件"},status_code=404,headers=HEADERS)
        if mode == "capture":
            request.state.capture_grant = grant
        elif path == "/api/capture/extension" or (path.rstrip("/").endswith("/capture-keys") and request.method == "POST"):
            return JSONResponse({"detail":"请先在隐私设置中启用联网采集"},status_code=403,headers=HEADERS)
        reply = await call_next(request)
        if reply.headers.get("content-type", "").startswith("text/html"):
            reply.headers["Cache-Control"] = "private, no-store"
        return reply

    return app


if __name__ == "__main__":
    producer = LEGAL / "producer.txt"
    if producer.is_file():
        os.environ["NAS_AI_CONTENT_PRODUCER"] = producer.read_text().strip()
    if os.getenv("NAS_AI_STORE_BUILD") != "1":
        raise SystemExit("Missing store configuration")
    space_start.main(store_factory=create_app)
