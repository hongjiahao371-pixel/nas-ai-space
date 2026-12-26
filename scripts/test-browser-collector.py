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

work = '<img width="120" height="90" alt="photo" class="woo-picture" src="http://media.test/work.jpg">'
not_ours = work.replace('work.jpg','other.jpg')
for site, url, root in [
    ('redbook','http://www.xiaohongshu.com/explore/abc123?token=private','<main><div class="slider">{}</div></main>'),
    ('instagram','http://www.instagram.com/reel/Test_1/?utm=private','<article>{}</article>'),
    ('weibo','http://weibo.com/123/abc?share=private','<article>{}</article>'),
    ('jd','http://item.jd.com/123.html?track=private','<section id="preview">{}</section>'),
    ('taobao','http://item.taobao.com/item.htm?id=123&track=private','<section class="PicGallery">{}</section>'),
    ('tmall','http://detail.tmall.com/item.htm?track=private&id=123','<section class="picGallery">{}</section>'),
]:
    cases.append((site+'_only_work',url,metadata+root.format(work+'<aside>'+not_ours+'</aside>')+not_ours,['work.jpg']))
    cases.append((site+'_login',url,root.format(work)+'<input type="password">','unavailable'))
    cases.append((site+'_ambiguous',url,'<link rel="canonical" href="https://other.test/">'+root.format(work),'unavailable'))
    cases.append((site+'_no_page_fallback',url,metadata+not_ours,'unavailable'))
cover = "a"*40+".jpg@1200w_630h"
bili_meta = '<meta property="og:url" content="https://www.bilibili.com/video/BVabc123/"><meta property="og:image" content="https://i0.hdslb.com/bfs/archive/'+cover+'">'
bili_player = '<div id="bilibili-player"><video src="blob:http://media.test/video"></video></div>'
cases.extend([
    ('choose_insta_by_shortcode','http://www.instagram.com/p/A1/', '<article data-shortcode="B2">'+not_ours+'</article><article data-shortcode="A1">'+work+'</article>', ['work.jpg']),
    ('choose_note_by_id','http://www.xiaohongshu.com/explore/abc','<div id="noteContainer" data-note-id="123"><section class="slider">'+work+'</section></div>', 'unavailable'),
    ('bili_video','http://www.bilibili.com/video/BVabc123/', '<div id="bilibili-player"><video src="http://media.test/own.mp4" poster="http://media.test/thumbnail.jpg"></video></div>'+metadata,['thumbnail.jpg','own.mp4']),
    ('bili_cover','http://www.bilibili.com/video/BVabc123/',bili_meta+bili_player,[cover]),
    ('bili_wrong_cover','http://www.bilibili.com/video/BVabc123/',bili_meta.replace("BVabc123","BV234")+bili_player,'unavailable'),
    ('bili_untrusted_cover','http://www.bilibili.com/video/BVabc123/',bili_meta.replace("i0.hdslb.com","i0.hdslb.com.example.org")+bili_player,'unavailable'),
    ('bili_cover_without_video','http://www.bilibili.com/video/BVabc123/',bili_meta+'<div id="bilibili-player"></div>','unavailable'),
    ('jd_frequent','http://pc-frequent-pro.pf.jd.com/',not_ours,'unavailable'),
    ('taobao_login','http://login.taobao.com/',not_ours,'unavailable'),
    ('bili_no_stream','http://www.bilibili.com/video/BVabc123/', '<div id="bilibili-player"><video src="blob:http://media.test/video"></video></div>'+metadata,'unavailable'),
    ('reject_duplicate_id','http://item.taobao.com/item.htm?id=123&id=987','<section class="PicGallery">'+work+'</section>','invalid'),
])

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

mobile_url = 'http://m.weibo.cn/detail/123'
mobile_pic = '<div class="weibo-media"><img width="80" height="80" src="http://media.test/mobile.jpg"></div>'
mobile_clip = '<video src="http://media.test/mobile.mp4"></video>'
mobile_extras = '<div class="weibo-text"><img src="http://media.test/location.png">Post title</div>'
def mobile_card(body, mid=None):
    attr = f' data-id="{mid}"' if mid else ''
    return ('<div class="card f-weibo"' + attr + '><div class="card-wrap"><header class="weibo-top">'
            '<img src="http://media.test/avatar.jpg"><h3>Post author</h3></header></div>'
            '<article class="weibo-main"><div class="weibo-og">' + mobile_extras + body + '</div></article></div>')
def mobile(name, cards, expected, url=mobile_url, head=''):
    cases.append(('mobile_weibo_' + name, url, head + '<div class="lite-page-wrap"><div class="main">'+cards+'</div></div>', expected))
mobile('only_post_media', mobile_card(mobile_pic + mobile_clip), ['mobile.jpg','mobile.mp4'])
mobile('uid_permalink', mobile_card(mobile_pic), ['mobile.jpg'], 'http://m.weibo.cn/999/123')
mobile('status_permalink', mobile_card(mobile_pic), ['mobile.jpg'], 'http://m.weibo.cn/status/AbC123')
mobile('home_is_not_work', mobile_card(mobile_pic), 'invalid', 'http://m.weibo.cn/u/')
mobile('text_only', mobile_card(''), 'unavailable')
mobile('wrong_canonical',mobile_card(mobile_pic),'unavailable',head='<link rel="canonical" href="https://weibo.com/detail/999">')
mobile('foreign_canonical',mobile_card(mobile_pic),'unavailable',head='<link rel="canonical" href="https://example.org/detail/123">')
mobile('canonical_desktop',mobile_card(mobile_pic),['mobile.jpg'],head='<link rel="canonical" href="https://weibo.com/detail/123">')
mobile('multiple_without_id',mobile_card(mobile_pic)+mobile_card(mobile_pic),'unavailable')
mobile('known_current_id',mobile_card(mobile_clip,999)+mobile_card(mobile_pic,123),['mobile.jpg'])
mobile('nested_and_quote_excluded',mobile_card('<blockquote>'+mobile_pic+'</blockquote>'+mobile_clip+'<div class="weibo-rp">'+mobile_pic+'</div>'),['mobile.mp4'])
mobile('only_comment_media',mobile_card('')+'<aside>'+mobile_pic+'</aside>','unavailable')

# Only image loading state is supplied here. The live acceptance used the actual viewer.
photo_id = 'c460e0dbjw1f1775hec50j22tc420qva.jpg'
def viewer_case(name, viewer_host='ww1.sinaimg.cn', viewer_name=photo_id, opened=True):
    thumb_url = 'https://ww1.sinaimg.cn/orj360/' + photo_id
    big_url = 'https://' + viewer_host + '/mw2000/' + viewer_name
    card = mobile_card(f'<div class="weibo-media"><img data-qa-width="360" src="{thumb_url}"></div>')
    viewer = '<div class="' + ('pswp--open' if opened else 'pswp') + f'"><img class="pswp__img" data-qa-width="2000" src="{big_url}"></div>'
    mobile(name, card+viewer, [photo_id])
    return big_url if opened and viewer_name == photo_id and viewer_host == 'ww1.sinaimg.cn' else thumb_url
viewer_expectations = {
    'mobile_weibo_viewer_larger':viewer_case('viewer_larger'),
    'mobile_weibo_viewer_other_photo':viewer_case('viewer_other_photo', viewer_name='other0123456789abcd.jpg'),
    'mobile_weibo_viewer_other_host':viewer_case('viewer_other_host', viewer_host='other.sinaimg.cn'),
    'mobile_weibo_viewer_closed':viewer_case('viewer_closed', opened=False),
}
cases.append(('x_web_status', '/i/web/status/111', other + target, ['target.jpg']))
cases.append(('x_web_wrong', '/i/web/status/222', other + target, 'unavailable'))
for site, small, large in [
    ('x', 'https://pbs.twimg.com/media/Sample42?format=jpg&name=small', 'https://pbs.twimg.com/media/Sample42?format=jpg&name=large'),
    ('pin', 'https://i.pinimg.com/236x/ab/cd/ef/abcdefabcdefabcdef.jpg','https://i.pinimg.com/originals/ab/cd/ef/abcdefabcdefabcdef.jpg')]:
    def render(src, width):
        attr='data-testid="tweetPhoto"' if site=='x' else 'data-test-id="pin-closeup-image"'
        return f'<div {attr}><img width="30" height="30" data-qa-width="{width}" src="{src}"></div>'
    for label,value,opened in [('large',large,True),('different',large.replace('Sample42','Other123').replace('abcdefab','00000000'),True),
                               ('hidden',large,False),('untrusted',large.replace('https://','https://other.'),True)]:
        name=f'{site}_larger_{label}'
        expected=large if label=='large' else small
        viewer='<div role="dialog" '+('' if opened else 'hidden')+'>'+render(value,1500)+'</div>'
        root=tweet('NASA',111,render(small,236)) if site=='x' else closeup(render(small,236),123)
        cases.append((name,'/NASA/status/111/photo/1' if site=='x' else pin_host+pin_path,root+viewer,[expected.rsplit('/',1)[-1]]))
        viewer_expectations[name]=expected
load_test_images = """for (const im of document.querySelectorAll('img[data-qa-width]')) {
    Object.defineProperties(im,{naturalWidth:{value:Number(im.dataset.qaWidth)},complete:{value:true}});
}"""

state = {'html': ''}
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        raw = state['html'].encode() if '/status/' in self.path or any('/' + p in self.path for p in ['123.html','item.htm','reel/','NASA', 'gallery', 'video/', 'detail/', '999/', 'explore/', 'pin/', '123/', 'p/']) else b''
        self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8'); self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_CONNECT(self):
        self.send_error(403)
    def log_message(self, *_):
        pass

server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
# The same work can sit behind a login prompt. Only rescan after dismissal.
for name, url, work_html in [
    ("x", "/NASA/status/111", target),
    ("douyin", "http://douyin.com/video/123", detail),
    ("weibo", "http://m.weibo.cn/detail/123", mobile_card(mobile_pic)),
    ("pin", pin_host + pin_path, closeup(pic)),
    ("bili", "http://www.bilibili.com/video/BVabc123/", bili_meta + bili_player),
]:
    cases.append((name+"_login_visible", url, work_html + '<div role="dialog" aria-label="登录">登录</div>', "blocked"))
    cases.append((name+"_password_visible", url, work_html + '<input type="password">', "blocked"))
cases.extend([
    ("x_hidden_login", "/NASA/status/111", target + '<div role="dialog" aria-label="登录" hidden>登录</div>', ["target.jpg"]),
    ("x_closed_login", "/NASA/status/111", target + '<dialog><input type="password"></dialog>', ["target.jpg"]),
    ("x_login_gone", "/NASA/status/111", target, ["target.jpg"]),
    ("x_login_action", "/NASA/status/111", target + '<div role="dialog"><form action="/login">Sign in</form></div>', "blocked"),
    ("x_login_label", "/NASA/status/111", target + '<div role="dialog" aria-label="SIGN IN">Sign in</div>', "blocked"),
    ("x_login_link_only", "/NASA/status/111", target + '<a href="/login">登录</a>', ["target.jpg"]),
])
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
        state['html'] = '<!doctype html><html><head><meta charset="utf-8"><title>Controlled collector test</title>' + head + '</head><body>' + body + '</body></html>'
        if driver:
            driver.get(url)
            if name in viewer_expectations: driver.execute_script(load_test_images)
            result = driver.execute_script(code + '\nreturn NASCollector.readPageMaterials();')
        else:
            page.goto(url, wait_until='domcontentloaded')
            if name in viewer_expectations: page.evaluate('()=>{'+load_test_images+'}')
            page.evaluate(code); result = page.evaluate('NASCollector.readPageMaterials()')
        if isinstance(expected, str):
            passed = bool(result.get(expected)) and not result.get('items')
            if expected == "blocked":
                passed = passed and result.get("discardPrevious") and result.get("unavailable")
        else:
            actual = [item['url'].rsplit('/', 1)[-1] for item in result['items']]
            passed = actual == expected
            if '/status/111' in url: passed = passed and result['author'] == '@NASA' and result['prompt'] == ''
        if name in viewer_expectations:
            passed = passed and [item['url'] for item in result.get('items',[])] == [viewer_expectations[name]]
        if name == 'mobile_weibo_canonical_desktop':
            passed = passed and result.get('sourceUrl') == 'https://weibo.com/detail/123'
        if name == 'mobile_weibo_only_post_media':
            passed = passed and result.get('author') == 'Post author' and result.get('site') == '微博'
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
