"""Render one set of static review documents for both the UPK and HTTPS host."""

import argparse
import json
import ssl
from http.client import HTTPException, HTTPSConnection
import re
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from .copytext import CHANGES, CHOICE, DATE, INTRO, LISTS, PAGES, PROJECT, RETENTION, RIGHTS, SECURITY, TERMS, VERSION
else:
    from copytext import CHANGES, CHOICE, DATE, INTRO, LISTS, PAGES, PROJECT, RETENTION, RIGHTS, SECURITY, TERMS, VERSION

ROOT = Path(__file__).resolve().parent
STYLE = """
:root { color-scheme: light dark; --bg:#f3f6fa; --paper:#fff; --ink:#142c3f; --mute:#435e73;
        --line:#dae3ec; --link:#1b509f; --wash:#edf4ff }
* { box-sizing:border-box }
body { margin:0; background:var(--bg); color:var(--ink); font:17px/1.8 system-ui,sans-serif;
       overflow-wrap:anywhere; text-wrap:pretty }
main { max-width:840px; margin:auto; padding:24px 16px }
article { margin:0 0 24px; padding:clamp(16px,5vw,50px); border:1px solid var(--line);
          background:var(--paper); border-radius:20px }
.brand, .revision, nav, aside { font-size:15px; color:var(--mute) }
.brand { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:6px;
         font-weight:650; color:var(--link) }
h1,h2,h3 { margin:0; line-height:1.4; text-wrap:balance }
h1 { font-size:clamp(28px,5vw,38px); margin:16px 0 4px }
h2 { font-size:23px }
h3 { font-size:18px }
p { margin:10px 0 0 }
a { color:var(--link); text-underline-offset:4px }
a:focus-visible { outline:3px solid currentColor; outline-offset:4px }
nav { margin:24px 0 0; padding:12px 18px; border-radius:12px; display:flex;
      flex-wrap:wrap; gap:2px 22px; background:var(--wash) }
nav a, .brand a { padding:6px 0; display:inline-block }
section,aside { border-top:1px solid var(--line); margin-top:28px; padding-top:24px }
.entry { margin-top:20px; padding-left:14px; border-left:3px solid var(--line) }
.entry p { margin-top:4px }
aside h2 { color:var(--ink); font-size:19px }
section:target h2, aside:target h2 { color:var(--link) }
@media(max-width:480px) { main {padding:8px} article {border-radius:12px} body {font-size:16px} }
@media(prefers-color-scheme:dark) {
  :root { --bg:#0f1820; --paper:#192530; --ink:#f1f6fb; --mute:#c1d3de; --line:#395261;
          --link:#a5c8ff; --wash:#1d3653 }
}
@media print {
  :root { --bg:white; --ink:black; --paper:white; --line:#ccc; --link:#124355; --mute:#333 }
  body {font-size:11pt} main,article {padding:0; border:none} nav,.brand a {display:none}
  article+article {break-before:page} h2,h3 {break-after:avoid} .entry {break-inside:avoid}
}
""".strip()


def verified_identity(info):
    """Require confirmation before publishing any private contact. No external lookups."""
    if info.get("confirmed_for_publication") is not True:
        return False
    name, contact = info.get("operator_name"), info.get("private_contact")
    if not all(isinstance(s, str) and s.strip() == s and s and len(s) <= 256 for s in (name, contact)):
        return False
    if re.search(r"待填|待确认|示例|placeholder|example\.|\.invalid\b|[<>\x00-\x1f]", name + contact, re.I):
        return False
    if re.fullmatch(r"[^\s@:/]+@[^\s@:/]+\.[^\s@:/]+", contact):
        return True
    try:
        url = urlsplit(contact)
        return bool(contact.startswith("https://") and url.hostname and "." in url.hostname
                    and url.username is None and url.port in {443, None}
                    and not url.query and not url.fragment and not re.search(r"\s", contact))
    except ValueError:
        return False


def link(url, label, external=False):
    attrs = ' rel="noreferrer noopener" target="_blank"' if external else ''
    return f'<a href="{escape(url)}"{attrs}>{escape(label)}</a>'


def contacts(info, lang):
    content = [("应用中心包署名为 jvsheng。工作台由提供该 NAS 账号或分享链接的管理员管理。涉及账号和具体素材时，请通过发放账号或链接的私下渠道联系管理员。",
                "The package lists jvsheng as publisher. The administrator who provided the NAS account or link manages the workspace. Use the original private channel for requests about accounts or particular files.")[lang]]
    if verified_identity(info):
        contact = info["private_contact"]
        url = contact if contact.startswith('https:') else 'mailto:' + contact
        content.append(("运营者为 ", "Operator · ")[lang] + escape(info["operator_name"]) +
                       ("。隐私与投诉专用渠道为 ", ". Private channel for privacy concerns and complaints · ")[lang] + link(url, contact, True))
    else:
        content.append(("本页供候选版核对。运营者实名与专用私密投诉渠道尚待核实。",
                        "This candidate is under review. The operator’s legal name and dedicated private reporting channel await verification.")[lang])
    content += [
        ("软件问题或申请私下联系，请前往 ", "For software issues or to request private contact, visit ")[lang] +
        link(PROJECT + "/issues", "GitHub Issues", True) +
        ("。公开页面请勿附个人资料或漏洞细节。安全问题请参阅", ". Never post personal data or vulnerability details publicly. See ")[lang] +
        link(PROJECT + "/blob/main/SECURITY.md", ("安全报告说明", "security reporting instructions")[lang], True) + ("。", ".")[lang],
        link(PROJECT, ("项目源码", "Source code")[lang], True) + '　' +
        link(PROJECT + "/blob/main/LICENSE", "Apache License 2.0", True) +
        ("　以上站外链接由你主动打开。", "　External links open at your request.")[lang],
    ]
    return "".join(f"<p>{p}</p>" for p in content)


def paragraphs(items, lang):
    return "".join(f"<p>{escape(p[lang])}</p>" for p in items)


def entries(name, lang):
    return "".join(f'<div class="entry"><h3>{escape(title[lang])}</h3>{paragraphs(body, lang)}</div>'
                   for title, body in LISTS[name])


def article(page, info, lang):
    locale, here, there, suffix = (("zh-CN", "zh", "en", ""), ("en", "en", "zh", "-en"))[lang]
    jump = link("#" + there, ("English ↓", "简体中文 ↑")[lang])
    date = f'<time datetime="{DATE}">{DATE}</time>'
    sections = [f'<article id="{here}" lang="{locale}">',
                f'<div class="brand">NAS AI Space {jump}</div>',
                f'<h1>{PAGES[page][lang]}</h1>',
                f'<div class="revision">{("更新", "Updated")[lang]} {date} · {("版本", "Revision")[lang]} {VERSION}</div>',
                f'<p>{escape(INTRO[page][lang])}</p>']
    nav = []
    if page == "privacy":
        nav += [link("#choice" + suffix, CHOICE[0][lang]), link("#rights" + suffix, RIGHTS[0][lang])]
        nav += [link("#" + key + suffix, PAGES[key][lang]) for key in LISTS]
    nav += [link(key + ".html#" + here, titles[lang]) for key, titles in PAGES.items()
            if key != page and not (page == "privacy" and key in LISTS)]
    nav.append(link("#contact" + suffix, ("联系方式", "Contact")[lang]))
    sections.append(f'<nav aria-label="{("目录", "Contents")[lang]}">' + "".join(nav) + '</nav>')
    if page == "privacy":
        for key, (title, body) in (("choice", CHOICE), ("retention", RETENTION), ("security", SECURITY),
                                   ("rights", RIGHTS), ("changes", CHANGES)):
            sections.append(f'<section id="{key + suffix}"><h2>{title[lang]}</h2>{paragraphs(body, lang)}</section>')
        for key in LISTS:
            standalone = link(key+".html#"+here, ("单独打开此清单", "Open this list separately")[lang])
            sections.append(f'<section id="{key + suffix}"><h2>{PAGES[key][lang]}</h2><p>{INTRO[key][lang]}</p>'
                            f'{entries(key, lang)}<p>{standalone}</p></section>')
    elif page == "terms":
        for title, body in TERMS:
            sections.append(f'<section><h2>{title[lang]}</h2>{paragraphs(body, lang)}</section>')
        sections.append(f'<section id="rights{suffix}"><h2>{RIGHTS[0][lang]}</h2>'
                        f'{paragraphs(RIGHTS[1][-1:], lang)}</section>')
    else:
        sections.append(f'<section><h2>{("逐项说明", "Details")[lang]}</h2>{entries(page, lang)}</section>')
    sections.append(f'<aside id="contact{suffix}"><h2>{("联系方式", "Contact")[lang]}</h2>{contacts(info,lang)}</aside>')
    sections.append(f'<p>{link("#"+here, ("回到顶部 ↑", "Back to top ↑")[lang])}</p></article>')
    return "\n".join(sections)


def render(page, info):
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="privacy-version" content="{VERSION}">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<link rel="icon" href="data:,">
<title>{PAGES[page][0]} · {PAGES[page][1]} | NAS AI Space</title>
<style>
{STYLE}
</style>
</head>
<body>
<main>
{article(page, info, 0)}
{article(page, info, 1)}
</main>
</body>
</html>
'''


def verify_public(base):
    """Compare unauthenticated HTTPS responses byte for byte, without following redirects."""
    parsed = urlsplit(base)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.fragment or parsed.query or ".." in parsed.path.split("/")
            or not re.fullmatch(r"/?[a-zA-Z0-9./_~-]*", parsed.path)):
        raise ValueError("Expected a public HTTPS directory without credentials, query or fragment")
    directory = parsed.path.rstrip("/")
    context = ssl.create_default_context()
    for name in PAGES:
        local = ROOT / (name + ".html")
        expected = local.read_bytes()
        path = directory + "/" + local.name
        conn = HTTPSConnection(parsed.hostname, parsed.port or 443, context=context, timeout=15)
        try:
            conn.request("GET", path, headers={"Accept": "text/html", "Accept-Encoding": "identity"})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError(f"{path} expected HTTP 200 with no redirect, got {response.status}")
            content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "text/html":
                raise ValueError(f"{path} is not served as HTML")
            if response.read(len(expected) + 1) != expected:
                raise ValueError(f"{path} differs from the packaged page")
            print(f"HTTPS {path} HTTP 200, HTML, identical")
        finally:
            conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify generated HTML without writing")
    parser.add_argument("--release", action="store_true", help="also require confirmed operator details before publication")
    parser.add_argument("--verify-base", metavar="HTTPS_DIRECTORY", help="check the five public HTML files")
    args = parser.parse_args()
    info = json.loads((ROOT / "operator.json").read_bytes())
    mismatches = []
    for page in PAGES:
        path = ROOT / (page + ".html")
        data = render(page, info).encode()
        if args.check or args.release or args.verify_base:
            if not path.exists() or data != path.read_bytes():
                mismatches.append(path.name)
        else:
            path.write_bytes(data)
    if mismatches:
        parser.error("Regenerate out-of-date pages with render.py — " + ", ".join(mismatches))
    verified = verified_identity(info)
    print(f"{len(PAGES)} bilingual documents, revision {VERSION}, operator details "
          + ("confirmed by publisher" if verified else "pending"))
    if args.verify_base:
        try:
            verify_public(args.verify_base)
        except (OSError, HTTPException, ValueError) as exc:
            parser.error(str(exc))
    if args.release and not verified:
        parser.error("operator.json requires a verified legal operator and private contact approved for publication")


if __name__ == "__main__":
    main()
