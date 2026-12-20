"""Test guest picks, review visibility, permissions and throttling on a disposable server."""
import argparse
import json
import runpy
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

seed = runpy.run_path(str(Path(__file__).with_name("test-review-filter-sync.py")))["seed"]
private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def verify(client, base, library, options):
    _, pid, aid, v1, v2, _, _, solved, first, second, _, _ = seed(client, library)

    def api(method, url, **payload):
        result = client.request(method, url, json=payload)
        result.raise_for_status()
        return result.json()

    def link(**kwargs):
        return api("POST", f"/api/projects/{pid}/shares", name="客户选片", can_download=False, **kwargs)

    fid = api("GET", f"/api/assets/{aid}")["versions"][0]["file_id"]
    other = api("POST", f"/api/projects/{pid}/assets", file_id=fid, title="备用封面")["id"]
    readonly = link(asset_id=aid, can_comment=False, visible_fields=[], version_id=v2)
    with sync_playwright() as pw:
        for engine in ["chromium"] + (["firefox"] if options.firefox else []):
            browser = pw.firefox.launch() if engine == "firefox" else pw.chromium.launch(executable_path=options.chromium)
            share = link(can_view_versions=True, can_comment=True, visible_fields=["rating"],
                         editable_fields=["rating"], layout="grid", sort="name")
            url = base + "/share/" + share["token"]
            page = browser.new_page(viewport={"width": 1280, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            card = page.locator(f'[data-public-asset="{aid}"]')
            ratings = page.locator("#publicPickFilter")
            draft = card.locator('[name=body]')
            draft.fill("保留客户的草稿")
            expect(page.locator("#publicAssets")).not_to_contain_text("内部")
            expect(card.locator("[data-public-review]")).to_have_count(3)
            order = page.locator("#publicCommentSort")
            for sort, ids in [("time", [second, solved, first]), ("newest", [second, first, solved]),
                              ("oldest", [solved, first, second])]:
                order.select_option(sort)
                assert card.locator("[data-public-review]").evaluate_all(
                    "items=>items.map(i=>Number(i.dataset.publicReview))") == ids
            video = card.locator(".public-asset-stage > video")
            page.wait_for_function("id=>document.querySelector('[data-public-asset=\"'+id+'\"] video')?.readyState >= 2", arg=aid)
            video.evaluate("m=>{m.currentTime=1.25;m.dataset.handle='kept'}")
            status = page.locator("#publicCommentStatus")
            for action, count in [("resolved", 1), ("open", 2), ("all", 3)]:
                status.select_option(action)
                for selector in ["[data-public-review]", "[data-public-cue]", "[data-focus-comment]",
                                 "[data-public-drawing] polyline"]:
                    expect(card.locator(selector)).to_have_count(count)
                expect(card.locator(".comment-reply")).to_have_count(0 if action == "resolved" else 1)
            status.select_option("open")
            card.locator(f'[data-public-version="{v1}"]').click()
            expect(card.locator("[data-public-review]")).to_have_count(1)
            card.locator(f'[data-public-version="{v2}"]').click()
            expect(card.locator("[data-public-review]")).to_have_count(2)
            video.evaluate("m=>m.dataset.handle='kept'")
            expect(draft).to_have_value("保留客户的草稿")
            print(engine, "PASS status, chronology, versions, replies, pins, drawings, cues and draft")

            def rate(target, value):
                target.locator(f'[data-public-rate="{value}"]').click()
                expect(target.locator("[name=rating]")).to_have_value(str(value))

            rate(card, 5)
            expect(video).to_have_attribute("data-handle", "kept")
            expect(draft).to_have_value("保留客户的草稿")
            expect(page.locator("#publicPickProgress")).to_contain_text("已评 1/2")
            for action, count in [("unrated", 1), ("rated", 1), ("4", 1), ("5", 1), ("all", 2)]:
                ratings.select_option(action)
                expect(page.locator("[data-public-asset]:visible")).to_have_count(count)
            page.locator("#publicNextPick").click()
            extra = page.locator(f'[data-public-asset="{other}"]')
            expect(extra.locator('[data-public-rate="1"]')).to_be_focused()
            rate(extra, 3)
            expect(page.locator("#publicNextPick")).to_be_disabled()
            rate(extra, 0)
            page.reload()
            expect(card.locator('[data-public-rate="5"]')).to_have_attribute("aria-pressed", "true")
            expect(extra.locator('[data-public-rate="0"]')).to_be_disabled()
            if options.output:
                page.screenshot(path=options.output / f"picks-{engine}.png")
            mobile = browser.new_page(viewport={"width": 360, "height": 800})
            mobile.on("pageerror", lambda error: errors.append(str(error)))
            mobile.goto(url)
            item = mobile.locator(f'[data-public-asset="{aid}"]')
            expect(item.locator('[data-public-rate="0"]')).to_be_disabled()
            rate(item, 3)
            assert api("GET", f"/api/assets/{aid}")["rating"] == 4
            assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if options.output:
                mobile.screenshot(path=options.output / f"picks-mobile-{engine}.png", full_page=True)
            print(engine, "PASS independent votes, clear, next, filters, persisted picks, owner average, mobile")

            # Ask the real service for a smaller page so we exercise a pagination
            # boundary without 201 large files.
            sorted_link = link(sort="name", visible_fields=["rating"], editable_fields=["rating"])
            mobile.route("**/api/public/shares/" + sorted_link["token"], lambda route:
                         route.continue_(post_data=json.dumps({**route.request.post_data_json, "limit": 1})))
            mobile.goto(base + sorted_link["url"])
            progress = mobile.locator("#publicPickProgress")
            expect(progress).to_contain_text("已加载 1/2")
            mobile.locator("#publicPickFilter").select_option("5")
            expect(progress).to_contain_text("没有符合筛选的素材")
            expect(mobile.locator("#publicLoadMore")).to_be_hidden()
            mobile.locator("#publicPickFilter").select_option("all")
            mobile.locator("#publicLoadMore").click()
            expect(mobile.locator("[data-public-asset]")).to_have_count(2)
            expect(progress).to_contain_text("已评 0/2")
            mobile.locator("#publicPickFilter").select_option("5")
            expect(mobile.locator("[data-public-asset]:visible")).to_have_count(0)
            mobile.locator("#publicPickFilter").select_option("unrated")
            item.locator('[data-public-rate="5"]').click()
            expect(progress).to_contain_text("已评 1/2")
            expect(item).to_be_hidden()
            expect(mobile.locator("[data-public-asset]:visible")).to_have_count(1)
            mobile.locator("#publicPickFilter").select_option("5")
            expect(item).to_be_visible()
            separate = api("POST", "/api/projects", name="翻页 " + engine)["id"]
            for title in ("A", "B"):
                api("POST", f"/api/projects/{separate}/assets", file_id=fid, title=title)
            across = api("POST", f"/api/projects/{separate}/shares", name="翻页", sort="name",
                         visible_fields=["rating"], editable_fields=["rating"])
            endpoint = "/api/public/shares/" + across["token"]
            mobile.route("**" + endpoint, lambda route:
                         route.continue_(post_data=json.dumps({**route.request.post_data_json, "limit": 1})))
            mobile.goto(base + across["url"])
            expect(progress).to_contain_text("已加载 1/2")
            loaded = mobile.locator("[data-public-asset]")
            rate(loaded.first, 4)
            expect(progress).to_contain_text("已评 1/2")
            mobile.locator("#publicNextPick").click()
            expect(loaded).to_have_count(2)
            expect(loaded.last.locator('[data-public-rate="1"]')).to_be_focused()
            rate(loaded.last, 5)
            expect(progress).to_contain_text("已评 2/2")
            mobile.reload()
            expect(progress).to_contain_text("已加载 1/2 · 已评 2/2")
            expect(mobile.locator("#publicNextPick")).to_be_disabled()
            mobile.locator("#publicPickFilter").select_option("5")
            expect(loaded).to_have_count(2)
            expect(loaded.last).to_be_visible()
            expect(loaded.first).to_be_hidden()
            other_key = secrets.token_hex(32)
            fresh = api("POST", endpoint, reviewer_key=other_key, pick="rated")
            assert not fresh["assets"] and fresh["pagination"]["pick_counts"] == [2, 0, 0, 0, 0, 0]
            assert client.post(endpoint, json={"pick": "rated"}).status_code == 403
            assert client.post("/api/public/shares/" + readonly["token"],
                               json={"reviewer_key": other_key, "pick": "unrated"}).status_code == 403
            mobile.locator("#publicPickFilter").select_option("all")
            rate(loaded.first, 0)
            rate(loaded.last, 0)
            expect(progress).to_contain_text("已评 0/2")
            print(engine, "PASS whole-share progress, cross-page next and five-star picks, voter privacy")
            folder = api("POST", f"/api/projects/{pid}/smart-folders", name="精选 " + engine, filters={"min_rating": 4})
            live = link(smart_folder_id=folder["id"], visible_fields=["rating"], editable_fields=["rating"])
            mobile.goto(base + live["url"])
            expect(item).to_be_visible()
            item.locator('[data-public-rate="2"]').click()
            expect(mobile.locator("[data-public-asset]")).to_have_count(0)
            print(engine, "PASS pagination, active filters and updated smart folder scope")

            mobile.goto(base + "/share/" + readonly["token"])
            expect(mobile.locator("[data-public-review]")).to_have_count(3)
            expect(mobile.locator("#publicPicks")).to_be_hidden()
            expect(mobile.locator("[data-public-rate], [data-public-comment-form]")).to_have_count(0)
            mobile.locator("#publicCommentStatus").select_option("resolved")
            expect(mobile.locator("[data-public-review]")).to_have_count(1)
            path = f"/api/shares/{share['id']}/settings"
            api("PATCH", path, revision=api("GET", path)["revision"], permissions={
                "can_download": False, "can_comment": False, "visible_fields": [], "editable_fields": [],
            })
            card.locator('[data-public-rate="1"]').click()
            expect(page.locator("#publicReviewTools")).to_be_hidden()
            expect(page.locator("#publicAssets")).to_contain_text("访客权限已变更")
            expect(page.locator("[data-public-asset]")).to_have_count(0)
            assert not errors, errors
            browser.close()
            print(engine, "PASS read-only and live permission revocation")

    limit_share = link(can_comment=True, visible_fields=["rating"], editable_fields=["rating"])
    public = "/api/public/shares/" + limit_share["token"]
    key = secrets.token_hex(32)
    for i in range(61):
        response = client.patch(public + f"/assets/{aid}", json={"rating": i % 6, "reviewer_key": key})
        assert response.status_code == (429 if i == 60 else 200), (i, response)
    assert int(response.headers["Retry-After"]) > 0
    api("POST", public + "/comments", asset_id=aid, version_id=v2, guest_name="选片客户", body="选片后仍能留言")
    print("PASS 60 votes, 61st rejected, independent comment budget")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work, private_app(Path(work)) as (client, base, library):
        verify(client, base, library, args)
