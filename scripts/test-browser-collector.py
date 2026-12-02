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

# Pin metadata can point to a different Pin, or remain behind a sign-in screen.
pin_host = 'http://www.pinterest.com'
pin_path = '/pin/print--123/'
pic = '<img data-test-id="pin-closeup-image" src="http://media.test/pin.jpg" width="80" height="80">'
clip = '<video src="http://media.test/pin.mp4" width="80" height="80"></video>'
pin_meta = '<meta property="og:image" content="http://media.test/unrelated-cover.jpg">'
def pin_case(name, body, expected, path=pin_path):
    cases.append(('pin_' + name, pin_host + path, body, expected))
def closeup(body, number=None):
    pin_id = f' data-pin-id="{number}"' if number else ''
    return f'<section data-test-id="pin-closeup"{pin_id}>' + body + '</section>'
def canonical(number):
    return f'<link rel="canonical" href="http://fr.pinterest.com/pin/{number}/">'
pin_case('localized_canonical_current_pin', canonical(123) + pin_meta + closeup(pic), ['pin.jpg'])
pin_case('reject_stale_canonical', canonical(999) + pin_meta + closeup(pic), 'unavailable')
pin_case('metadata_conflict', canonical(123) + '<meta property="og:url" content="http://www.pinterest.com/pin/777/">' + closeup(pic), 'unavailable')
pin_case('unrelated_domain', '<meta property="og:url" content="http://example.org/pin/123/">' + closeup(pic), 'unavailable')
pin_case('login_only', pin_meta + '<main><h1>Log in</h1></main>', 'unavailable')
pin_case('foreground_login_modal', closeup(pic) + '<div role="dialog" aria-modal="true"><input type="password"></div>', 'unavailable')
pin_case('signup_layer', closeup(pic) + '<div data-test-id="fullPageSignupModal">Sign up</div>', 'unavailable')
pin_case('closed_login_modal', closeup(pic) + '<div hidden data-test-id="fullPageSignupModal">Sign up</div>', ['pin.jpg'])
pin_case('no_metadata_and_matching_detail', closeup(pic + clip, 123), ['pin.jpg','pin.mp4'])
pin_case('select_owned_root', closeup(clip, 999) + closeup(pic, 123), ['pin.jpg'])
pin_case('reject_other_root', closeup(pic, 999), 'unavailable')
pin_case('ambiguous_roots', closeup(pic) + closeup(clip), 'unavailable')
pin_case('recommendations_and_linked_pins', closeup(pic + '<aside>' + clip + '</aside><a href="/pin/777/">' + clip + '</a>') + '<main>' + clip + '</main>', ['pin.jpg'])
pin_case('missing_work_but_recommendations', '<main><aside>' + pic + '</aside>' + clip + '</main>' + pin_meta, 'unavailable')
pin_case('hidden_previous_pin', closeup('<div hidden>' + pic + '</div>') + pin_meta, 'unavailable')
pin_case('only_scoped_prompt', closeup(pic) + '<aside><span data-prompt="other"></span></aside>', ['pin.jpg'])
pin_case('identified_head_prompt', canonical(123) + closeup(pic), ['pin.jpg'])
pin_case('scoped_prompt_over_head', canonical(123) + closeup('<div data-prompt="Local prompt">Current work</div>' + pic), ['pin.jpg'])
pin_case('unverified_head_prompt', closeup(pic), ['pin.jpg'])
pin_case('dialog_owns_work', '<div role="dialog">' + closeup(pic) + '</div>', ['pin.jpg'])
pin_case('video_only', closeup(clip) + metadata, ['pin.mp4'])
pin_case('title_without_numeric_id', closeup(pic), 'invalid', '/pin/not-a-work/')
pin_case('nested_path', closeup(pic), 'invalid', '/pin/123/related/')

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
        head = '<meta name="prompt" content="Declared prompt">' if name in ('pin_identified_head_prompt','pin_scoped_prompt_over_head','pin_unverified_head_prompt') else ''
        state['html'] = '<!doctype html><html><head><title>Controlled collector test</title>' + head + '</head><body>' + body + '</body></html>'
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
        if name in ('pin_only_scoped_prompt', 'pin_unverified_head_prompt'):
            passed = passed and not result.get('prompt')
        if name in ('pin_identified_head_prompt', 'pin_scoped_prompt_over_head'):
            passed = passed and result.get('prompt') == ('Declared prompt' if name == 'pin_identified_head_prompt' else 'Local prompt')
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
