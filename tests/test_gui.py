"""Tk integration smoke test; requires Pillow and a usable graphical display."""
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from interface import Application
from project import Project


class GuiWorkflowTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Нет графического дисплея Tk: {exc}')
        self.addCleanup(self.root.destroy)
        self.dialogs = {}
        for name in ('showerror', 'showinfo', 'askyesno', 'askyesnocancel'):
            self.dialogs[name] = self.enterContext(patch(f'interface.messagebox.{name}'))
        self.dialogs['askyesno'].return_value = True
        self.dialogs['askyesnocancel'].return_value = True
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        source = self.folder / 'source'
        source.mkdir()
        for name in ('01.png', '02.jpg', '03.png'):
            Image.new('RGB', (240, 180), '#dbe9d2').save(source / name)
        self.project = Project.create(source, self.folder / 'project', 512)
        self.app = Application(self.root)
        self.root.geometry('1250x668+0+0')
        self.root.update()
        self.app.attach(self.project)
        self.root.update()

    def click(self, point):
        x, y = self.app.editor._screen(point)
        canvas = self.app.editor.canvas
        canvas.event_generate('<Button-1>', x=round(x), y=round(y))
        canvas.event_generate('<ButtonRelease-1>', x=round(x), y=round(y))
        self.root.update()

    def draw(self):
        for point in ((100, 140), (220, 140), (180, 260)):
            self.click(point)
        self.app.editor.close_polygon()
        self.assertEqual(len(self.app.editor.polygons), 1)

    def wait_import(self):
        deadline = time.monotonic() + 4
        while self.app._importing and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(self.app._importing, 'Импорт не завершился через очередь Tk')

    def test_video_import_attaches_project(self):
        app = self.app
        video = self.folder / 'clip.mp4'
        target = self.folder / 'from_video'
        imported = Project.create(self.folder / 'source', target, 512)
        for index, frame in enumerate(imported.frames):
            frame['video'] = {'name': video.name, 'timestamp_ms': 1001 + index * 500,
                              'frame_index': 30 + index * 15, 'rotation_degrees': 0}
        def fake_import(source, root, size, interval, progress, cancelled):
            self.assertEqual((source, root, size, interval), (video, target, 512, 0.5))
            self.assertFalse(cancelled())
            progress(3, 1.0)
            return imported
        with patch('interface.filedialog.askopenfilename', return_value=str(video)), \
             patch('interface.filedialog.askdirectory', return_value=str(target)), \
             patch('interface.simpledialog.askstring', return_value='0,5'), \
             patch('interface.simpledialog.askinteger', return_value=512), \
             patch('interface.import_video', side_effect=fake_import) as importer:
            app.open_video()
            self.assertTrue(app._importing)
            app.open_video()  # A second launch is ignored while the modal import runs.
            self.wait_import()
            importer.assert_called_once()
        self.assertIs(app.project, imported)
        self.assertEqual(app.index, 0)
        self.assertEqual(app.tree.selection(), ('0',))
        self.assertFalse(app.dirty)
        self.assertIsNone(self.root.grab_current())
        self.assertEqual(app.tree.item('0', 'values')[0], '00:00:01.001')
        self.assertIn('clip.mp4 · 00:00:01.001', app.message.get())
        app.navigate(1)
        self.assertEqual(app.tree.item('1', 'values')[0], '00:00:01.501')
        self.assertIn('clip.mp4 · 00:00:01.501', app.message.get())
        self.assertTrue(app.save('draft'))
        self.assertEqual(app.tree.item('1', 'values')[0], '00:00:01.501')
        self.assertIn('clip.mp4 · 00:00:01.501', app.message.get())
        self.dialogs['showerror'].assert_not_called()

    def test_video_cancel_and_error_preserve_project(self):
        app, previous = self.app, self.app.project
        def cancelled_import(source, root, size, interval, progress, cancelled):
            progress(1, 0.0)
            deadline = time.monotonic() + 2
            while not cancelled() and time.monotonic() < deadline:
                time.sleep(0.01)
            if cancelled():
                raise InterruptedError('Импорт отменён')
            raise RuntimeError('Отмена не получена')
        with patch('interface.import_video', side_effect=cancelled_import):
            app._start_video_import(self.folder / 'clip.mov', self.folder / 'unused', 512, 1)
            app.close()  # Closing during import requests cancellation and keeps Tk alive.
            self.wait_import()
        self.assertIs(app.project, previous)
        self.assertTrue(self.root.winfo_exists())
        self.assertIn('отменён', app.message.get())
        self.dialogs['showerror'].assert_not_called()
        with patch('interface.import_video', side_effect=ValueError('Повреждённое видео')):
            app._start_video_import(self.folder / 'bad.mp4', self.folder / 'unused', 512, 1)
            self.wait_import()
        self.assertIs(app.project, previous)
        self.assertEqual(app.index, 0)
        self.dialogs['showerror'].assert_called_once()

    def test_object_list_selection_visibility_and_navigation(self):
        app, editor = self.app, self.app.editor
        self.draw()
        for point in ((300, 150), (440, 150), (380, 280)):
            self.click(point)
        editor.close_polygon()
        self.root.update()
        self.assertEqual(app.objects.get_children(), ('0', '1'))
        self.assertEqual(app.objects.item('1', 'values')[1], 'Овца 002')
        app.set_mode('select')
        self.click((170, 180))
        self.assertEqual(app.objects.selection(), ('0',))
        app.objects.selection_set('1')
        self.root.update()
        self.assertEqual(editor.selected, 1)
        self.assertEqual(editor.mode, 'select')
        # A checkbox click changes visibility, never the annotation data.
        polygons = [list(poly) for poly in editor.polygons]
        x, y, width, height = app.objects.bbox('1', 'visible')
        app.object_click(SimpleNamespace(x=x + width // 2, y=y + height // 2))
        self.assertIn(1, editor.hidden)
        self.assertEqual(editor.polygons, polygons)
        self.assertEqual(app.objects.item('1', 'values')[0], '☐')
        editor.select_polygon(1)
        self.assertNotIn(1, editor.hidden)
        self.assertEqual(app.objects.item('1', 'values')[0], '☑')
        app.set_mode('draw')
        self.click((100, 140))
        pending = list(editor.pending)
        x, y, width, height = app.objects.bbox('0', 'name')
        app.object_click(SimpleNamespace(x=x + 15, y=y + height // 2))
        self.assertEqual(editor.pending, pending)
        self.assertEqual(editor.mode, 'draw')
        editor.cancel_polygon()
        app.set_mode('select')
        editor.select_polygon(1)
        editor.delete_selected()
        self.root.update()
        self.assertEqual(app.objects.get_children(), ('0',))
        self.assertEqual(len(editor.polygons), 1)
        editor.toggle_visibility(0)
        hidden = set(editor.hidden)
        with patch.object(app.project, 'save', side_effect=OSError('Ошибка записи')):
            app.negative()
        self.assertEqual(editor.hidden, hidden)
        self.assertEqual(len(editor.polygons), 1)
        self.assertEqual(app.objects.get_children(), ('0',))
        app.negative()
        self.assertEqual(editor.hidden, set())
        self.assertEqual(app.objects.get_children(), ())
        app.navigate(1)
        self.assertEqual(app.index, 1)
        self.assertEqual(app.objects.get_children(), ())
        self.assertEqual(editor.hidden, set())

    def test_edit_save_reopen_export(self):
        app, editor = self.app, self.app.editor
        # All lower actions remain reachable at a 1366x768 laptop-sized viewport.
        buttons = []
        def collect(widget):
            for child in widget.winfo_children():
                if child.winfo_class() == 'TButton':
                    buttons.append(child)
                collect(child)
        collect(self.root)
        accept = next(button for button in buttons if button.cget('text') == 'Принять кадр')
        self.assertTrue(accept.winfo_ismapped())
        self.assertLessEqual(accept.winfo_rooty() + accept.winfo_height(), self.root.winfo_rooty() + self.root.winfo_height())
        for width, height in ((1250, 668), (960, 620)):
            with self.subTest(viewport=(width, height)):
                self.root.geometry(f'{width}x{height}+0+0')
                self.root.update()
                for button in buttons:
                    self.assertTrue(button.winfo_ismapped(), button.cget('text'))
                    self.assertGreater(button.winfo_width(), 40, button.cget('text'))
                    self.assertGreater(button.winfo_height(), 20, button.cget('text'))
                    self.assertGreaterEqual(button.winfo_rootx(), self.root.winfo_rootx())
                    self.assertGreaterEqual(button.winfo_rooty(), self.root.winfo_rooty())
                    self.assertLessEqual(button.winfo_rootx() + button.winfo_width(), self.root.winfo_rootx() + width)
                    self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), self.root.winfo_rooty() + height)
                self.assertGreaterEqual(editor.canvas.winfo_height(), 160)
                self.assertGreaterEqual(editor.canvas.winfo_width(), 300)
        self.root.geometry('1250x668+0+0')
        self.root.update()
        editor.reset_view()
        self.assertEqual(app.tree.item('0', 'values')[0], '01.png')
        self.draw()
        app.mode.set('select')
        app.change_mode()
        self.assertEqual(str(app.undo_button.cget('state')), 'disabled')
        self.click((170, 180))
        self.assertEqual(editor.selected, 0)
        old = editor.polygons[0][0]
        x, y = editor._screen(old)
        editor._press(SimpleNamespace(x=x, y=y))
        self.assertIsNotNone(editor.drag)
        # Delete while moving a vertex must not invalidate the active drag.
        editor.delete_selected()
        self.assertEqual(len(editor.polygons), 1)
        x, y = editor._screen((110, 150))
        editor._motion(SimpleNamespace(x=x, y=y))
        editor._release(SimpleNamespace(x=x, y=y))
        self.assertAlmostEqual(editor.polygons[0][0][0], 110.0)
        self.assertAlmostEqual(editor.polygons[0][0][1], 150.0)
        self.assertTrue(app.save('accepted'))
        self.assertFalse(app.dirty)
        app.navigate(1)
        self.assertEqual(app.index, 1)
        app.mode.set('draw')
        app.change_mode()
        self.assertEqual(str(app.undo_button.cget('state')), 'normal')
        self.click((100, 140))
        self.assertFalse(app.save('draft'))
        self.dialogs['showinfo'].assert_called()
        app.navigate(1)  # Save-and-leave also refuses unfinished contours.
        self.assertEqual(app.index, 1)
        self.dialogs['askyesnocancel'].return_value = None
        self.assertFalse(app.confirm_leave())
        app.close()
        self.assertTrue(self.root.winfo_exists())
        self.assertEqual(len(editor.pending), 1)
        app.undo_button.invoke()
        self.assertEqual(editor.pending, [])
        self.assertTrue(app.save('draft'))
        self.draw()
        app.negative()
        self.assertEqual(editor.polygons, [])
        self.assertEqual(app.project.frames[1]['status'], 'negative')
        app.navigate(1)
        self.assertEqual(app.index, 2)
        self.draw()
        self.assertTrue(app.save('draft'))
        app.attach(Project.open(self.project.root))
        self.assertEqual([frame['status'] for frame in app.project.frames], ['accepted', 'negative', 'draft'])
        self.assertEqual(len(editor.polygons), 1)
        self.dialogs['showinfo'].reset_mock()
        app.export()
        self.dialogs['showinfo'].assert_called_once()
        report = self.dialogs['showinfo'].call_args.args[1]
        self.assertIn('Кадров: 2', report)
        self.assertIn('Масок овец: 1', report)
        self.assertIn(str(self.project.root), report)
        self.assertTrue(list((self.project.root / 'exports').rglob('*.json')))
        self.dialogs['showerror'].assert_not_called()


if __name__ == '__main__':
    unittest.main()
