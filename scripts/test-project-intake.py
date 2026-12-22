"""Exercise a temporary writable project, then check the real grid, repeated images and hidden views."""
import argparse
import io
from pathlib import Path
import runpy
import secrets
import tempfile
from PIL import Image
from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def picture(name, color):
    data = io.BytesIO()
    Image.new("RGB", (880, 660), color).save(data, "JPEG")
    return dict(name=name, mimeType="image/jpeg", buffer=data.getvalue())


def verify(browser, client, token, library, base, output):
    engine = browser.browser_type.name
    original = library / engine
    original.mkdir()
    created = client.post("/api/projects", json={"name": "春季上新 · " + engine, "directory": str(original),
                                                  "exclude_ai": True})
    created.raise_for_status()
    project = created.json()["id"]
    project_api = f"/api/projects/{project}"
    folder = client.post(project_api + "/folders", json={"name": "精修样片"}).json()["id"]
    target = original / "精修样片"
    errors, requests = [], []
    page = browser.new_page(viewport={"width": 1392, "height": 948})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: requests.append(req.url) if "/thumbnail" in req.url else None)
    page.set_default_timeout(8500)
    get = page.locator
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {localStorage.setItem('nasAiToken',t); localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    page.goto(f"{base}/#project?project={project}")
    get("#addProjectAsset").click()
    get("#nasIntake summary").click()
    expect(get("#nasIntakePath")).to_contain_text(str(original))
    get("#assetTargetFolder").select_option(str(folder))
    expect(get("#nasIntakePath")).to_contain_text(str(target))
    existing = picture("封面.jpg", "#386475")
    get("#nasIntakeFiles").set_input_files(existing)
    assert not target.exists()
    get("#nasIntakeSubmit").click()
    expect(get("#nasIntakeStatus")).to_have_text("已入库 1 个，未完成 0 个")
    assert (target / existing["name"]).read_bytes() == existing["buffer"]
    extra = picture("海报.jpg", "#D97858")
    get("#nasIntakeFiles").set_input_files([picture("封面.jpg", "red"), extra])
    get("#nasIntakeSubmit").click()
    expect(get("#nasIntakeStatus")).to_contain_text("已入库 1 个，未完成 1 个")
    expect(get("#nasIntakeStatus")).to_contain_text("封面.jpg")
    for file in (existing, extra):
        assert (target / file["name"]).read_bytes() == file["buffer"]
    assert len(list(target.iterdir())) == 2
    box = get("#addAssetModal .modal-card")
    box.screenshot(path=output / f"{engine}-intake.png")
    page.set_viewport_size({"width": 390, "height": 820})
    assert box.evaluate("n => n.scrollWidth <= n.clientWidth + 1")
    box.screenshot(path=output / f"{engine}-intake-mobile.png")
    page.set_viewport_size({"width": 1392, "height": 948})
    get("#addAssetModal [data-close]").click()
    expect(get("#projectAssets [data-project-asset-check]")).to_have_count(2)
    assert client.get(project_api).json()["project"]["asset_count"] == 2
    print("PASS", engine, "nested NAS folder, explicit write, conflict, second original, mobile, live project", flush=True)

    page.goto(base + "/#library")
    get("#libraryKind").select_option("image")
    cards = get("#libraryResults img[data-thumbnail]")
    expect(cards.first).to_be_visible()
    page.wait_for_function("""() => {
      const imgs = [...document.querySelectorAll('#libraryResults img[data-thumbnail]')];
      return imgs.length >= 2 && imgs.every(i => i.complete && i.naturalWidth);
    }""")
    path = cards.first.get_attribute("data-thumbnail")
    expect(cards.first).to_have_js_property("naturalWidth", 640)
    print("PASS", engine, "grid JPEGs loaded at 640px", flush=True)
    page.screenshot(path=output / f"{engine}-loaded.png")
    # Add repeated cards with a unique URL to the real grid to distinguish memory and network hits.
    path += ("&" if "?" in path else "?") + "test=parallel"
    group = """path => {
      const wrap = document.createElement('div');
      wrap.id = 'testRepeated';
      wrap.style = 'display:flex;position:fixed;top:20px;left:20px;z-index:80';
      for(let i=0;i<5;i++) {
        const img = new Image(64,48);
        img.dataset.thumbnail = path;
        wrap.append(img);
      }
      document.querySelector('#view-library').append(wrap);
      loadResultThumbnails(wrap);
    }"""
    ready = """() => [...document.querySelectorAll('#testRepeated img')].filter(i=>i.complete && i.naturalWidth).length===5"""
    for _ in range(2):
        page.evaluate(group, path)
        page.wait_for_function(ready)
        page.evaluate("document.getElementById('testRepeated').remove()")
        assert sum("test=parallel" in url for url in requests) == 1, requests
    # Delay one request. Hiding the grid must abort its group. Returning must not strand new cards.
    slow = path.replace("parallel", "delayed")
    page.evaluate("""slow => {
      const real = window.fetch;
      window.fetch = (path, options) => {
        if (path !== slow) return real(path, options);
        window.fetch = real;
        window.delayedSignal = options.signal;
        return new Promise((_, reject) => options.signal.addEventListener('abort',
          () => reject(new DOMException('stopped','AbortError')), {once:true}));
      };
    }""", slow)
    page.evaluate(group, slow)
    page.wait_for_function("() => document.querySelectorAll('#testRepeated .thumbnail-loading').length === 5")
    page.evaluate("showView('projects')")
    page.wait_for_function("() => window.delayedSignal.aborted && !document.querySelector('#testRepeated .thumbnail-loading')")
    page.evaluate("showView('library')")
    page.wait_for_function(ready)
    assert not errors, errors
    print("PASS", engine, "5 concurrent + 5 repeated cards use 1 request, interrupted navigation resumes", flush=True)
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", required=True)
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        work = Path(tmp).resolve()
        root = work / "library"
        with private_app(work, extra_env={"NAS_AI_MUTATION_ROOTS": f"{root}={root}"}) as (client, base, lib):
            token = client.post("/api/auth/bootstrap", json={
                "username": "producer", "display_name": "制作", "password": secrets.token_urlsafe(24),
            }).json()["token"]
            client.headers["Authorization"] = "Bearer " + token
            client.cookies.clear()
            for engine in ([pw.chromium, pw.firefox] if args.firefox else [pw.chromium]):
                browser = engine.launch(**({"executable_path": args.chromium} if engine == pw.chromium else {}))
                try:
                    verify(browser, client, token, lib, base, args.output)
                finally:
                    browser.close()
