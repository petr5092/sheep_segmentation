"""Interactive polygon canvas. Coordinates always belong to the prepared image."""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk
from project import validate_polygon

COLORS = ['#15803d', '#2563eb', '#d97706', '#9333ea', '#dc2626', '#0891b2', '#db2777']


class PolygonEditor(ttk.Frame):
    def __init__(self, master, on_change, on_message):
        super().__init__(master)
        self.on_change, self.on_message = on_change, on_message
        self.canvas = tk.Canvas(self, background='#e5ebe8', highlightthickness=0, cursor='crosshair', takefocus=True)
        self.canvas.pack(fill='both', expand=True)
        self.image = None
        self.photo = None
        self.polygons = []
        self.pending = []
        self.selected = None
        self.bounds = (0, 0, 0, 0)
        self.scale, self.offset = 1.0, [0.0, 0.0]
        self.mode = 'draw'
        self.drag = None
        self.pan = None
        self.canvas.bind('<Configure>', self._resize)
        self.canvas.bind('<Button-1>', self._press)
        self.canvas.bind('<B1-Motion>', self._motion)
        self.canvas.bind('<ButtonRelease-1>', self._release)
        self.canvas.bind('<Button-2>', self._pan_start)
        self.canvas.bind('<B2-Motion>', self._pan_move)
        self.canvas.bind('<Button-3>', self._pan_start)
        self.canvas.bind('<B3-Motion>', self._pan_move)
        self.canvas.bind('<MouseWheel>', self._wheel)
        self.canvas.bind('<Button-4>', lambda e: self._zoom(e.x, e.y, 1.15))
        self.canvas.bind('<Button-5>', lambda e: self._zoom(e.x, e.y, 1 / 1.15))
        self.canvas.bind('<Return>', lambda e: self.close_polygon())
        self.canvas.bind('<BackSpace>', lambda e: self.undo_point())
        self.canvas.bind('<Escape>', lambda e: self.cancel_polygon())
        self.canvas.bind('<Delete>', lambda e: self.delete_selected())

    def load(self, path, polygons, bounds):
        with Image.open(path) as source:
            self.image = source.convert('RGB')
        self.polygons = [[tuple(p) for p in poly] for poly in polygons]
        self.bounds = tuple(bounds)
        self.pending, self.selected, self.drag = [], None, None
        self.reset_view()

    def set_mode(self, mode):
        self.mode = mode
        self.canvas.configure(cursor='crosshair' if mode == 'draw' else 'arrow')
        self.redraw()

    def _resize(self, event):
        if self.image is not None:
            self.redraw()
        else:
            self.canvas.delete('all')
            self.canvas.create_text(event.width / 2, event.height / 2, text='Создайте или откройте проект', fill='#64746c', font=('Segoe UI', 17))

    def reset_view(self):
        if self.image is None:
            return
        self.update_idletasks()
        w, h = max(100, self.canvas.winfo_width()), max(100, self.canvas.winfo_height())
        iw, ih = self.image.size
        self.scale = min((w - 36) / iw, (h - 36) / ih)
        self.offset = [(w - iw * self.scale) / 2, (h - ih * self.scale) / 2]
        self.redraw()

    def _screen(self, point):
        return point[0] * self.scale + self.offset[0], point[1] * self.scale + self.offset[1]

    def _point(self, x, y):
        return (x - self.offset[0]) / self.scale, (y - self.offset[1]) / self.scale

    def _inside(self, point):
        l, t, r, b = self.bounds
        return l <= point[0] <= r and t <= point[1] <= b

    def _press(self, event):
        self.canvas.focus_set()
        if self.image is None:
            return
        point = self._point(event.x, event.y)
        if self.mode == 'draw':
            if self.pending and math.dist(self._screen(self.pending[0]), (event.x, event.y)) <= 10:
                self.close_polygon()
            elif self._inside(point):
                self.pending.append(point)
                self.on_change()
                self.redraw()
            else:
                self.on_message('Точку нужно поставить внутри фотографии, вне полей.')
            return
        if self.selected is not None:
            for i, vertex in enumerate(self.polygons[self.selected]):
                if math.dist(self._screen(vertex), (event.x, event.y)) <= 9:
                    self.drag = (self.selected, i, list(self.polygons[self.selected]))
                    return
        self.selected = None
        for i in reversed(range(len(self.polygons))):
            if self._contains(point, self.polygons[i]):
                self.selected = i
                break
        self.redraw()

    @staticmethod
    def _contains(point, polygon):
        x, y = point
        inside = False
        previous = polygon[-1]
        for current in polygon:
            x1, y1 = previous
            x2, y2 = current
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
            previous = current
        return inside

    def _motion(self, event):
        if self.drag is not None:
            poly, vertex, _ = self.drag
            self.polygons[poly][vertex] = self._point(event.x, event.y)
            self.redraw()

    def _release(self, event):
        if self.drag is None:
            return
        poly, _, original = self.drag
        self.drag = None
        try:
            validate_polygon(self.polygons[poly], self.bounds)
        except ValueError as exc:
            self.polygons[poly] = original
            self.on_message(str(exc))
        else:
            if self.polygons[poly] != original:
                self.on_change()
        self.redraw()

    def close_polygon(self):
        if not self.pending:
            return 'break'
        try:
            validate_polygon(self.pending, self.bounds)
        except ValueError as exc:
            self.on_message(str(exc))
            return 'break'
        self.polygons.append(list(self.pending))
        self.selected = len(self.polygons) - 1
        self.pending = []
        self.on_change()
        self.redraw()
        return 'break'

    def undo_point(self):
        if self.pending:
            self.pending.pop()
            self.on_change()
            self.redraw()
        return 'break'

    def cancel_polygon(self):
        if self.pending:
            self.pending = []
            self.on_change()
            self.redraw()
        return 'break'

    def delete_selected(self):
        if self.drag is not None:
            return 'break'
        if self.selected is not None:
            del self.polygons[self.selected]
            self.selected = None
            self.on_change()
            self.redraw()
        return 'break'

    def _pan_start(self, event):
        self.pan = (event.x, event.y, *self.offset)

    def _pan_move(self, event):
        if self.pan:
            x, y, ox, oy = self.pan
            self.offset = [ox + event.x - x, oy + event.y - y]
            self.redraw()

    def _wheel(self, event):
        self._zoom(event.x, event.y, 1.15 if event.delta > 0 else 1 / 1.15)
        return 'break'

    def _zoom(self, x, y, factor):
        if self.image is None:
            return
        anchor = self._point(x, y)
        self.scale = max(0.08, min(8.0, self.scale * factor))
        self.offset = [x - anchor[0] * self.scale, y - anchor[1] * self.scale]
        self.redraw()

    def redraw(self):
        self.canvas.delete('all')
        if self.image is None:
            return
        # Crop to the viewport before resizing: zooming never creates a huge bitmap.
        cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        iw, ih = self.image.size
        x0 = max(0, int(-self.offset[0] / self.scale))
        y0 = max(0, int(-self.offset[1] / self.scale))
        x1 = min(iw, math.ceil((cw - self.offset[0]) / self.scale))
        y1 = min(ih, math.ceil((ch - self.offset[1]) / self.scale))
        if x1 > x0 and y1 > y0:
            base = self.image.convert('RGBA')
            overlay = Image.new('RGBA', base.size)
            painter = ImageDraw.Draw(overlay)
            for i, poly in enumerate(self.polygons):
                color = COLORS[i % len(COLORS)]
                rgb = tuple(int(color[k:k + 2], 16) for k in (1, 3, 5))
                painter.polygon(poly, fill=(*rgb, 82), outline=(*rgb, 255), width=2)
            visible = Image.alpha_composite(base, overlay).crop((x0, y0, x1, y1))
            visible = visible.resize((max(1, round((x1 - x0) * self.scale)), max(1, round((y1 - y0) * self.scale))), Image.Resampling.BILINEAR)
            self.photo = ImageTk.PhotoImage(visible)
            self.canvas.create_image(*self._screen((x0, y0)), anchor='nw', image=self.photo)
        for i, poly in enumerate(self.polygons):
            color = COLORS[i % len(COLORS)]
            points = [v for point in poly + [poly[0]] for v in self._screen(point)]
            self.canvas.create_line(*points, fill=color, width=3 if i == self.selected else 2)
            x, y = self._screen(poly[0])
            self.canvas.create_oval(x - 12, y - 25, x + 12, y - 1, fill=color, outline='white')
            self.canvas.create_text(x, y - 13, text=str(i + 1), fill='white', font=('Segoe UI', 10, 'bold'))
            if i == self.selected and self.mode == 'select':
                for point in poly:
                    x, y = self._screen(point)
                    self.canvas.create_oval(x - 5, y - 5, x + 5, y + 5, fill='white', outline=color, width=2)
        if self.pending:
            coords = [v for point in self.pending for v in self._screen(point)]
            if len(self.pending) > 1:
                self.canvas.create_line(*coords, fill='#166534', width=2, dash=(5, 3))
            for i, point in enumerate(self.pending):
                x, y = self._screen(point)
                radius = 6 if i == 0 else 4
                self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius, fill='#22c55e', outline='white', width=2)
