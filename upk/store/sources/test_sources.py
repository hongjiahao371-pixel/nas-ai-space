import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import collect, fetch, modules, trees
else:
    import collect
    import fetch
    import modules
    import trees


class SourceRecords(unittest.TestCase):
    def test_snapshot_lock_and_exact_references(self):
        records = fetch.load(fetch.LOCK)
        self.assertEqual(len(records), 626)
        self.assertEqual(sum('files' in r for r in records.values()), 622)
        self.assertEqual(sum(len(r.get('files', {})) for r in records.values()), 1724)
        self.assertNotIn('python/av=18.0.0', records)
        self.assertEqual(sum(size for row in records.values() for size, _ in row.get('files', {}).values()),
                         3672684074)
        for key, row in records.items():
            if row['role'] != 'python':
                self.assertTrue(row['archive'].startswith('https://snapshot.'))
                self.assertEqual(sum(f.endswith('.dsc') for f in row['files']), 1)
            if 'files' not in row:
                self.assertTrue(row['reference'].endswith(collect.TREES[(row['name'], row['version'])][1]))
        ffmpeg, = fetch.select(records, ['app/ffmpeg']).values()
        self.assertEqual(ffmpeg['version'], '7:5.1.9-0+deb12u1')
        self.assertIn('ffmpeg_5.1.9-0+deb12u1.debian.tar.xz', ffmpeg['files'])
        self.assertEqual(len(fetch.select(records, ['python/numpy'])), 2)
        with self.assertRaisesRegex(ValueError, 'unknown'):
            fetch.select(records, ['app/ffmpeg=7:9999'])

    def test_release_snapshots_include_all_nested_modules(self):
        parents = json.loads(trees.LOCK.read_bytes())
        nested = json.loads(modules.LOCK.read_bytes())
        self.assertEqual(len(parents), 4)
        self.assertEqual(len(nested), 12)
        for (name, version), (repo, revision) in collect.TREES.items():
            entry = parents[name]
            self.assertEqual(entry['tag'], 'v' + version)
            self.assertEqual(entry['url'], 'https://codeload.github.com/' + repo + '/tar.gz/' + revision)
        expected = set()
        for parent, entry in (parents | nested).items():
            expected.update(parent + '/' + item for item in entry['gitmodules'])
            self.assertTrue(entry['licenses'])
            self.assertEqual(entry['lfs_pointers'], 0)
            self.assertRegex(entry['sha256'], '^[0-9a-f]{64}$')
            self.assertIn(entry['commit'], entry['filename'])
        self.assertEqual(set(nested), expected)

    def test_architecture_and_audit_errors_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            reports = Path(tmp)
            for arch in ('amd64', 'arm64'):
                row = dict(architecture=arch, errors=[], manifest={'overlay_packages': {}},
                           system_packages=dict.fromkeys(collect.SUITES, []), python_distributions={})
                path = reports / ('notices-' + arch + '.json')
                path.write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError, 'differs'):
                fetch.load(fetch.LOCK, reports)
            row['errors'] = ['missing package']
            path.write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError, 'notices first'):
                collect.inventory(reports)
            (reports / 'arm64-notices.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'one complete'):
                collect.inventory(reports)

    def test_only_archive_locations(self):
        fetch.validate_url('https://snapshot.debian.org/file/abc/o_1%2Bdeb12u2.dsc')
        for url in ('file:///data', 'https://deb.debian.org.example/test',
                    'https://user@deb.debian.org/test', 'https://snapshot.ubuntu.com/%2e%2e/X',
                    'http://deb.debian.org/file', 'https://files.pythonhosted.org/file?x=1'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetch.validate_url(url)

    def test_corrupt_short_and_trailing_data(self):
        with self.assertRaises(ValueError):
            fetch.digest(io.BytesIO(b'abc'), 2)
        with self.assertRaises(ValueError):
            fetch.digest(io.BytesIO(b'abc'), 4)
        good = hashlib.sha256(b'abc').hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'source.tar.gz'
            with patch.object(fetch, 'build_opener') as opener:
                result = io.BytesIO(b'xyz')
                result.status = 200
                opener.return_value.open.return_value = result
                with self.assertRaisesRegex(ValueError, 'incorrect'):
                    fetch.retrieve('https://deb.debian.org/test', path, 3, good)
            self.assertEqual(list(path.parent.iterdir()), [])
            path.write_bytes(b'abc')
            fetch.verify(path, 3, good)
            path.write_bytes(b'xyz')
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                fetch.verify(path, 3, good)

    def test_dsc_must_list_every_source_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'x.dsc'
            path.write_text('Source: x\nVersion: 1:2\nChecksums-Sha256:\n ' + 'a'*64 + ' 5 x.tar.gz\n')
            row = dict(name='x', version='1:2', files={'x.tar.gz': [5, 'a'*64]})
            fetch.check_dsc(path, row)
            row['files']['x.diff.gz'] = [7, 'c'*64]
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                fetch.check_dsc(path, row)

    def test_source_tree_reports_submodules_and_pointer_files(self):
        revision = 'e' * 40
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sample.tar.gz'
            with tarfile.open(path, 'w:gz', pax_headers={'comment': revision}) as tf:
                for name, content in [('LICENSE', b'copyright'), ('.gitmodules', b'  path = a/b\n'),
                                      ('data', b'version https://git-lfs.github.com/spec/v1\n')]:
                    record = tarfile.TarInfo('project-' + revision + '/' + name)
                    record.size = len(content)
                    tf.addfile(record, io.BytesIO(content))
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                trees.inspect(path, revision, dict(size=path.stat().st_size, sha256='f' * 64))
            data = trees.inspect(path, revision)
            self.assertEqual(data['gitmodules'], ['a/b'])
            self.assertEqual(data['lfs_pointers'], 1)
            with self.assertRaisesRegex(ValueError, 'revision'):
                trees.inspect(path, 'f' * 40)

    def test_missing_index_fails_offline(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(collect, 'urlopen') as http:
            with self.assertRaisesRegex(ValueError, 'cached index'):
                collect.metadata(Path(tmp) / 'missing', 'https://deb.debian.org/test', 1000, True)
            http.assert_not_called()


if __name__ == '__main__':
    unittest.main()
