"""Entrypoint for UGOS only. Run as app (default) or with the argument indexer."""
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time


DATA = Path("/app/data")
WRITABLE = (DATA, Path("/uploads"), Path("/recycle"))
UID = GID = 1000


def prepare_user(indexer):
    # The three private bind mounts already exist. Never walk into them, touch
    # /library, or give the indexer access to change mount ownership.
    if os.geteuid() == 0:
        if not indexer:
            for directory in WRITABLE:
                info = directory.lstat()
                if not stat.S_ISDIR(info.st_mode):
                    raise RuntimeError(f"需要独立的应用数据目录 {directory}")
                if (info.st_uid, info.st_gid) != (UID, GID):
                    os.chown(directory, UID, GID, follow_symlinks=False)
        # Derive only the supplementary groups of explicitly mapped devices.
        # Never change the permissions of the host's character devices.
        nodes = ()
        if not indexer and os.getenv("NAS_AI_RKNN") == "auto":
            nodes = ("dri/renderD129", "dri/card1", "dma_heap/system")
        elif not indexer and os.getenv("NAS_AI_INTEL_CLASSIFIER") == "auto":
            nodes = ("dri/renderD128",)
        groups = set()
        for name in nodes:
            path = Path("/dev") / name
            if path.exists():
                info = path.lstat()
                if stat.S_ISCHR(info.st_mode) and info.st_gid:
                    groups.add(info.st_gid)
        os.setgroups(sorted(groups))
        os.setgid(GID)
        os.setuid(UID)
    if os.geteuid() != UID or os.getegid() != GID:
        raise RuntimeError("应用需要以 UID 1000 和 GID 1000 运行")
    if not indexer:
        for directory in WRITABLE:
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchmod(fd, 0o700)
            finally:
                os.close(fd)


def system_token(data):
    path = data / ".system-token"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as out:
            # NAS shares may supply inheritable ACLs. Tighten the new inode
            # before writing the secret, regardless of the default mask.
            os.fchmod(out.fileno(), 0o600)
            out.write(secrets.token_hex(36).encode("ascii"))
            out.flush()
            os.fsync(out.fileno())
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(src.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise RuntimeError("应用系统令牌的文件类型或权限异常")
        value = src.read(73)
    if not re.fullmatch(rb"[a-f0-9]{72}", value):
        raise RuntimeError("应用系统令牌文件内容异常")
    return value.decode("ascii")


def setup_digest(password):
    if not 8 <= len(password) <= 512 or not password.strip() or "\r" in password or "\n" in password:
        raise RuntimeError("请在绿联应用中心填写 8 到 512 位的管理员密码")
    return hashlib.sha256(password.encode("utf-8")).digest()


def load_ops_key(path, wait=15):
    """Read once during privileged startup, before the UID change. Never export it."""
    deadline = time.monotonic() + wait
    while True:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            break
        except FileNotFoundError:
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.15)
        except OSError:
            return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1
                or stat.S_IMODE(st.st_mode) != 0o400):
            return None
        key = f.read(65)
    return key.decode("ascii") if re.fullmatch(rb"[0-9a-f]{64}", key) else None


def upk_app(expected, ops_key=None, *, decorate=None):
    from fastapi import HTTPException, Request, Response
    from fastapi.responses import HTMLResponse
    from fastapi.routing import APIRoute
    from app import main

    # Browser cookies are scoped by host, not by port. Keep the existing
    # Docker installation logged in when using the UPK on the same NAS.
    main._UPK_OPS_KEY = ops_key
    main.SESSION_COOKIE = "nas_ai_upk_session"
    main.CSRF_COOKIE = "nas_ai_upk_csrf"

    def bootstrap(payload: main.BootstrapRequest, request: Request, response: Response):
        if not main.state.database.bootstrap_required():
            raise HTTPException(409, "管理员账号已经初始化，请直接登录")
        # Count rejected claims against the original five-attempt budget.
        # Successful claims go through the upstream validation and limiter.
        key = main._public_rate_key(request, "bootstrap")
        limit = (main.BOOTSTRAP_ATTEMPTS, main.PUBLIC_RATE_LIMIT_LOCK, key, 5, 600)
        retry = main._rate_retry_after(*limit)
        if retry:
            raise HTTPException(429, "初始化尝试过于频繁，请稍后重试", headers={"Retry-After": str(retry)})
        if not hmac.compare_digest(expected, hashlib.sha256(payload.password.encode("utf-8")).digest()):
            main._record_rate_attempt(*limit)
            raise HTTPException(403, "密码不匹配，请输入安装时在绿联应用中心填写的管理员密码")
        return main.bootstrap_owner(payload, request, response)

    # Override only the UPK process routes. Do not write to the read-only
    # application image or change the upstream sign-in and logout handlers.
    index_path = main.STATIC_DIR / "index.html"
    js_path = main.STATIC_DIR / "app.js"
    script = js_path.read_text(encoding="utf-8")
    if "nas_ai_csrf=" not in script:
        raise RuntimeError("请检查 UPK 登录脚本与应用版本是否匹配")
    page = index_path.read_text(encoding="utf-8")
    if decorate is not None:
        page, script = decorate(page, script)
    script = script.replace("nas_ai_csrf=", main.CSRF_COOKIE + "=").encode("utf-8")
    revision = hashlib.sha256(script).hexdigest()[:12]
    page = page.replace("设置管理员密码<input", "安装时填写的管理员密码<input")
    page = page.replace("至少 8 位。该账号拥有系统、资料来源和用户管理权限。",
                        "请输入在绿联应用中心安装时填写的密码。以后用此账号和密码登录。")
    page = re.sub(r"/assets/app\.js\?v=[\w.-]+", "/assets/app.js?v=upk-" + revision, page)

    def html():
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    def js():
        return Response(script, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    def frontend(path: str = ""):
        response = main.frontend(path)
        if Path(response.path) == index_path:
            return html()
        if Path(response.path) == js_path:
            return js()
        return response

    routes = main.app.router.routes
    # Fail at startup if the upstream route layout is no longer compatible.
    claim, = [r for r in routes if getattr(r, "endpoint", None) is main.bootstrap_owner]
    web, = [r for r in routes if getattr(r, "endpoint", None) is main.frontend]
    if claim.path != "/api/auth/bootstrap" or claim.methods != {"POST"}:
        raise RuntimeError("管理员初始化接口不匹配")
    routes[routes.index(claim)] = APIRoute(claim.path, bootstrap, methods=["POST"], status_code=201)
    routes[routes.index(web)] = APIRoute(web.path, frontend, methods=["GET"])
    routes[:0] = [APIRoute("/assets/app.js", js, methods=["GET"]),
                  APIRoute("/assets/index.html", html, methods=["GET"])]
    return main.app


def main(*, store_factory=None):
    if sys.argv[1:] not in ([], ["indexer"]):
        raise SystemExit("Usage: space_start.py [indexer]")
    indexer = bool(sys.argv[1:])
    os.umask(0o077)
    password = os.environ.pop("NAS_AI_SETUP_PASSWORD", "")
    expected = None if indexer else setup_digest(password)
    del password
    os.environ.pop("NAS_AI_API_TOKEN", None)
    ops_key = None if indexer or store_factory else load_ops_key("/run/nas-ai-space-upk/client.key")
    prepare_user(indexer)
    os.chdir("/app")
    sys.path.insert(0, "/app")
    os.environ.update(HOME="/tmp", NAS_AI_DATA_DIR=str(DATA), NAS_AI_UPLOAD_ROOT="/uploads",
                      NAS_AI_RECYCLE_ROOT="/recycle", NAS_AI_SCAN_ROOT="/library",
                      NAS_AI_SCAN_ROOTS="", NAS_AI_MUTATION_ROOTS="", NAS_AI_ALLOW_QUERY_TOKEN="false")
    if indexer:
        from app.services.multimodal_worker import main as run_indexer
        run_indexer()
    else:
        os.environ["NAS_AI_API_TOKEN"] = system_token(DATA)
        import uvicorn
        app = store_factory(expected) if store_factory else upk_app(expected, ops_key)
        if os.getenv("NAS_AI_INTEL_CLASSIFIER") == "auto":
            import threading
            from app.services.rknn import prepare_intel
            threading.Thread(target=prepare_intel, name="intel-prepare", daemon=True).start()
        uvicorn.run(app, host="0.0.0.0", port=8000, workers=1,
                    proxy_headers=True, server_header=False, access_log=False)


if __name__ == "__main__":
    main()
