"""Reproduce public screenshots with original demo artwork and an isolated app.

Run from the repository root with its Python dependencies, Playwright and FFmpeg.
Only the local test instance is used. Its data, sessions and links are ephemeral.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import os
import socket
import subprocess
import sys
from contextlib import contextmanager
import secrets
import tempfile
import time
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
NAMES = "春山 霜林 远山 晴沙 碧湖 云岫 寻溪 日暮 鹭洲 月升 晚风 归帆 桂雨 晨光 松风 岛屿 静海 霞影 林间 秋色".split()
PALETTES = (
    "5592bb fff1ca fff7d0 9ac5be 5d9eaa 29788c 15516f 133653",
    "ef9b6a ffe2aa fff5c4 f4ab72 c96c50 993f3e 542e48 2d263f",
    "316485 ddebe0 ffe1a4 90bdc3 5997a8 357187 245464 162e43",
    "6c729f ffe0c9 ffecb6 cca39a a77e94 775e85 483f69 232745",
    "87ae9c f9edbc fff6d9 afc497 76aa91 41877e 205458 13393f",
    "284163 b4ced7 fbf9eb 97bbc7 6f95af 426985 234761 122842",
)


def store_factory():
    """Start the same application and consent flow as the store image."""
    sys.path[:0] = [str(HERE.parent), str(ROOT / "upk" / "entry")]
    from space_start import setup_digest
    from store_boot import create_app

    return create_app(setup_digest(os.environ.pop("NAS_AI_SETUP_PASSWORD")))


@contextmanager
def private_app(work):
    directory = work / "library"
    directory.mkdir()
    password = secrets.token_urlsafe(24)
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAS_AI_")}
    env.update(
        PYTHONPATH=os.pathsep.join((str(ROOT), str(HERE))), PYTHONDONTWRITEBYTECODE="1",
        NAS_AI_STORE_BUILD="1", NAS_AI_SETUP_PASSWORD=password, NAS_AI_API_TOKEN=secrets.token_hex(32),
        NAS_AI_DATA_DIR=str(work / "data"), NAS_AI_SCAN_ROOT=str(directory),
        NAS_AI_UPLOAD_ROOT=str(work / "uploads"), NAS_AI_RECYCLE_ROOT=str(work / "recycle"),
        NAS_AI_MULTIMODAL_ENABLED="false", NAS_AI_AUTO_INDEX_ENABLED="false", NAS_AI_WATCH_ENABLED="false",
        NAS_AI_QDRANT_URL="http://127.0.0.1:1", NAS_AI_INTERNAL_INDEX_CONTROLLER="true",
        NAS_AI_AUTOMATIC_BACKUP_ENABLED="false", NAS_AI_OPS_URL="", NO_PROXY="*", no_proxy="*",
        NAS_AI_FACE_DETECTION_MODEL=str(work / "disabled"), NAS_AI_FACE_RECOGNITION_MODEL=str(work / "disabled"),
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        args = [sys.executable, "-m", "uvicorn", "capture:store_factory", "--factory",
                "--fd", str(sock.fileno()), "--no-access-log", "--log-level", "warning"]
        with (work/"server.log").open("wb") as log:
            proc = subprocess.Popen(args, cwd=ROOT, env=env, pass_fds=[sock.fileno()],
                                    stdout=log, stderr=log)
        try:
            with httpx.Client(base_url=base, trust_env=False, timeout=15) as client:
                for _ in range(150):
                    if proc.poll() is not None:
                        raise RuntimeError("Store service stopped unexpectedly")
                    try:
                        if client.get("/", timeout=1).is_success:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(.1)
                else:
                    raise TimeoutError("No local store response")
                yield client, base, directory, password
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def artwork(i):
    """Original geometric study printed to a local file for the library to index."""
    rng = random.Random(751 + i)
    top, base, sun, *layers = ["#" + x for x in PALETTES[i % len(PALETTES)].split()]
    x = rng.choice((290, 480, 740, 925))
    y = rng.randint(150, 270)
    parts = [f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 800">
      <defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
      <stop stop-color="{top}"/><stop offset=".64" stop-color="{base}"/></linearGradient></defs>
      <rect width="1280" height="800" fill="url(#sky)"/>
      <circle fill="{sun}" cx="{x}" cy="{y}" r="{rng.randint(70,125)}"/>''']
    for k in range(6):
        xx = 1280-x+rng.randrange(-125,125)
        yy = y + rng.randrange(-65, 68)
        parts.append(f'<path d="M{xx} {yy}q9 -1 15 7 q4 -9 14 -12 q-11 7 -13 17Z" fill="{layers[-2]}"/>')
    lake = (i // 3) % 2 == 1
    for j, color in enumerate(layers):
        depth = 295 + j * 88
        if lake and j == 3:
            parts.append(f'<rect x="0" y="528" width="1280" height="278" fill="{layers[1]}"/>')
            for k in range(185):
                w = rng.randrange(5, 100)
                xx = x + rng.gauss(0, 85) - w / 2
                yy = rng.randrange(528, 788)
                parts.append(f'<path d="M{xx:.0f} {yy} h{w}" stroke="{sun}" opacity=".47" stroke-width="2"/>')
            sx = 1130-x//2 if x < 650 else 245
            parts.append(f'<path d="M{sx} 620 h94 l-11 10 h-74Z" fill="{layers[-1]}"/>')
            parts.append(f'<path d="M{sx+40} 500v111h-40ZM{sx+45} 528v83h39Z" fill="{sun}"/>')
        slope = rng.randrange(-135, 135)
        points = []
        for a in range(-120, 1401, 120):
            b = depth + int((a-640)*slope/640) + rng.randrange(-100, 92)
            if j == 4:
                b += 52
            if lake and j >= 3:
                b = int(830 - (abs(a - x) ** 1.4) / 100) + rng.randrange(-25, 26)
            points.append((a, b))
        contour = []
        for (a, b), (c, d) in zip(points, points[1:]):
            for xx in range(a, c, 5):
                yy = b + (d-b)*(xx-a)/(c-a) + rng.randrange(-5, 6)
                contour.append(f'{xx} {yy:.0f}')
                if j >= 3 and rng.random() < .46:
                    h = rng.randrange(22, 52) if j == 3 else rng.randrange(40, 126)
                    w = h // 7
                    parts.append(f'<path d="M{xx} {yy-h:.0f} l{w} {h+18}h-{2*w}Z" fill="{color}"/>')
        parts.append(f'<polygon fill="{color}" points="{" ".join(contour)} 1380 935 -120 935"/>')
    return "".join(parts) + "</svg>"


def populate(browser, client, directory, password):
    def request(method, path, **kwargs):
        r = client.request(method, "/api/" + path, **kwargs)
        if not r.is_success:
            raise RuntimeError([method, path, r.status_code, r.text[:90]])
        return r.json()

    def add(endpoint, **obj):
        return request("POST", endpoint, json=obj)

    token = add("auth/bootstrap", username="studio", display_name="山海工作室",
                password=password)["token"]
    client.headers["Authorization"] = "Bearer " + token
    sheet = browser.new_page(viewport={"width": 1280, "height": 800})
    for i, name in enumerate(NAMES):
        sheet.set_content('<!doctype html><body style="margin:0">' + artwork(i) + '</body>')
        sheet.screenshot(path=directory / f"{name}.png")
    sheet.close()
    libraries = request("GET", "libraries")
    library = next((entry for entry in libraries if Path(entry["path"]).resolve() == directory.resolve()), None)
    if library is None:
        library = add("libraries", name="插画作品", path=str(directory))
    add(f'libraries/{library["id"]}/discover')
    for _ in range(100):
        rows = request("GET", "files")["items"]
        images = {Path(item["name"]).stem: item["id"] for item in rows if item["kind"] == "image"}
        if len(images) == len(NAMES):
            break
        time.sleep(.15)
    assert set(images) == set(NAMES)
    for name, color in [("冬日邮局", "#7F6FB4"), ("四季配色手册", "#BD7345")]:
        study = add("projects", name=name, color=color)["id"]
        for sample in NAMES[12:16] if name == "冬日邮局" else NAMES[16:]:
            add(f"projects/{study}/assets", title=sample, file_id=images[sample])
    project = add("projects", name="山海图册", description="第一辑 · 封面及内页选稿", color="#297d7d")["id"]
    prefix = f"projects/{project}"
    folders = [add(prefix+"/folders", name=name)["id"] for name in ("封面候选", "内页插图")]
    statuses = request("GET", prefix)["statuses"]
    assets = []
    for i, name in enumerate(NAMES[:12]):
        folder = folders[int(i < 8)]
        asset = add(prefix+"/assets", file_id=images[name], folder_id=folder, title=name)
        path = "assets/" + str(asset["id"])
        request("PUT", path, json=dict(title=name, folder_id=folder, rating=5-i%3,
                                        status=statuses[i % len(statuses)]["key"]))
        request("PATCH", prefix+"/assets/batch", json=dict(
            asset_ids=[asset["id"]], add_tags=["湖泊" if (i//3)%2 else "山林", "插画"]))
        assets.append(asset["id"])
    focus = assets[-1]
    add(f"assets/{focus}/comments", body="保留这版的层次，封面试一下竖版构图。")
    add(f"assets/{focus}/comments", body="这里的留白适合放书名。", comment_type="point", x=.19, y=.17)
    share = add(prefix+"/shares", name="山海图册 · 初选", can_download=False,
                brand_name="山海工作室", brand_color="#227D7F",
                layout="grid", visible_fields=["tags", "rating"], editable_fields=["rating"])
    return token, project, focus, share


def capture(browser, client, base, directory, password, output, width, height):
    problems, pictures = [], []

    def guard(route):
        if route.request.url.startswith((base + "/", "data:", "blob:")):
            route.continue_()
        else:
            problems.append("external request")
            route.abort()

    def new_page():
        tab = browser.new_page(viewport={"width": width, "height": height}, color_scheme="light")
        tab.set_default_timeout(12000)
        tab.route("**/*", guard)
        tab.on("pageerror", lambda _: problems.append("page error"))
        tab.on("response", lambda r: problems.append((urlsplit(r.url).path[:27] if "/api/auth/" in r.url else "other", r.status))
               if r.status >= 400 else None)
        return tab

    def save(tab, name, selector):
        expect(tab.locator(selector).first).to_be_visible()
        tab.wait_for_function("""selector => {
            const items = [...document.querySelectorAll(selector)]
              .filter(i => {const r = i.getBoundingClientRect();
                 return r.bottom > 0 && r.top < innerHeight && r.width > 0});
            return items.length && items.every(i => i.complete && i.naturalWidth > 0);
        }""", arg=selector)
        tab.evaluate("document.fonts.ready")
        tab.wait_for_timeout(500)
        assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
        visible = tab.locator("body").inner_text()
        assert not re.search(r"/Users/|/private/|/var/folders|127\.0\.0\.1|192\.168\.|[a-f0-9]{32,}", visible)
        assert token not in visible and share["token"] not in visible and not problems, problems
        filename = name+".png"
        content = tab.screenshot(path=output / filename, animations="disabled")
        pictures.append(dict(file=filename, sha256=sha256(content).hexdigest(), bytes=len(content)))
        print(name, len(content), flush=True)

    app = new_page()
    app.goto(base)
    app.locator("#localMode").click()
    expect(app.locator("#bootstrapForm")).to_be_visible()
    for cookie in app.context.cookies():
        client.cookies.set(cookie["name"], cookie["value"])
    token, pid, focus, share = populate(browser, client, directory, password)
    app.reload()
    form = app.locator("#loginForm")
    expect(form).to_be_visible()
    # The workspace first asks whether an existing session can be restored.
    assert problems == [("/api/auth/me", 401)], problems
    problems.clear()
    form.locator("[name=username]").fill("studio")
    form.locator("[name=password]").fill(password)
    form.locator("button.primary").click()
    expect(app.locator(".workspace-pill i")).to_have_text("OWNER")
    expect(app.locator("#toast.show")).not_to_be_visible()
    expect(app.locator(".sidebar-foot .store-settings")).to_be_visible()
    expect(app.locator(".app-shell .privacy-pill")).to_have_text("本地素材库")
    save(app, "01-home", "#dailyFiles img")
    app.goto(base + "/#library")
    save(app, "02-library", "#libraryResults img")
    app.goto(f"{base}/#project?project={pid}")
    expect(app.locator("#projectAssets .asset-card")).to_have_count(12)
    save(app, "03-project", "#projectAssets img")
    app.locator(f"#projectAssets [data-asset='{focus}'] h3").click()
    save(app, "04-review", "#reviewCanvas img")
    guest = new_page()
    guest.goto(base + share["url"])
    if guest.locator("#localMode").count():
        guest.locator("#localMode").click()
    cards = guest.locator(".public-asset")
    expect(cards).to_have_count(12)
    expect(guest.locator(".public-download a")).to_have_count(0)
    expect(guest.locator("#publicAssets")).not_to_contain_text("保留这版的层次")
    for i, rating in enumerate([5, 4, 5]):
        card = cards.nth(i)
        card.locator(f'[data-public-rate="{rating}"]').click()
        expect(guest.locator("#publicPickProgress")).to_contain_text(f"已评 {i+1}/12")
    form = cards.first.locator("[data-public-comment-form]")
    form.locator("[name=guest_name]").fill("图册编辑")
    form.locator("[name=body]").fill("封面选这张，保留远处的帆船。")
    with guest.expect_response(lambda r: r.url.endswith("/comments")) as reply:
        form.locator("button.primary").click()
    assert reply.value.ok
    expect(cards.first.locator("[data-public-review]")).to_contain_text("封面选这张")
    guest.reload()
    expect(guest.locator("#publicPickProgress")).to_contain_text("已评 3/12")
    expect(cards.first.locator("[data-public-review]")).to_contain_text("封面选这张")
    guest.evaluate("window.scrollTo(0,0)")
    save(guest, "05-selection", ".public-asset img")
    assert not problems, problems
    client.put(f"/api/shares/{share['id']}/enabled?enabled=false").raise_for_status()
    result = client.post(f"/api/public/shares/{share['token']}", json={})
    assert result.status_code == 404
    return dict(entry="store_boot.create_app", choice="local", unauthenticated=401,
                guest={"ratings": 3, "comments": 1, "downloads": False, "revoked": 404}, viewport=[width, height], media=len(NAMES), errors=problems, images=pictures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--width", type=int, default=1600)
    parser.add_argument("--height", type=int, default=1000)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=args.output) as scratch, sync_playwright() as pw:
        work = Path(scratch).resolve()
        with private_app(work) as (api, url, lib, password):
            b = pw.chromium.launch(executable_path=args.chromium, args=["--disable-background-networking"])
            try:
                record = capture(b, api, url, lib, password, args.output, args.width, args.height)
            finally:
                b.close()
    (args.output/"evidence.json").write_text(json.dumps(record, indent=2)+"\n")
