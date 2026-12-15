"""Gallery and export-selector integration tests; skip without a Tk display."""
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import gallery as gallery_module
from gallery import AnnotationGallery
from interface import Application
from project import Project


class GalleryTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Нет графического дисплея Tk: {exc}')
        self.addCleanup(self.root.destroy)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        source = Path(folder.name) / 'source'
        source.mkdir()
        for i in range(8):
            Image.new('RGB', (240, 180), (70 + i * 10, 120, 80)).save(source / f'{i:02}.png')
        self.project = Project.create(source, Path(folder.name) / 'project', 512)
        polygon = [(100, 140), (220, 140), (180, 260)]
        for i in range(6):
            self.project.save(i, [polygon], 'accepted' if i % 2 == 0 else 'draft')
        self.project.save(6, [], 'negative')
        self.app = Application(self.root)
        self.root.geometry('960x620+0+0')
        self.root.update()
        self.app.attach(self.project)
        self.errors = self.enterContext(patch('interface.messagebox.showerror'))
        self.info = self.enterContext(patch('interface.messagebox.showinfo'))
        self.enterContext(patch('interface.messagebox.askyesno', return_value=True))
        self.answer = self.enterContext(patch('interface.messagebox.askyesnocancel', return_value=True))
        self.addCleanup(self.close_gallery)

    def close_gallery(self):
        window = getattr(self.app, 'gallery', None)
        if window is not None and window.winfo_exists():
            window.close()

    def test_preview_paging_masks_and_edit(self):
        self.app.load_frame(1)
        with patch('gallery.render_frame', wraps=gallery_module.render_frame) as render:
            self.app.open_gallery()
            self.root.update()
            window = self.app.gallery
            self.assertEqual(window.indices, list(range(6)))
            self.assertEqual(window.position, 1)
            self.assertIn('01.png', window.caption.cget('text'))
            self.assertIn('овец: 1', window.caption.cget('text'))
            self.assertIs(self.root.grab_current(), window)
            initial_calls = render.call_count
            window.navigate(1)
            self.assertEqual(render.call_count, initial_calls + 1)
            window.show_masks.set(False)
            window.toggle_masks()
            self.assertEqual(render.call_count, initial_calls + 2)
            self.assertFalse(render.call_args.args[2])
            self.assertLessEqual(len(window.thumbnail_images), window.PAGE_SIZE)
            window.change_page(1)
            self.assertEqual(len(window.thumbnail_images), 1)
            self.assertTrue(window.show_position(5))
            self.assertIn('05.png', window.caption.cget('text'))
            window.edit()
        self.assertFalse(window.winfo_exists())
        self.assertEqual(self.app.index, 5)
        self.assertEqual(self.app.editor.mode, 'select')
        self.assertFalse(self.app.dirty)
        self.errors.assert_not_called()

    def test_unsaved_contour_and_cancel(self):
        self.app.editor.pending = [(120, 140)]
        self.app.dirty = True
        self.answer.return_value = None
        self.app.open_gallery()
        self.assertFalse(hasattr(self.app, 'gallery'))
        self.answer.return_value = True
        self.app.open_gallery()  # Saving cannot silently drop an unfinished contour.
        self.assertFalse(hasattr(self.app, 'gallery'))
        self.assertEqual(self.app.editor.pending, [(120, 140)])
        self.info.assert_called()
        self.answer.return_value = False
        self.app.open_gallery()
        self.assertTrue(self.app.gallery.show_position(1))
        self.app.gallery.edit()
        self.assertEqual(self.app.index, 1)
        self.assertEqual(self.app.editor.pending, [])

    def test_read_failure_and_empty_gallery(self):
        original = gallery_module.render_frame
        def render(project, index, show_masks=True):
            if index == 0:
                raise OSError('Кадр недоступен')
            return original(project, index, show_masks)
        with patch('gallery.render_frame', side_effect=render):
            self.app.open_gallery()
            window = self.app.gallery
            self.assertIsNone(window.current_image)
            self.assertEqual(str(window.edit_button.cget('state')), 'disabled')
            window.navigate(1)
            self.assertIsNotNone(window.current_image)
            self.assertEqual(str(window.edit_button.cget('state')), 'normal')
            window.close()
        self.errors.assert_called()
        with patch('gallery.visualization_indices', return_value=[]):
            self.app.gallery = AnnotationGallery(self.root, self.project, lambda i: True)
            self.assertEqual(str(self.app.gallery.edit_button.cget('state')), 'disabled')
            self.assertEqual(self.app.gallery.thumbnail_images, [])
            self.app.gallery.close()
        before = set(self.root.winfo_children())
        with patch('gallery.visualization_indices', side_effect=ValueError('Ошибка проекта')):
            self.app.open_gallery()
        self.assertEqual(set(self.root.winfo_children()), before)

    def test_export_choice_and_compact_layout(self):
        for format_name, target in (('COCO', 'export_coco'), ('YOLO Segmentation', 'export_yolo'), ('PNG с разметкой', 'export_visualizations')):
            with self.subTest(format=format_name), patch(f'interface.{target}', return_value=(self.project.root / 'exports', 3, 3)) as exporter:
                self.app.export_format.set(format_name)
                self.app.export()
                exporter.assert_called_once_with(self.app.project)
                if format_name == 'YOLO Segmentation':
                    self.assertIn('train и val совпадают', self.info.call_args.args[1])
                    self.assertIn('отдельная выборка', self.info.call_args.args[1])
        self.app.export_format.set('COCO')
        with patch('interface.export_coco', return_value=(self.project.root, 3, 3)) as exporter:
            self.app.export()
            exporter.assert_called_once()
        self.app.dirty = True
        with patch('interface.export_yolo') as exporter:
            self.app.export('YOLO Segmentation')
            exporter.assert_not_called()
        self.app.dirty = False
        def buttons(widget):
            for child in widget.winfo_children():
                if child.winfo_class() == 'TButton':
                    yield child
                yield from buttons(child)
        for width, height in ((960, 620), (1250, 668)):
            self.root.geometry(f'{width}x{height}+0+0')
            self.root.update()
            labels = []
            for button in buttons(self.root):
                labels.append(button.cget('text'))
                self.assertTrue(button.winfo_ismapped())
                self.assertGreater(button.winfo_width(), 40)
                self.assertGreater(button.winfo_height(), 20)
                self.assertGreaterEqual(button.winfo_rootx(), self.root.winfo_rootx())
                self.assertGreaterEqual(button.winfo_rooty(), self.root.winfo_rooty())
                self.assertLessEqual(button.winfo_rootx() + button.winfo_width(), self.root.winfo_rootx() + width)
                self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), self.root.winfo_rooty() + height)
            self.assertIn('Просмотр разметки', labels)
            self.assertIn('Экспорт…', labels)
            self.assertGreaterEqual(self.app.editor.canvas.winfo_height(), 160)
            self.assertGreaterEqual(self.app.editor.canvas.winfo_width(), 300)


if __name__ == '__main__':
    unittest.main()
