import json
from pathlib import Path
import shutil
import subprocess
import unittest

from app.services.share_presentation import normalize_share_origin


class ShareAddressTests(unittest.TestCase):
    def test_origins_reject_credentials_paths_and_invalid_hosts(self):
        good = {
            'https://Review.Example.com/': 'https://review.example.com',
            'http://192.168.5.10:8766': 'http://192.168.5.10:8766',
            'https://[2001:db8::1]:8443/': 'https://[2001:db8::1]:8443',
            'https://素材.example': 'https://xn--9qv989b.example',
        }
        bad = ['javascript:alert(1)', 'https:example.com', '//example.com', 'https://user:pass@example.com',
               'https://example.com/share/token', 'https://example.com?', 'https://example.com#',
               'https://example.com:0', 'https://example.com:65536', 'https://foo_bar.example',
               'https://-foo.example', 'https://example..com', 'https://exa\\mple.com', 'https://exa mple.com']
        for value, expected in good.items():
            with self.subTest(value=value):
                self.assertEqual(normalize_share_origin(value), expected)
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_share_origin(value)

    @unittest.skipUnless(shutil.which('node'), 'Node is required for browser address classification')
    def test_browser_hints_match_server_validation_without_claiming_reachability(self):
        script = Path(__file__).resolve().parents[1] / 'app/static/access-address.js'
        code = '''const fs=require('fs'),vm=require('vm');const context={URL,window:{},location:{origin:'http://192.168.5.10:8766'}};
vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),context);
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(v=>context.window.NASAccessAddress.describe(v))));'''
        values = ['', 'http://localhost:8766', 'http://127.1:8766', 'https://[::1]', 'https://[fd00::1]',
                  'http://10.1.2.3', 'http://172.16.2.3', 'http://100.64.1.2', 'https://review.example.com',
                  'https://example.com/share/token', 'https://example.com?', 'javascript:alert(1)', 'https://user:pass@example.com']
        result = json.loads(subprocess.check_output(['node', '-e', code, str(script), json.dumps(values)]))
        self.assertEqual([r['kind'] for r in result[:9]], ['local', 'loopback', 'loopback', 'loopback', 'local', 'local', 'local', 'local', 'custom'])
        self.assertTrue(all(not r['valid'] for r in result[9:]))
        self.assertIn('尚未验证', result[8]['hint'])
        for r in result[:9]:
            self.assertEqual(normalize_share_origin(r['origin']), r['origin'])
            self.assertEqual(r['checkUrl'], r['origin']+'/access-check')
