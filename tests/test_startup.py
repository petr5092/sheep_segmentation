"""Persistence tests use temporary projects and never touch the user's app data."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from project import Project
from startup import Startup, configure, local_project_path


class StartupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        source = self.folder / 'source'
        source.mkdir()
        for i in range(2):
            Image.new('RGB', (160, 90), 'green').save(source / f'{i}.png')
        self.demo = Project.create(source, self.folder / 'demo', 512)
        self.polygon = [(100, 160), (200, 160), (180, 260)]
        self.demo.save(0, [self.polygon], 'accepted')
        self.base = self.folder / 'state'

    def manager(self):
        return Startup(self.base, self.demo.root)

    def test_first_copy_is_editable_and_source_is_preserved(self):
        project, index = self.manager().choose()
        self.assertEqual(project.root, self.base / 'Projects/Demo')
        self.assertEqual(index, 1)
        self.assertEqual(project.load(0), [self.polygon])
        project.save(0, [], 'draft')
        second, _ = self.manager().choose()
        self.assertEqual(second.load(0), [])
        self.assertEqual(self.demo.load(0), [self.polygon])
        self.assertEqual(second.frames[0]['status'], 'draft')

    def test_last_project_and_frame_persist(self):
        other = Project.create(self.folder / 'source', self.folder / 'other', 512)
        manager = self.manager()
        manager.remember(other, 1)
        restored, index = self.manager().choose()
        self.assertEqual((restored.root, index), (other.root, 1))
        manager.remember(other, 50)
        self.assertEqual(self.manager().choose()[1], 0)

    def test_missing_last_project_restores_existing_demo_without_overwrite(self):
        manager = self.manager()
        project, _ = manager.choose()
        project.save(0, [], 'draft')
        manager.state = {'project': str(self.folder / 'missing'), 'frame': 0}
        manager.flush()
        manager = self.manager()
        restored, _ = manager.choose()
        self.assertTrue(manager.notice)
        self.assertEqual(restored.load(0), [])
        self.assertEqual(self.demo.load(0), [self.polygon])

    def test_corrupt_last_image_falls_back_to_saved_demo(self):
        other = Project.create(self.folder / 'source', self.folder / 'other', 512)
        manager = self.manager()
        manager.remember(other, 1)
        other.image_path(1).write_bytes(b'broken')
        restored, _ = manager.choose()
        self.assertEqual(restored.root, self.base / 'Projects/Demo')
        self.assertTrue(manager.notice)

    def test_network_paths_rejected_before_project_access(self):
        for path in ('//server/share', r'\\server\share', r'\\?\UNC\server\share', 'relative'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                local_project_path(path)
        manager = self.manager()
        manager.state = {'project': '//server/share'}
        real_open = Project.open
        def checked(path):
            self.assertNotEqual(str(path), '//server/share')
            return real_open(path)
        with patch('startup.Project.open', side_effect=checked):
            manager.choose()
        self.assertTrue(manager.notice)

    def test_interrupted_copy_never_leaves_partial_demo(self):
        with patch('startup.shutil.copytree', side_effect=OSError('full disk')):
            with self.assertRaises(OSError):
                self.manager().demo_project()
        self.assertFalse((self.base / 'Projects/Demo').exists())
        self.assertEqual(list((self.base / 'Projects').iterdir()), [])
        self.assertTrue(self.manager().demo_project().load(0))

    def test_corrupt_state_can_recover_but_existing_bad_demo_is_preserved(self):
        self.base.mkdir()
        (self.base / 'session.json').write_text('broken')
        manager = self.manager()
        project, _ = manager.choose()
        annotation = project.root / project.frames[0]['annotation']
        annotation.write_text('broken')
        with self.assertRaises(ValueError):
            self.manager().demo_project()
        self.assertEqual(annotation.read_text(), 'broken')

    def test_missing_bundled_demo_keeps_normal_source_start(self):
        self.assertIsNone(configure(object(), base=self.base, demo=self.folder / 'absent'))
        self.assertFalse(self.base.exists())

    def test_intro_shown_once_and_frame_restored(self):
        class FakeApp:
            def __init__(self):
                self.root = None
                self.startup_manager = None
            def attach(app, project):
                app.project, app.index = project, 0
                app.startup_manager.remember(project, 0)
            def load_frame(app, index):
                app.index = index
                app.startup_manager.remember(app.project, index)
            def status(app, text):
                app.message = text
            def set_mode(app, mode):
                app.mode = mode
        with patch('tkinter.messagebox.showinfo') as intro:
            first = FakeApp()
            configure(first, base=self.base, demo=self.demo.root)
            self.assertEqual((first.index, first.mode), (1, 'select'))
            intro.assert_called_once()
            first.load_frame(0)
            second = FakeApp()
            configure(second, base=self.base, demo=self.demo.root)
            self.assertEqual(second.index, 0)
            intro.assert_called_once()


class DemoLabelTests(unittest.TestCase):
    def test_scenes_are_numbered_while_time_is_retained_in_status(self):
        from interface import frame_label, frame_context
        video = {'name': 'Sheep.webm', 'timestamp_ms': 12012}
        frame = {'name': '02-Under-tree · extracted.png', 'video': video}
        self.assertEqual(frame_label(frame, 19), '20 · У дерева')
        self.assertEqual(frame_context(frame), 'Sheep.webm · 00:00:12.012')
        self.assertEqual(frame_label({'name': 'ordinary.png'}), 'ordinary.png')
        self.assertEqual(frame_label({'name': 'clip.png', 'video': video}, 19), '00:00:12.012')

    def test_save_and_negative_keep_numbered_scene(self):
        import tkinter as tk
        from interface import Application
        from unittest.mock import patch
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        source = base / 'source'
        source.mkdir()
        Image.new('RGB', (160, 90), 'green').save(source / 'frame.png')
        p = Project.create(source, base / 'project', 512)
        p.frames[0]['name'] = '03-Fence · frame.png'
        app = Application(root)
        app.attach(p)
        app.editor.polygons = [[(100, 160), (200, 160), (180, 260)]]
        self.assertTrue(app.save('accepted'))
        self.assertEqual(app.tree.item('0', 'values')[0], '01 · Ограда')
        with patch('interface.messagebox.askyesno', return_value=True):
            app.negative()
        self.assertEqual(app.tree.item('0', 'values')[0], '01 · Ограда')


if __name__ == '__main__':
    unittest.main()
