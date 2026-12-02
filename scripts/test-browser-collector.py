"""Controlled DOM regression, not live social-site acceptance.

Run with Python + Playwright and --chromium PATH, or Selenium + --firefox PATH
--geckodriver PATH. All browser page requests are fulfilled locally.
"""
from pathlib import Path
import argparse, json, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser()
parser.add_argument('--chromium')
parser.add_argument('--firefox')
parser.add_argument('--geckodriver')
parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1] / 'integrations/browser-clipper/collector.js')
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
code = args.source.read_text()

def photo(name):
    return f'<div data-testid="tweetPhoto"><img src="http://media.test/{name}.jpg" alt="{name}"></div>'

def stamp(user, number):
    return f'<div data-testid="User-Name"><a href="https://x.com/{user}/status/{number}"><time>today</time></a></div>'

def tweet(user, number, body, own=True):
    return '<article data-testid="tweet">' + (stamp(user, number) if own else '') + body + '</article>'

target = tweet('NASA', 111, '<div data-testid="tweetText">Target work</div>' + photo('target'))
other = tweet('Other', 999, photo('recommendation'))
metadata = '''<meta property="og:image" content="http://media.test/wrong-cover.jpg">
<meta name="author" content="Wrong author"><meta property="og:video" content="http://media.test/wrong.mp4">
<meta name="prompt" content="wrong prompt"><script type="application/ld+json">
{"@type":"VideoObject","contentUrl":"http://media.test/recommended.mp4"}</script>'''
quoted = '<div role="link">' + stamp('Quoted', 222) + photo('quoted') + '</div>'
cases = [
    ('target_after_recommendation', '/NASA/status/111', metadata + other + target, ['target.jpg']),
    ('missing_target', '/NASA/status/111', metadata + other, 'unavailable'),
    ('quote_link_is_not_post_identity', '/NASA/status/111', tweet('Other', 999, '<blockquote>' + stamp('NASA', 111) + photo('wrong') + '</blockquote>') + target, ['target.jpg']),
    ('nested_quote_media_excluded', '/NASA/status/111', tweet('NASA', 111, photo('target') + quoted + '<div data-testid="quoteTweet">' + photo('quote2') + '</div>'), ['target.jpg']),
    ('photo_route', '/NASA/status/111/photo/1', other + target, ['target.jpg']),
    ('video_route', '/NASA/status/111/video/1', other + target, ['target.jpg']),
    ('no_own_timestamp', '/NASA/status/111', tweet('Other', 999, '<div role="link">' + stamp('NASA', 111) + photo('wrong') + '</div>', False), 'unavailable'),
    ('untrusted_permalink_host', '/NASA/status/111', target.replace('https://x.com/', 'https://evil.test/'), 'unavailable'),
    ('invalid_status_suffix', '/NASA/status/111bad', target, 'invalid'),
    ('profile_is_not_detail', '/NASA', target, 'invalid'),
    ('own_mp4_and_poster', '/NASA/status/111', tweet('NASA', 111, '<video src="http://media.test/own.mp4" poster="http://media.test/poster.jpg"></video>' + '<blockquote><video src="http://media.test/quote.mp4"></video></blockquote>'), ['poster.jpg', 'own.mp4']),
    ('nested_article_excluded', '/NASA/status/111', tweet('NASA', 111, photo('target') + other), ['target.jpg']),
    ('twitter_alias', 'http://twitter.com/NASA/status/111', target, ['target.jpg']),
    ('own_media_link', '/NASA/status/111', tweet('NASA', 111, '<a href="https://x.com/NASA/status/111/photo/1">' + photo('target') + '</a><a href="https://x.com/Other/status/999/photo/1">' + photo('foreign') + '</a>'), ['target.jpg']),
    ('ordinary_web_page', 'http://example.test/gallery', '<img src="http://media.test/ordinary.svg">' + metadata, ['wrong-cover.jpg', 'ordinary.svg', 'wrong.mp4', 'recommended.mp4']),
]
for host, path, body in [
    ('douyin.com', '/video/123', '<main><img src="http://media.test/site.jpg"></main>'),
    ('xiaohongshu.com', '/explore/abc123', '<main><div class="slider"><img src="http://media.test/site.jpg"></div></main>'),
    ('pinterest.com', '/pin/123', '<main><img data-test-id="pin-closeup-image" src="http://media.test/site.jpg"></main>'),
    ('weibo.com', '/123/Abc', '<article><img class="woo-picture" src="http://media.test/site.jpg"></article>'),
    ('instagram.com', '/p/abc', '<article><img alt="work" src="http://media.test/site.jpg"></article>'),
]:
    cases.append((host + '_existing_adapter', 'http://' + host + path, body, ['site.jpg']))

player = '<div data-e2e="player-container"><video src="http://media.test/target.mp4"></video></div>'
detail = '<div data-e2e="video-detail">' + player + '</div>'
other_video = '<video src="http://media.test/other.mp4"></video>'
def douyin(name, body, expected, path='/video/123'):
    cases.append((name, 'http://douyin.com' + path, body, expected))
douyin('douyin_detail_owns_video', '<header>'+other_video+'</header><main>'+detail+'<aside>'+other_video+'</aside></main>'+metadata, ['target.mp4'])
douyin('douyin_excludes_recommendations', '<div data-e2e="video-detail">'+player+'<aside>'+other_video+'</aside><img src="http://media.test/avatar.jpg"></div>', ['target.mp4'])
douyin('douyin_ambiguous_detail', detail+detail, 'unavailable')
douyin('douyin_explicit_work_id', detail.replace('video-detail"', 'video-detail" data-aweme-id="124"')+detail.replace('video-detail"', 'video-detail" data-aweme-id="123"'), ['target.mp4'])
douyin('douyin_wrong_id', detail.replace('video-detail"', 'video-detail" data-aweme-id="456"'), 'unavailable')
douyin('douyin_only_header_video', '<header>'+other_video+'</header>'+metadata, 'unavailable')
douyin('douyin_other_work_link', '<main><a href="/video/999">'+other_video+'</a><img src="http://media.test/work.jpg"></main>', ['work.jpg'])
douyin('douyin_unsupported_path', detail, 'invalid', path='/video/123abc')
douyin('douyin_two_players', '<div data-e2e="video-detail">'+player+player+'</div>', 'unavailable')
douyin('douyin_blob_without_download', '<div data-e2e="video-detail"><video src="blob:http://douyin.com/video"><source src="http://media.test/unused.mp4" type="video/mp4"></video></div>', [])

state = {'html': ''}
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        raw = state['html'].encode() if '/status/' in self.path or any('/' + p in self.path for p in ['NASA', 'gallery', 'video/', 'explore/', 'pin/', '123/', 'p/']) else b''
        self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8'); self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_CONNECT(self):
        self.send_error(403)
    def log_message(self, *_):
        pass

server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
results = []
driver = browser = pw = None
try:
    if args.chromium:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = pw.chromium.launch(executable_path=args.chromium, headless=True)
        context = browser.new_context()
        page = context.new_page()
        page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=state['html'] if route.request.resource_type == 'document' else ''))
        engine = 'Chromium ' + browser.version
    else:
        from selenium import webdriver
        from selenium.webdriver.firefox.options import Options
        from selenium.webdriver.firefox.service import Service
        options = Options(); options.binary_location = args.firefox
        options.add_argument('-headless')
        for key, value in {'network.proxy.type':1, 'network.proxy.http':'127.0.0.1', 'network.proxy.http_port':server.server_port, 'network.proxy.ssl':'127.0.0.1', 'network.proxy.ssl_port':server.server_port, 'dom.security.https_only_mode':False, 'dom.security.https_first':False, 'network.trr.mode':5}.items(): options.set_preference(key, value)
        driver = webdriver.Firefox(options=options, service=Service(executable_path=args.geckodriver))
        engine = 'Firefox ' + driver.capabilities['browserVersion']
    for name, url, body, expected in cases:
        url = url if url.startswith('http') else 'http://x.com' + url
        state['html'] = '<!doctype html><html><head><title>Controlled collector test</title></head><body>' + body + '</body></html>'
        if driver:
            driver.get(url); result = driver.execute_script(code + '\nreturn NASCollector.readPageMaterials();')
        else:
            page.goto(url, wait_until='domcontentloaded'); page.evaluate(code); result = page.evaluate('NASCollector.readPageMaterials()')
        if isinstance(expected, str):
            passed = bool(result.get(expected)) and not result.get('items')
        else:
            actual = [item['url'].rsplit('/', 1)[-1] for item in result['items']]
            passed = actual == expected
            if '/status/111' in url: passed = passed and result['author'] == '@NASA' and result['prompt'] == ''
        results.append({'name':name, 'passed':passed, 'result':result})
        print(name, 'PASS' if passed else 'FAIL', flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'ok':all(x['passed'] for x in results), 'browser':engine, 'scope':'controlled DOM served locally; no live social-site proof', 'checks':results}, ensure_ascii=False, indent=2))
    assert all(x['passed'] for x in results), [x['name'] for x in results if not x['passed']]
finally:
    if driver: driver.quit()
    if browser: browser.close()
    if pw: pw.stop()
    server.shutdown(); server.server_close()
