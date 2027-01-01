from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

with patch.object(sys, 'path', [str(Path(__file__).parent), *sys.path]):
    import overlay


class OfflineArtifacts(unittest.TestCase):
    def test_gpu_software_runtime_isolated_by_arch(self):
        for arch in ('amd64','arm64'):
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as root:
                out = Path(root)/'out'
                overlay.render(out,arch)
                self.assertIn(f'support_arch: [{arch}]', (out/'project.yaml').read_text())
                c = (out/'rootfs_common/docker-compose.yaml').read_text()
                self.assertEqual(c.count('devices:'),1)
                self.assertEqual(c.count('ARM_MODEL_ADAPTIVE=1'),1)
                self.assertEqual(c.count('NAS_AI_RKNN=auto'),int(arch=='arm64'))
                self.assertEqual(c.count('NAS_AI_INTEL_CLASSIFIER=auto'),int(arch=='amd64'))
                self.assertEqual(c.count('librknnrt.so:ro'),int(arch=='arm64'))
                self.assertEqual(c.count('NAS_AI_ARM_PROFILE=ugos-rk3588'),int(arch=='arm64'))
                self.assertNotIn('privileged:',c)
                app,ops = c.split('\n  ops:\n')
                self.assertNotIn('docker.sock',app)
                self.assertIn('/var/run/docker.sock:/run/docker.sock:ro',ops)
                self.assertIn('network_mode: none',ops)
                self.assertIn('read_only: true',ops)
                for mount in ('/library', '/app/data', '/uploads', '/recycle', 'ports:', 'cap_add:'):
                    self.assertNotIn(mount,ops)
                self.assertEqual(c.count('NAS_AI_INTERNAL_INDEX_CONTROLLER=true'),1)
                self.assertEqual(c.count('NAS_AI_AUTO_INDEX_ENABLED=false'),1)
                self.assertEqual(c.count('NAS_AI_OPS_URL=unix:///run/nas-ai-space-upk/ops.sock'),1)
                self.assertEqual(c.count('ops-bridge:/run/nas-ai-space-upk:ro'),1)
                self.assertNotIn('nas-ai-space-upk',app.split('  indexer:',1)[1])
                self.assertEqual(c.count('${MEDIA_DIR}:/library:ro'),2)
                self.assertEqual(c.count(':'+overlay.TAG),6)

    def test_offline_upgrade_includes_current_ui(self):
        static = overlay.SRC / 'app/static'
        with tempfile.TemporaryDirectory() as root, patch.object(overlay, 'stage'):
            path = overlay.layer(Path(root), 'amd64', 'app', Path(root))
            with tarfile.open(path) as archive:
                for file in ('host/agent.py','entry/space_start.py','entry/space_ops.py'):
                    self.assertEqual(archive.extractfile('opt/'+Path(file).name).read(),
                                     (overlay.PKG/file).read_bytes())
                for name in ('index.html', 'app.js', 'styles.css', 'source-setup.js',
                             'source-setup.css', 'project-polish.css', 'system-polish.css',
                             'viewer-polish.css', 'workbench.css'):
                    with self.subTest(name=name):
                        self.assertEqual(archive.extractfile('app/app/static/' + name).read(),
                                         (static / name).read_bytes())

    def test_unverified_base_stops_before_unarchive(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)
            (p/'base/arm64/images').mkdir(parents=True)
            (p/'base/arm64/images/app.tar').write_bytes(b'invalid base')
            with self.assertRaisesRegex(ValueError, 'base checksum'):
                overlay.update(p,'arm64','app',p,p)
