import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from app.services.visual_reference import prefer_reference


class VisualReferenceTests(unittest.TestCase):
    def test_crop_match_reorders_only_within_candidates(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            settings = SimpleNamespace(scan_roots=(root,), upload_root=root)
            picture = Image.linear_gradient('L').resize((600,600)).convert('RGB')
            files = {}
            for index, photo in enumerate([picture.rotate(90),picture],start=1):
                path = root / f'{index}.png'
                photo.save(path)
                files[index] = dict(kind='image',path=str(path),mtime_ns=path.stat().st_mtime_ns,size=path.stat().st_size)
            query = root/'query.jpg'
            picture.crop((75,75,525,525)).save(query,quality=70)
            results = [dict(id=i,sources=[]) for i in [1,2]]
            prefer_reference(query,results,files,settings)
            self.assertEqual([r['id'] for r in results],[2,1])
            self.assertIn('画面匹配',results[0]['sources'])
            results.reverse()
            files[2]['mtime_ns'] += 1
            prefer_reference(query,results,files,settings)
            self.assertEqual(results[0]['id'],1)
            only_visible = [results[0]]
            prefer_reference(query,only_visible,files,settings)
            self.assertEqual(len(only_visible),1)
