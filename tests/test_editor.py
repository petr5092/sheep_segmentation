"""Tk editor tests using one synthetic image; skipped without a graphical display."""
from copy import deepcopy
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from editor import GREEN, PolygonEditor


class GeometryTests(unittest.TestCase):
    def test_contains_and_projection(self):
        polygon = [(0, 0), (10, 0), (10, 10), (0, 10)]
        self.assertTrue(PolygonEditor._contains((5, 5), polygon))
        self.assertTrue(PolygonEditor._contains((10, 5), polygon))
        self.assertFalse(PolygonEditor._contains((11, 5), polygon))
        self.assertFalse(PolygonEditor._contains((5, 5), []))
        distance, point = PolygonEditor._segment((4, 3), (0, 0), (10, 0))
        self.assertEqual((distance, point), (3, (4, 0)))
        self.assertEqual(PolygonEditor._segment((3, 0), (0, 0), (0, 0)), (3, (0, 0)))


class EditorTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Нет графического дисплея Tk: {exc}')
        self.addCleanup(self.root.destroy)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'image.png'
        Image.new('RGB', (512, 512), '#9aaf93').save(self.path)
        self.changes, self.messages, self.selections = [], [], []
        self.editor = PolygonEditor(self.root, lambda: self.changes.append(True),
                                    self.messages.append, lambda: self.selections.append(True))
        self.assertEqual(self.selections, [])  # Construction must not notify a half-built parent.
        self.editor.pack(fill='both', expand=True)
        self.root.geometry('800x500+0+0')
        self.root.update()
        self.bounds = (0, 128, 511, 383)
        self.polygons = [[(40, 150), (150, 150), (150, 230), (40, 230)],
                         [(250, 150), (360, 150), (360, 230), (250, 230)],
                         [(410, 280), (480, 280), (480, 350), (410, 350)]]
        self.editor.load(self.path, self.polygons, self.bounds)
        self.root.update()
        self.assertEqual(len(self.selections), 1)
        self.assertEqual(self.editor.canvas.find_withtag('placeholder'), ())
        self.assertEqual(len(self.editor.canvas.find_withtag('bitmap')), 1)

    def event(self, point, state=0):
        x, y = self.editor._screen(point)
        return SimpleNamespace(x=x, y=y, state=state)

    def click(self, point, state=0):
        event = self.event(point, state)
        self.editor._press(event)
        self.editor._release(event)

    def test_fit_uses_photo_and_coordinate_round_trip(self):
        editor = self.editor
        width, height = editor.canvas.winfo_width(), editor.canvas.winfo_height()
        expected = min((width - 28) / 512, (height - 28) / 256)
        self.assertAlmostEqual(editor.scale, expected)
        self.assertAlmostEqual(editor._screen((0, 128))[0], (width - 512 * expected) / 2)
        self.assertAlmostEqual(editor._screen((0, 128))[1], (height - 256 * expected) / 2)
        for point in ((0, 128), (250.125, 200.5), (511, 383)):
            actual = editor._point(*editor._screen(point))
            self.assertAlmostEqual(actual[0], point[0])
            self.assertAlmostEqual(actual[1], point[1])
        self.assertFalse(editor._inside((20, 127)))
        self.assertTrue(editor._inside((511, 383)))

    def test_all_vertices_are_green_round_handles_in_both_modes(self):
        editor = self.editor
        for mode in ('draw', 'select'):
            editor.set_mode(mode)
            editor.select_polygon(1)
            handles = editor.canvas.find_withtag('vertices')
            self.assertEqual(len(handles), 12)
            for handle in handles:
                self.assertEqual(editor.canvas.type(handle), 'oval')
                self.assertEqual(editor.canvas.itemcget(handle, 'fill'), GREEN)
                self.assertEqual(float(editor.canvas.itemcget(handle, 'width')), 1)
                x0, y0, x1, y1 = editor.canvas.coords(handle)
                self.assertEqual((x1 - x0, y1 - y0), (6, 6))
            self.assertEqual(editor.mode, mode)
        self.assertFalse(self.changes)

    def test_close_point_and_enter_with_nearby_second_vertex(self):
        editor = self.editor
        self.click((180, 280))
        self.click((182, 280))  # Within ten screen pixels; this must remain a second point.
        self.assertEqual(len(editor.pending), 2)
        self.assertEqual(len(editor.polygons), 3)
        self.click((182, 310))
        editor._hover(self.event((180, 280)))
        self.assertTrue(editor.canvas.find_withtag('rubber'))
        first = editor.canvas.find_withtag('pending_vertex')[0]
        x0, y0, x1, y1 = editor.canvas.coords(first)
        self.assertEqual((x1 - x0, y1 - y0), (10, 10))
        self.click((180, 280))
        self.assertEqual(len(editor.polygons), 4)
        self.assertEqual(editor.pending, [])
        self.assertEqual(editor.selected, 3)
        for point in ((200, 280), (240, 280), (220, 320)):
            self.click(point)
        self.assertEqual(editor.close_polygon(), 'break')
        self.assertEqual(len(editor.polygons), 5)

    def test_bitmap_is_not_rebuilt_by_cursor_or_drag(self):
        editor = self.editor
        photo = editor.photo
        with patch('editor.ImageTk.PhotoImage', side_effect=AssertionError('Bitmap rebuilt')):
            self.click((180, 280))
            for point in ((200, 290), (205, 295), (210, 300)):
                editor._hover(self.event(point))
            editor.cancel_polygon()
            editor.set_mode('select')
            editor._press(self.event((250, 150)))
            editor._motion(self.event((260, 160)))
            editor._release(self.event((260, 160)))
        self.assertIs(editor.photo, photo)

    def test_direct_drag_unselected_vertex_and_invalid_rollback(self):
        editor = self.editor
        editor.set_mode('select')
        self.assertIsNone(editor.selected)
        editor._press(self.event((250, 150)))
        self.assertEqual(editor.selected, 1)
        self.assertIsNotNone(editor.drag)
        editor.delete_selected()
        self.assertEqual(len(editor.polygons), 3)
        editor._motion(self.event((260, 160)))
        editor._release(self.event((260, 160)))
        self.assertEqual(editor.polygons[1][0], (260, 160))
        before, changes = deepcopy(editor.polygons), len(self.changes)
        editor._press(self.event((260, 160)))
        editor._motion(self.event((-10, 100)))
        editor._release(self.event((-10, 100)))
        self.assertEqual(editor.polygons, before)
        self.assertEqual(len(self.changes), changes)
        self.assertTrue(self.messages)

    def test_insert_edge_delete_vertex_and_reject_triangle_deletion(self):
        editor = self.editor
        editor.set_mode('select')
        self.click((95, 150))
        self.assertEqual(editor.selected, 0)
        self.assertEqual(len(editor.polygons[0]), 5)
        self.assertEqual(editor.polygons[0][1], (95, 150))
        self.click((95, 150), state=1)
        self.assertEqual(editor.polygons[0], self.polygons[0])
        self.click((40, 150), state=1)
        self.assertEqual(len(editor.polygons[0]), 3)
        before, changes = deepcopy(editor.polygons), len(self.changes)
        self.click((150, 150), state=1)
        self.assertEqual(editor.polygons, before)
        self.assertEqual(len(self.changes), changes)
        self.assertTrue(self.messages)

    def test_hidden_not_clickable_selection_reveals_and_load_resets(self):
        editor = self.editor
        editor.set_mode('select')
        before = deepcopy(editor.polygons)
        editor.select_polygon(0)
        editor.toggle_visibility(0)
        self.assertIsNone(editor.selected)
        self.assertEqual(editor.hidden, {0})
        self.assertEqual(editor.canvas.find_withtag('polygon:0'), ())
        self.assertEqual(len(editor.canvas.find_withtag('vertices')), 8)
        self.click((40, 150))
        self.assertIsNone(editor.selected)
        self.assertIsNone(editor.drag)
        self.assertFalse(self.changes)
        self.assertEqual(editor.polygons, before)
        editor.select_polygon(0)
        self.assertEqual(editor.hidden, set())
        self.assertEqual(editor.selected, 0)
        self.assertEqual(editor.mode, 'select')
        editor.toggle_visibility(2)
        editor.load(self.path, before, self.bounds)
        self.assertEqual(editor.hidden, set())
        self.assertIsNone(editor.selected)

    def test_drawing_never_deletes_preceding_mask_and_hidden_indices_follow_delete(self):
        editor = self.editor
        editor.select_polygon(1)
        self.click((180, 280))
        self.assertIsNone(editor.selected)
        editor.delete_selected()
        self.assertEqual(len(editor.polygons), 3)
        self.assertEqual(len(editor.pending), 1)
        editor.cancel_polygon()
        editor.toggle_visibility(2)
        editor.select_polygon(0)
        editor.delete_selected()
        self.assertEqual(len(editor.polygons), 2)
        self.assertEqual(editor.hidden, {1})

    def test_manual_view_survives_resize_and_reset_restores_auto_fit(self):
        editor = self.editor
        before_polygons = deepcopy(editor.polygons)
        center = (editor.canvas.winfo_width() / 2, editor.canvas.winfo_height() / 2)
        anchor = editor._point(*center)
        editor.zoom_by(1.7)
        self.assertFalse(editor.auto_fit)
        self.assertAlmostEqual(editor._point(*center)[0], anchor[0])
        self.assertAlmostEqual(editor._point(*center)[1], anchor[1])
        editor._pan_start(SimpleNamespace(x=100, y=100))
        editor._pan_move(SimpleNamespace(x=130, y=120))
        scale, offset = editor.scale, list(editor.offset)
        self.root.geometry('1000x600+0+0')
        self.root.update()
        self.assertEqual((editor.scale, editor.offset), (scale, offset))
        editor.reset_view()
        self.assertTrue(editor.auto_fit)
        self.assertNotEqual(editor.scale, scale)
        self.assertEqual(editor.polygons, before_polygons)
        self.assertFalse(self.changes)
        self.root.geometry('900x540+0+0')
        self.root.update()
        expected = min((editor.canvas.winfo_width() - 28) / 512,
                       (editor.canvas.winfo_height() - 28) / 256)
        self.assertAlmostEqual(editor.scale, expected)


if __name__ == '__main__':
    unittest.main()
