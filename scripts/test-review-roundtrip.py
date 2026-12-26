"""Compare real exports with edited round-trip fixtures locally. No editor is launched."""
import argparse
from pathlib import Path
import runpy
import tempfile
from xml.etree import ElementTree as ET

from playwright.sync_api import expect, sync_playwright


def export_samples(client, library):
    seed = runpy.run_path(str(Path(__file__).with_name("test-review-media-match.py")))["seed"]
    token, project, ids, _ = seed(client, library)
    samples = []
    for i, (aid, vid) in enumerate(ids):
        for end in (1.4, 1.8):
            client.post(f"/api/assets/{aid}/comments", json={
                "version_id": vid, "body": "范围", "time_start": .2,
                "time_end": end, "visibility": "external",
            }).raise_for_status()
        exports = {}
        for fmt in ("edl", "premiere", "fcpxml"):
            r = client.get(f"/api/projects/{project}/review-export", params={
                "format": fmt, "version_id": vid, "asset_id": aid, "timeline_origin": "manual",
                "timeline_start": "01:00:59;00" if i else "01:00:59:00", "drop_frame": bool(i),
            })
            r.raise_for_status()
            exports[fmt] = r.content
        samples.append(exports)
    return token, project, samples


def check(browser, base, inputs, out, engine):
    token, project, samples = inputs
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors, sent = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: sent.append(r.url + (r.post_data or "")))
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {localStorage.setItem('nasAiToken', t);
                     localStorage.setItem('nasAiOnboardingDismissed', '1');}""", token)
    page.goto(base + f"/#project?project={project}")
    page.locator("#exportReviewFormats").click()
    panel = page.locator("#reviewRoundtrip")
    picker = panel.locator("input")
    status = panel.locator("[role=status]")
    fmt = page.locator("#reviewExportForm [name=format]")

    def provide(i, data, suffix):
        picker.nth(i).set_input_files(dict(name=f"local-private-{i}"+suffix, mimeType="text/plain", buffer=data))

    def begin(kind, original, suffix):
        fmt.select_option(kind)
        expect(panel).to_be_visible()
        assert not any(picker.nth(i).input_value() for i in range(2))
        panel.locator("summary").click()
        expect(picker.first).to_have_attribute("accept", suffix)
        provide(0, original, suffix)
        expect(status).to_contain_text("请选择两份文件")

    def compare(data, suffix, *matches):
        # Clear the previous result even if two consecutive checks expect the same message.
        picker.last.set_input_files([])
        expect(status).to_contain_text("请选择两份文件")
        provide(1, data, suffix)
        for match in matches:
            expect(status).to_contain_text(match)
        assert "local-private" not in status.text_content()

    for df, exports in enumerate(samples):
        suffix = ".edl"
        begin("edl", exports["edl"], suffix)
        compare(exports["edl"], suffix, "两份文件内容相同", "2 条标记一致")
        edl = exports["edl"].decode("utf-8").strip()
        header, event1, event2 = edl.split("\r\n\r\n")
        assert "同帧审阅" in event1 and "镜头" in event2
        swapped = "\n\n".join([header, event2, event1]).replace("\r\n", "\n")
        compare(swapped.encode("utf-8-sig"), suffix, "2 条标记一致", "未核验帧率")
        compare(swapped.replace("范围", "local-private", 1).encode(), suffix, "备注不同")
        compare(swapped.replace("镜头", "local-private").encode(), suffix, "标题不同")
        compare(swapped.replace("ResolveColorBlue", "ResolveColorGreen", 1).encode(), suffix, "颜色不同")
        compare(swapped.replace("|D:1\n", "|D:9\n", 1).encode(), suffix, "时长或结束点")
        old = "01:01:00;02" if df else "01:01:00:00"
        new = "01:01:00;09" if df else "01:01:00:09"
        compare(swapped.replace(old, new).encode(), suffix, old, "可能移至", new)
        assert panel.evaluate("el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=innerWidth")
        if out:
            panel.screenshot(path=out / f"{engine}-{'df' if df else '25'}-edl.png")
        compare((header+"\n"+event1).encode(), suffix, "缺失或有变化 1 条", old)
        compare((swapped+"\n"+event2).encode(), suffix, "多出的标记", old)
        compare(swapped.split("|C:")[0].encode(), suffix, "不完整")
        compare(swapped.replace("|D:1\n", "|D:0\n", 1).encode(), suffix, "时长无效")
        compare(b"\xff\xef", suffix, "UTF-8")
        compare(exports["premiere"], suffix, "请选择 Resolve")
        changed = (swapped.replace("FCM: DROP", "FCM: NON-DROP").replace(";", ":") if df
                   else swapped.replace("FCM: NON-DROP", "FCM: DROP"))
        compare(changed.encode(), suffix, "丢帧模式不同")

        for kind, suffix in (("premiere", ".xml"), ("fcpxml", ".fcpxml")):
            begin(kind, exports[kind], suffix)
            compare(exports[kind], suffix, "两份文件内容相同", "3 条标记一致")
            root = ET.fromstring(exports[kind])
            compare(ET.tostring(root), suffix, "3 条标记一致")
            marker = root.findall(".//marker")[-1]
            if kind == "premiere":
                marker.find("comment").text = "local-private"
            else:
                marker.set("note", "local-private")
            compare(ET.tostring(root), suffix, "一致 2 条", "备注不同")
            if out and df:
                panel.screenshot(path=out / f"{engine}-{kind}.png")
        fmt.select_option("csv")
        expect(panel).to_be_hidden()
        assert not any(picker.nth(i).input_value() for i in range(2))
        print(engine, "29.97 DF" if df else "25", "PASS EDL differences, malformed files, XML/FCPXML notes", flush=True)
    assert not any("local-private" in r for r in sent)
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true", help="Also run Firefox")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(exist_ok=True, parents=True)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, base, lib), sync_playwright() as pw:
        inputs = export_samples(client, lib)
        for engine in (["chromium", "firefox"] if args.firefox else ["chromium"]):
            browser = getattr(pw, engine).launch(executable_path=args.chromium if engine == "chromium" else None)
            try:
                check(browser, base, inputs, args.output, engine)
            finally:
                browser.close()
