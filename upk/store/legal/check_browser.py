"""Check the packaged policy pages offline using Playwright and a fresh browser."""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from copytext import PAGES, VERSION


def verify(context, folder):
    page = context.new_page()
    page.set_default_timeout(5000)
    failures = []
    page.on("request", lambda req: failures.append(req.url) if not req.url.startswith("file:") else None)
    page.on("pageerror", lambda exc: failures.append(str(exc)))
    page.on("console", lambda msg: failures.append(msg.text) if msg.type == "error" else None)
    context.set_offline(True)
    for name in PAGES:
        page.goto((folder / (name + ".html")).as_uri())
        assert page.locator('meta[name="privacy-version"]').get_attribute("content") == VERSION
        for lang, translated in zip(("zh", "en"), PAGES[name]):
            if lang == "en":
                page.locator("#zh .brand a").click()
            assert page.locator(f"#{lang} h1").inner_text() == translated
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert page.locator(f"#{lang}").evaluate("el => el.getBoundingClientRect().top < 100")
            assert page.locator(f"#{lang} a").evaluate_all(
                "links => links.every(l => l.getBoundingClientRect().width > 0)")
            assert page.locator(f"#{lang}").evaluate(
                """el => [...el.querySelectorAll('p,h1,h2,h3,a')].every(node =>
                    node.getBoundingClientRect().left >= 0 && node.getBoundingClientRect().right <= innerWidth)""")
        page.locator("#en .brand a").click()
        assert page.url.endswith("#zh")
        if name == "privacy":
            for anchor in ("rights", "collected", "shared", "sdks"):
                page.locator(f'#zh nav a[href="#{anchor}"]').click()
                assert page.url.endswith("#"+anchor)
                assert page.locator(f"#{anchor} h2").is_visible()
            page.locator('#zh nav a[href="terms.html#zh"]').click()
            page.wait_for_url("**/terms.html#zh")
            assert page.locator("#zh h1").inner_text() == PAGES["terms"][0]
    assert not failures, failures
    print(page.viewport_size['width'], "5 pages, 10 language views, 4 anchors, policy to terms, zero external requests")
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="Optional path to an installed Chrome or Chromium binary")
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium, headless=True)
        for width, height, mode in ((1440, 900, "light"), (390, 844, "light"), (320, 640, "dark")):
            ctx = browser.new_context(viewport={"width": width, "height": height},
                                      color_scheme=mode, service_workers='block')
            verify(ctx, Path(__file__).resolve().parent)
            ctx.close()
        browser.close()
