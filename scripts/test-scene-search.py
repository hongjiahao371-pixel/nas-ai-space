"""Exercise text-to-image, page, video and reference search against local model and Qdrant."""
import argparse
import base64
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import sys
import tempfile
import time

import httpx
from PIL import Image
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
private_app = runpy.run_path(str(ROOT / "scripts/test-audio-review-cues.py"))["private_app"]


def test(args, work, collection):
    from app.config import Settings
    from app.database import Database
    from app.services.multimodal import MultimodalService

    env = dict(NAS_AI_MULTIMODAL_ENABLED="true", NAS_AI_MULTIMODAL_URL=args.model,
               NAS_AI_MULTIMODAL_QUERY_URL="", NAS_AI_MULTIMODAL_COLLECTION=collection,
               NAS_AI_QDRANT_URL=args.qdrant, NAS_AI_QDRANT_COLLECTION=collection + "_text")
    with private_app(work, extra_env=env) as (client, base, library):
        def api(method, path, **kwargs):
            r = client.request(method, path, timeout=90, **kwargs)
            r.raise_for_status()
            return r.json()

        token = api("POST", "/api/auth/bootstrap", json={
            "username": "editor", "display_name": "剪辑", "password": secrets.token_urlsafe(24),
        })["token"]
        client.headers["Authorization"] = "Bearer " + token
        client.cookies.clear()
        pid = api("POST", "/api/projects", json={"name": "秋季发布会"})["id"]
        source = library / "campaign"
        source.mkdir()
        for i, color in enumerate(("red", "blue", "green")):
            Image.new("RGB", (480, 320), color).save(source / f"DSC_00{i}.jpg")
        Image.new("RGB", (300, 200), "blue").save(source / "layout.pdf", save_all=True,
            append_images=[Image.new("RGB", (300, 200), "red")])
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=red:s=480x320:r=25:d=2", "-c:v", "libx264", "-threads", "1",
                        str(source / "B001.mp4")], check=True)
        lid = api("POST", "/api/libraries", json={"path": str(source), "name": "试拍"})["id"]
        tid = api("POST", f"/api/libraries/{lid}/discover")["task_id"]
        for _ in range(150):
            task = next(t for t in api("GET", "/api/tasks") if t["id"] == tid)
            if task["status"] == "completed":
                break
            time.sleep(.1)
        else:
            raise RuntimeError(task["status"])
        from unittest.mock import patch
        with patch.dict(os.environ, {**env, "NAS_AI_DATA_DIR": str(work / "data"),
                                     "NAS_AI_SCAN_ROOT": str(library)}, clear=True):
            cfg = Settings.from_env()
        db = Database(cfg.database_path)
        service = MultimodalService(cfg)
        rows = db.fetchall("SELECT * FROM files WHERE library_id=? ORDER BY name", [lid])
        assert len(rows) == 5
        for row in rows:
            if row["name"] != "DSC_002.jpg":
                asset = api("POST", f"/api/projects/{pid}/assets", json={"file_id": row["id"]})
                if row["name"] == "DSC_001.jpg":
                    api("PATCH", f"/api/projects/{pid}/assets/batch", json={
                        "asset_ids": [asset["id"]], "rating": 5, "add_tags": ["备选", "蓝色"]})
            print("index", row["name"], service.index_file(row), flush=True)

        def find(query, kind):
            result = api("GET", "/api/search", params={"scene": "true", "q": query,
                         "kind": kind, "project_id": pid})
            print(query, kind, [(r["name"], r["match_page"], r["match_time"], round(r["score"], 3))
                                for r in result["results"]], flush=True)
            return result["results"][0]

        for row in rows:
            if row["kind"] not in ("image", "document"):
                continue
            for pg in ([1, 2] if row["kind"] == "document" else [None]):
                assert service.indexed_reference(row, pg) is not None
                start = time.perf_counter()
                similar = api("GET", f"/api/files/{row['id']}/visual-similar",
                              params={"kind": "image", **({"page": pg} if pg else {})})
                elapsed = round((time.perf_counter() - start) * 1000, 1)
                assert similar["multimodal"] and similar["results"]
                assert all(item["id"] != row["id"] for item in similar["results"])
                print("PASS indexed reference", row["name"], pg, elapsed, "ms")
                if pg:
                    name = "DSC_001.jpg" if pg == 1 else "DSC_000.jpg"
                    assert similar["results"][0]["name"] == name
                    album = api("POST", "/api/smart-albums", json={
                        "query": "设计稿", "name": f"第 {pg} 页", "kind": "image",
                        "filters": {"source_id": row["id"], "source_page": pg, "file_extensions": ".JPG",
                                    "project_id": pid, "min_score": .95}})
                    items = api("GET", f"/api/smart-albums/{album['id']}/items")
                    assert [item["name"] for item in items["results"]] == [name]
                    print("PASS reference page, format, score and project", pg)

        for q, name, num in [("纯红色的背景", "DSC_000.jpg", 2), ("纯蓝色的背景", "DSC_001.jpg", 1)]:
            assert find(q, "image")["name"] == name
            assert find(q, "document")["match_page"] == num
        assert find("纯红色的背景", "video")["match_time"] is not None
        filters = {"scene": True, "project_id": pid}
        album = api("POST", "/api/smart-albums", json={
            "query": "纯蓝色的背景", "name": "蓝色背景", "kind": "image", "filters": filters})
        saved = api("GET", f"/api/smart-albums/{album['id']}/items")
        assert saved["results"][0]["name"] == "DSC_001.jpg" and len(saved["results"]) == 2
        print("PASS saved scoped album")
        with sync_playwright() as pw:
            for name in (["chromium"] if not args.firefox else ["chromium", "firefox"]):
                browser = getattr(pw, name).launch(**({"executable_path": args.chromium} if name == "chromium" else {}))
                try:
                    check_browser(browser, base, pid, token, source, args.output, name)
                finally:
                    browser.close()


def check_browser(browser, base, pid, token, source, output, name):
    page = browser.new_page(viewport={"width": 1380, "height": 900})
    expect.set_options(timeout=40000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", lambda r: print("request",r.status,r.url.split("?")[0].split("/api/")[-1],flush=True) if "/visual-similar" in r.url or "/api/search" in r.url else None)
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
        localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    page.goto(f"{base}/#project?project={pid}")
    get = page.locator
    get("#projectAssetSearch input").fill("纯蓝色的背景")
    get("#projectKindFilter").select_option("image")
    if not get("#projectAssetFilters").is_visible():
        get("#toggleProjectAssetFilters").click()
    get("#projectAssetFilters [name=tags]").fill("备选, 蓝色")
    get("#projectAssetFilters [name=min_rating]").select_option("5")
    get("#searchProjectScene").click()
    expect(get("#searchScene")).to_have_attribute("aria-pressed", "true")
    expect(get("#visualProjectFilter")).to_have_value(str(pid))
    cards = get("#searchResults [data-file]")
    expect(get("#clearProjectRules")).to_be_visible()
    expect(cards).to_have_count(1, timeout=30000)
    expect(cards.first).to_contain_text("DSC_001.jpg")
    scoped_label = "只看项目入围素材 " + name
    get("#saveSmartAlbum").click()
    get("#dialogInput").fill(scoped_label)
    get("#dialogConfirm").click()
    expect(get("#toast")).to_contain_text("智能相册已保存")
    page.goto(base + "/#albums")
    get("#smartAlbumList [data-smart-album]").filter(has_text=scoped_label).click()
    expect(get("#smartAlbumDetail [data-file]")).to_have_count(1)
    get("[data-use-smart-album]").click()
    expect(get("#clearProjectRules")).to_be_visible()
    expect(cards).to_have_count(1)
    get("#clearProjectRules").click()
    expect(get("#clearProjectRules")).to_be_hidden()
    expect(cards).to_have_count(2, timeout=30000)
    expect(cards.first).to_contain_text("DSC_001.jpg")
    page.screenshot(path=output / f"scene-{name}.png")
    get("#minimumMatch").select_option("0.7")
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text("DSC_001.jpg")
    get("#minimumMatch").select_option("")
    expect(cards).to_have_count(2)
    get('#searchWorkbench [data-wb-layout="list"]').click()
    expect(get('#searchResults .result-row')).to_have_count(2)
    cards.first.locator("[data-find-similar]").click()
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text("DSC_000.jpg")
    expect(get("#mainSearchInput")).to_have_value("相似于：DSC_001.jpg")
    get("#searchCriteria summary").click()
    extensions = get("#searchCriteria [data-media-field=file_extensions]")
    extensions.fill("png")
    extensions.press("Tab")
    expect(cards).to_have_count(0)
    extensions.fill(".JPG")
    extensions.press("Tab")
    expect(cards).to_have_count(1)
    page.screenshot(path=output / f"criteria-{name}.png")
    label = "相似照片 " + name
    get("#saveSmartAlbum").click()
    get("#dialogInput").fill(label)
    get("#dialogConfirm").click()
    expect(get("#toast")).to_contain_text("智能相册已保存")
    page.goto(base + "/#albums")
    get("#smartAlbumList [data-smart-album]").filter(has_text=label).click()
    expect(get("#smartAlbumDetail [data-file]")).to_have_count(1)
    get("[data-use-smart-album]").click()
    expect(get("#mainSearchInput")).to_have_value("相似于：DSC_001.jpg")
    expect(extensions).to_have_value(".JPG")
    expect(get("#visualProjectFilter")).to_have_value(str(pid))
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text("DSC_000.jpg")
    get("#searchCriteria button").click()
    get("#searchCriteria summary").click()
    get('#searchWorkbench [data-wb-layout="grid"]').click()
    get("#searchFavorite").check()
    expect(cards).to_have_count(0)
    expect(get("#searchResults")).to_contain_text("当前范围")
    get("#searchFavorite").uncheck()
    expect(cards).to_have_count(1)
    image = base64.b64encode((source / "DSC_000.jpg").read_bytes()).decode()
    def send_image(field, action):
        field.evaluate("""(input, [method, img]) => {
          const transfer = new DataTransfer();
          transfer.items.add(new File([Uint8Array.from(atob(img), c=>c.charCodeAt(0))],
                                      'photo.jpg', {type:'image/jpeg'}));
          const event = new Event(method, {bubbles:true, cancelable:true});
          Object.defineProperty(event, method==='paste'?'clipboardData':'dataTransfer', {value:transfer});
          input.dispatchEvent(event);
        }""", [action, image])
    page.goto(base + "/#home")
    send_image(get(".hero-search input"), "drop")
    expect(get("#visualCanvas")).to_be_visible()
    expect(get("#visualProject")).to_have_value("")
    get("#imageSearchModal [data-close]").click()
    page.goto(base + "/#search")
    expect(get("#visualProjectFilter")).to_have_value(str(pid))
    expect(cards).to_have_count(1)
    for action in ("paste", "drop"):
        send_image(get("#mainSearchInput"), action)
        expect(get("#visualCanvas")).to_be_visible()
        expect(get("#visualProject")).to_have_value(str(pid))
        get("#imageSearchModal [data-close]").click()
        expect(cards).to_have_count(1)
    get("#openImageSearch").click()
    expect(get("#visualProject")).to_have_value(str(pid))
    get("#visualReference").set_input_files(str(source / "DSC_000.jpg"))
    get("#submitVisualSearch").click()
    expect(get("#saveSmartAlbum")).to_be_disabled()
    expect(cards).to_have_count(2, timeout=30000)
    expect(cards.first).to_contain_text("DSC_000.jpg")
    get("#clearVisualSearch").click()
    get("#mainSearchInput").fill("纯红色的背景")
    get("#searchScene").click()
    expect(cards).to_have_count(2)
    get('#kindFilters [data-kind="document"]').click()
    expect(cards).to_have_count(1)
    expect(cards.first).to_have_attribute("data-page", "2")
    get('#kindFilters [data-kind="video"]').click()
    expect(cards.first).to_contain_text("B001.mp4")
    get('#kindFilters [data-kind="image"]').click()
    expect(cards).to_have_count(2)
    page.set_viewport_size({"width": 375, "height": 780})
    for _ in range(100):
        box = get("#searchRail").bounding_box()
        if not box or box["x"] + box["width"] <= .5:
            break
        page.wait_for_timeout(40)
    else:
        raise AssertionError("Filter drawer overlaps results")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=output / f"scene-mobile-{name}.png")
    get("#visualProjectFilter").select_option("")
    expect(cards).to_have_count(3)
    get("#visualProjectFilter").select_option(str(pid))
    expect(cards).to_have_count(2)
    get("#returnToSearchProject").click()
    expect(get("#projectTitle")).to_have_text("秋季发布会")
    page.set_viewport_size({"width": 1360, "height": 860})
    if not get('[data-view="albums"]').is_visible():
        get("#libraryNavToggle").click()
    get('[data-view="albums"]').click()
    get("#smartAlbumList [data-smart-album]").filter(has_text="蓝色背景").click()
    expect(get("#smartAlbumDetail [data-file]")).to_have_count(2)
    get("[data-use-smart-album]").click()
    expect(get("#searchScene")).to_have_attribute("aria-pressed", "true")
    expect(get("#visualProjectFilter")).to_have_value(str(pid))
    expect(cards).to_have_count(2)
    expect(cards.first).to_contain_text("DSC_001.jpg")
    assert not errors, errors
    print("PASS project, similarity, favorites, reference, document, video, scope, mobile", name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", required=True)
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--model", default="http://127.0.0.1:19381")
    parser.add_argument("--qdrant", default="http://127.0.0.1:19383")
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    options.output.mkdir(exist_ok=True, parents=True)
    collection = "test_scene_" + secrets.token_hex(12)
    with tempfile.TemporaryDirectory() as folder:
        try:
            test(options, Path(folder).resolve(), collection)
        finally:
            for suffix in ("", "_text"):
                response = httpx.delete(f"{options.qdrant}/collections/{collection}{suffix}", trust_env=False)
                if response.status_code != 404:
                    response.raise_for_status()
