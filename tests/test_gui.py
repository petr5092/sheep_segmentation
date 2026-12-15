"""Tk integration smoke test; requires Pillow and a usable graphical display."""
import tempfile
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
