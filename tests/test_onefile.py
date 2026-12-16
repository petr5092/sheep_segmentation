"""One-file packaging keeps distinct scene files and rejects unreviewed content."""
import tempfile
from pathlib import Path
import shutil
import unittest
import zipfile

from PIL import Image
from project import Project
from tools.onefile import assemble_demo, payload_members, SCENES


class OneFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.source, self.reviewed = self.base / 'source', self.base / 'reviewed'
        self.source.mkdir()
        self.reviewed.mkdir()
        images = self.base / 'input'
        images.mkdir()
        Image.new('RGB', (40, 30), 'green').save(images / 'same.png')
        self.polygons = [[(100, 100), (160, 100), (130, 170)]]
        for scene in SCENES:
            p = Project.create(images, self.source / scene, 512)
            p.save(0, self.polygons, 'accepted')
            (self.reviewed / scene).mkdir()
            shutil.copyfile(p.root / 'project.json', self.reviewed / scene / 'project.json')
            shutil.copytree(p.root / 'annotations', self.reviewed / scene / 'annotations')
            (self.reviewed / scene / 'SOURCES.md').write_text('Reviewed attribution')

    def test_merge_retains_unique_paths_and_originals(self):
        dest = self.base / 'demo'
        self.assertEqual(assemble_demo(self.source, self.reviewed, dest, expected=(3, 3)), (3, 3))
        project = Project.open(dest)
        for i, scene in enumerate(SCENES):
            frame = project.frames[i]
            self.assertTrue(Path(frame['original']).name.startswith(scene + '_'))
            self.assertEqual(project.load(i), self.polygons)
            original = Project.open(self.source / scene)
            self.assertEqual((dest / frame['original']).read_bytes(),
                             (original.root / original.frames[0]['original']).read_bytes())
        self.assertEqual(len(set(f['fixed'] for f in project.frames)), 3)
        self.assertEqual((dest / 'SOURCES.md').read_text(), 'Reviewed attribution')
        self.assertFalse(any(dest.rglob('*.webm')))
        self.assertEqual(list((dest / 'exports').iterdir()), [])

    def test_unreviewed_annotation_is_refused(self):
        p = Project.open(self.source / SCENES[0])
        p.save(0, [[(110, 110), (160, 110), (130, 170)]], 'accepted')
        with self.assertRaisesRegex(ValueError, 'Unreviewed annotation'):
            assemble_demo(self.source, self.reviewed, self.base / 'demo', expected=None)

    def test_existing_demo_is_never_replaced(self):
        dest = self.base / 'demo'
        dest.mkdir()
        sentinel = dest / 'user.json'
        sentinel.write_text('user data')
        with self.assertRaises(ValueError):
            assemble_demo(self.source, self.reviewed, dest, expected=None)
        self.assertEqual(sentinel.read_text(), 'user data')

    def test_bad_zip_paths_and_case_collisions_are_refused(self):
        cases = [['../outside'], ['elsewhere/x'],
                 ['SheepSegmentation/SheepSegmentation.exe', 'SheepSegmentation/SHEEPSEGMENTATION.EXE']]
        for i, names in enumerate(cases):
            file = self.base / f'{i}.zip'
            with zipfile.ZipFile(file, 'w') as archive:
                for name in names:
                    archive.writestr(name, 'test')
            with zipfile.ZipFile(file) as archive, self.assertRaises(ValueError):
                payload_members(archive)
