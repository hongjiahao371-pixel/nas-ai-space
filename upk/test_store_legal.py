"""Offline policy regression checks. No HTTP requests, keys or live accounts needed."""

import ast
import json
from html.parser import HTMLParser
from pathlib import Path
from unittest import TestCase
from urllib.parse import urlsplit

if __package__:
    from .store.legal import render
else:
    from store.legal import render

ROOT = Path(__file__).resolve().parent / 'store/legal'
PAGES = {'privacy', 'terms', 'collected', 'shared', 'sdks'}


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.ids, self.links, self.languages, self.forbidden = [], [], [], []
        self.metadata = {}
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if 'id' in a:
            self.ids.append(a['id'])
        if tag == 'article':
            self.languages.append(a['lang'])
        if tag == 'meta':
            self.metadata[a.get('name', a.get('http-equiv'))] = a.get('content')
        if tag == 'a':
            self.links.append(a)
        if (tag in {'script', 'form', 'img', 'iframe', 'object', 'embed', 'base'}
                or any(k.startswith("on") or k in {"src", "srcset", "ping"} for k in a)
                or (tag == 'link' and a != {'rel': 'icon', 'href': 'data:,'})
                or a.get('http-equiv', '').lower() == 'refresh'):
            self.forbidden.append(tag)


class StoreLegalTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.info = json.loads((ROOT / 'operator.json').read_bytes())
        cls.pages = {p: (ROOT / (p + '.html')).read_text(encoding='utf-8') for p in PAGES}

    def test_exact_revision_and_documents(self):
        self.assertEqual(PAGES, set(render.PAGES))
        self.assertEqual(PAGES, {p.stem for p in ROOT.glob('*.html')})
        for name, html in self.pages.items():
            with self.subTest(name=name):
                self.assertEqual(render.render(name, self.info), html)
                page = Page(html)
                self.assertEqual(page.metadata['privacy-version'], render.VERSION)
                self.assertEqual(page.languages, ['zh-CN', 'en'])
                self.assertEqual(len(page.ids), len(set(page.ids)))
                for title in render.PAGES[name]:
                    self.assertIn('<h1>' + title + '</h1>', html)

    def test_offline_no_script_no_automatic_requests(self):
        for name, html in self.pages.items():
            with self.subTest(name=name):
                page = Page(html)
                self.assertFalse(page.forbidden)
                self.assertNotRegex(html.lower(), r'@import|url\s*\(')
                self.assertEqual(page.metadata['referrer'], 'no-referrer')
                self.assertIn("default-src 'none'", page.metadata['Content-Security-Policy'])

    def test_internal_links_resolve_and_external_links_are_explicit(self):
        for name, html in self.pages.items():
            local = set()
            for link in Page(html).links:
                target = urlsplit(link['href'])
                if target.scheme:
                    self.assertIn(target.scheme, ('https', 'mailto'))
                    self.assertIn('noreferrer', link['rel'])
                    self.assertIn('noopener', link['rel'])
                    continue
                self.assertFalse(target.netloc)
                filename = target.path or (name + '.html')
                self.assertIn(filename, {p + '.html' for p in PAGES})
                local.add(filename)
                if target.fragment:
                    self.assertIn(target.fragment, Page(self.pages[filename[:-5]]).ids)
            self.assertEqual(local, {p + '.html' for p in PAGES})

    def test_three_independent_lists_match_policy_and_rights_are_visible(self):
        main = self.pages['privacy']
        for name in ('collected', 'shared', 'sdks'):
            for language in (0, 1):
                content = render.entries(name, language)
                self.assertTrue(content)
                self.assertIn(content, self.pages[name])
                self.assertIn(content, main)
            self.assertIn(name, Page(main).ids)
        self.assertIn('rights', Page(main).ids)
        for label in ('仅使用本地功能', '同意并启用联网采集', '撤回选择', '采集密钥', '目录',
                      '申请', '删除', '未成年人', '举报', 'GPS', 'Qdrant', 'Cookie', 'OpenCV'):
            self.assertIn(label, main)

    def test_release_guard_hides_unconfirmed_operator(self):
        data = {'operator_name': 'Fixture & Co', 'private_contact': 'pending@unit.test'}
        self.assertFalse(render.verified_identity(data))
        for name in PAGES:
            self.assertNotIn(data['private_contact'], render.render(name, data))
        data['confirmed_for_publication'] = True
        self.assertTrue(render.verified_identity(data))
        for name in PAGES:
            html = render.render(name, data)
            self.assertIn('Fixture &amp; Co', html)
            self.assertIn('mailto:pending@unit.test', html)
        for contact in ('', '待确认', 'https://example.org/report', 'https://u:p@unit.test',
                        'mailto:bad', 'javascript:alert(1)', 'https://[', 'http://unit.test',
                        'https://unit.test/?token=private'):
            self.assertFalse(render.verified_identity(dict(data, private_contact=contact)))
        self.assertFalse(render.verified_identity(dict(data, operator_name='')))

    def test_public_verification_rejects_bad_endpoints_before_connecting(self):
        from unittest.mock import patch
        with patch.object(render, 'HTTPSConnection') as connection:
            for base in ('http://store.test', 'https://u:p@store.test/', 'https://store.test/../docs/',
                         'https://store.test/?pass=secret', 'https://store.test/#anchor', 'file:///local'):
                with self.subTest(base=base), self.assertRaises(ValueError):
                    render.verify_public(base)
            connection.assert_not_called()

    def test_public_verification_requires_exact_static_pages(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import Mock, patch

        def run(status=200, mime="text/html; charset=UTF-8", extra=b''):
            connections = []
            def get(host, port, **kwargs):
                self.assertEqual((host, port), ("store.test", 443))
                self.assertTrue(kwargs['context'].check_hostname)
                connection = Mock()
                connections.append(connection)
                def request(method, path, headers):
                    self.assertEqual(method, "GET")
                    self.assertEqual(headers, {"Accept": "text/html", "Accept-Encoding": "identity"})
                    self.assertTrue(path.startswith("/site/"))
                    body = (ROOT / path.split("/")[-1]).read_bytes() + extra
                    response = Mock(status=status)
                    response.getheader.return_value = mime
                    response.read.side_effect = io.BytesIO(body).read
                    connection.getresponse.return_value = response
                connection.request.side_effect = request
                return connection
            with patch.object(render, 'HTTPSConnection', side_effect=get), redirect_stdout(io.StringIO()):
                render.verify_public("https://store.test/site/")
            self.assertEqual(len(connections), len(PAGES))
            for connection in connections:
                connection.close.assert_called_once()
        run()
        for change in ({'status': 302}, {'status': 403}, {'mime': 'text/plain'}, {'extra': b'!'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                run(**change)

    def test_privacy_matches_choice_actions(self):
        page = (ROOT.parent / 'choice.html').read_text(encoding='utf-8')
        for name in PAGES:
            self.assertIn(f'href="/legal/{name}"', page)
        for label in ('仅使用本地功能', '同意并启用联网采集', '撤回选择'):
            self.assertIn(label, page)
            self.assertIn(label, self.pages['privacy'])

    def test_version_and_route_names_match_the_consent_layer(self):
        boot = ast.parse((ROOT.parent / 'store_boot.py').read_text(encoding='utf-8'))
        assignments = {n.targets[0].id: n.value for n in boot.body if isinstance(n, ast.Assign)
                       and isinstance(n.targets[0], ast.Name)}
        self.assertEqual(set(ast.literal_eval(assignments["DOCUMENTS"])), PAGES)
        self.assertEqual(ast.literal_eval(assignments["VERSION"]), render.VERSION)
        choice = (ROOT.parent / 'choice.js').read_text(encoding='utf-8')
        self.assertIn(render.VERSION, choice)
