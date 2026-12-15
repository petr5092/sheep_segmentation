"""Polygon editing in prepared-image coordinates; bitmap and vector layers stay separate."""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk
from project import validate_polygon

GREEN = '#39ff14'
EDGE = '#29e82c'
RIM = '#16451d'


class PolygonEditor(ttk.Frame):
    def __init__(self, master, on_change, on_message, on_selection=None):
        super().__init__(master)
        self.on_change, self.on_message = on_change, on_message
        self.on_selection = on_selection or (lambda: None)
        self.canvas = tk.Canvas(self, background='#22272b', highlightthickness=0,
                                cursor='crosshair', takefocus=True)
        self.canvas.pack(fill='both', expand=True)
        self.image = self.photo = None
        self.polygons, self.pending = [], []
        self.hidden = set()
        self.selected = None
        self.bounds = (0, 0, 0, 0)
        self.scale, self.offset = 1.0, [0.0, 0.0]
        self.auto_fit = True
        self.mode = 'draw'
        self.drag = self.pan = self.cursor = None
        for sequence, handler in (
            ('<Configure>', self._resize), ('<Button-1>', self._press),
            ('<Motion>', self._hover), ('<B1-Motion>', self._motion),
            ('<ButtonRelease-1>', self._release), ('<Button-2>', self._pan_start),
            ('<B2-Motion>', self._pan_move), ('<Button-3>', self._pan_start),
            ('<B3-Motion>', self._pan_move), ('<MouseWheel>', self._wheel),
            ('<Leave>', self._leave),
        ):
            self.canvas.bind(sequence, handler)
        self.canvas.bind('<Button-4>', lambda e: self._zoom(e.x, e.y, 1.15))
        self.canvas.bind('<Button-5>', lambda e: self._zoom(e.x, e.y, 1 / 1.15))
        self.canvas.bind('<Return>', lambda e: self.close_polygon())
        self.canvas.bind('<BackSpace>', lambda e: self.undo_point())
        self.canvas.bind('<Escape>', lambda e: self.cancel_polygon())
        self.canvas.bind('<Delete>', lambda e: self.delete_selected())

    def load(self, path, polygons, bounds):
        with Image.open(path) as source:
            image = source.convert('RGB')
        if self.image is not None:
            self.image.close()
        self.image = image
        self.polygons = [[tuple(point) for point in polygon] for polygon in polygons]
        self.bounds = tuple(bounds)
        self.pending, self.selected, self.drag = [], None, None
        self.hidden = set()
        self.cursor = self.pan = None
        self.reset_view()
        self.on_selection()

    def set_mode(self, mode):
        if mode not in {'draw', 'select'}:
            raise ValueError('Неизвестный режим редактора.')
        if self.drag is not None:
            polygon, _, original = self.drag
            self.polygons[polygon] = original
            self.drag = None
        self.mode = mode
        self.canvas.configure(cursor='crosshair' if mode == 'draw' else 'arrow')
        self.redraw()

    def select_polygon(self, index):
        if index is not None and (type(index) is not int or not 0 <= index < len(self.polygons)):
            raise ValueError('Номер маски вне диапазона.')
        self.selected = index
        if index is not None:
            self.hidden.discard(index)
        self.redraw()
        self.on_selection()

    def toggle_visibility(self, index):
        if type(index) is not int or not 0 <= index < len(self.polygons):
            raise ValueError('Номер маски вне диапазона.')
        if index in self.hidden:
            self.hidden.remove(index)
        else:
            self.hidden.add(index)
            if self.selected == index:
                self.selected = None
            if self.drag is not None and self.drag[0] == index:
                self.polygons[index] = self.drag[2]
                self.drag = None
        self.redraw()
        self.on_selection()

    def _resize(self, event):
        if self.image is None:
            self.canvas.delete('all')
            self.canvas.create_text(event.width / 2, event.height / 2,
                                    text='Создайте или откройте проект', fill='#b9c3c0',
                                    font=('Segoe UI', 16), tags='placeholder')
        else:
            if self.auto_fit:
                self._fit(event.width, event.height)
            self.redraw(bitmap=True)

    def _fit(self, width, height):
        left, top, right, bottom = self.bounds
        iw, ih = right - left + 1, bottom - top + 1
        self.scale = max(0.001, min(max(1, width - 28) / iw, max(1, height - 28) / ih))
        self.offset = [(width - iw * self.scale) / 2 - left * self.scale,
                       (height - ih * self.scale) / 2 - top * self.scale]

    def reset_view(self):
        self.auto_fit = True
        if self.image is not None:
            self._fit(max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height()))
            self.redraw(bitmap=True)

    def zoom_by(self, factor):
        self._zoom(self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2, factor)

    def _screen(self, point):
        return point[0] * self.scale + self.offset[0], point[1] * self.scale + self.offset[1]

    def _point(self, x, y):
        return (x - self.offset[0]) / self.scale, (y - self.offset[1]) / self.scale

    def _inside(self, point):
        left, top, right, bottom = self.bounds
        return left <= point[0] <= right and top <= point[1] <= bottom

    def _visible(self):
        order = [i for i in reversed(range(len(self.polygons))) if i not in self.hidden]
        if self.selected in order:
            order.remove(self.selected)
            order.insert(0, self.selected)
        return order

    @staticmethod
    def _segment(point, start, end):
        dx, dy = end[0] - start[0], end[1] - start[1]
        denominator = dx * dx + dy * dy
        amount = 0 if not denominator else max(0, min(1, ((point[0] - start[0]) * dx
                                                         + (point[1] - start[1]) * dy) / denominator))
        projected = (start[0] + amount * dx, start[1] + amount * dy)
        return math.dist(point, projected), projected

    def _hit_vertex(self, x, y):
        best, distance = None, 8.0
        for index in self._visible():
            for vertex, point in enumerate(self.polygons[index]):
                delta = math.dist(self._screen(point), (x, y))
                if delta < distance:
                    best, distance = (index, vertex), delta
        return best

    def _hit_edge(self, x, y):
        best, distance = None, 6.0
        for index in self._visible():
            polygon = self.polygons[index]
            for vertex, start in enumerate(polygon):
                end = polygon[(vertex + 1) % len(polygon)]
                delta, projected = self._segment((x, y), self._screen(start), self._screen(end))
                if delta < distance:
                    best, distance = (index, vertex + 1, self._point(*projected)), delta
        return best

    def _press(self, event):
        self.canvas.focus_set()
        if self.image is None:
            return
        self.cursor = (event.x, event.y)
        point = self._point(event.x, event.y)
        if self.mode == 'draw':
            if len(self.pending) >= 3 and math.dist(self._screen(self.pending[0]), self.cursor) <= 10:
                self.close_polygon()
            elif self._inside(point):
                if not self.pending:
                    self.selected = None
                    self.on_selection()
                self.pending.append(point)
                self.on_change()
                self.redraw()
            else:
                self.on_message('Точку нужно поставить внутри фотографии, вне полей.')
            return
        hit = self._hit_vertex(event.x, event.y)
        if hit is not None:
            index, vertex = hit
            self.select_polygon(index)
            if getattr(event, 'state', 0) & 1:
                candidate = list(self.polygons[index])
                del candidate[vertex]
                self._replace(index, candidate)
            else:
                self.drag = (index, vertex, list(self.polygons[index]))
            return
        edge = self._hit_edge(event.x, event.y)
        if edge is not None:
            index, vertex, projected = edge
            self.select_polygon(index)
            candidate = list(self.polygons[index])
            candidate.insert(vertex, projected)
            self._replace(index, candidate)
            return
        self.select_polygon(next((i for i in self._visible() if self._contains(point, self.polygons[i])), None))

    @staticmethod
    def _contains(point, polygon):
        if len(polygon) < 3:
            return False
        x, y = point
        inside = False
        for start, end in zip(polygon, polygon[1:] + polygon[:1]):
            if PolygonEditor._segment(point, start, end)[0] <= 1e-9:
                return True
            if ((start[1] > y) != (end[1] > y)
                    and x < (end[0] - start[0]) * (y - start[1]) / (end[1] - start[1]) + start[0]):
                inside = not inside
        return inside

    def _replace(self, index, candidate):
        try:
            validate_polygon(candidate, self.bounds)
        except ValueError as exc:
            self.on_message(str(exc))
        else:
            if candidate != self.polygons[index]:
                self.polygons[index] = candidate
                self.on_change()
        self.redraw()

    def _hover(self, event):
        self.cursor = (event.x, event.y)
        if self.mode == 'draw' and self.pending:
            self._draw_preview()

    def _leave(self, event):
        self.cursor = None
        self._draw_preview()

    def _motion(self, event):
        self.cursor = (event.x, event.y)
        if self.drag is not None:
            index, vertex, _ = self.drag
            self.polygons[index][vertex] = self._point(event.x, event.y)
            self.redraw()
        elif self.mode == 'draw':
            self._draw_preview()

    def _release(self, event):
        if self.drag is None:
            return
        index, _, original = self.drag
        candidate = self.polygons[index]
        self.polygons[index] = original
        self.drag = None
        self._replace(index, candidate)

    def close_polygon(self):
        if not self.pending:
            return 'break'
        try:
            validate_polygon(self.pending, self.bounds)
        except ValueError as exc:
            self.on_message(str(exc))
            return 'break'
        self.polygons.append(list(self.pending))
        self.pending = []
        self.selected = len(self.polygons) - 1
        self.hidden.discard(self.selected)
        self.on_change()
        self.redraw()
        self.on_selection()
        return 'break'

    def undo_point(self):
        if self.pending:
            self.pending.pop()
            self.on_change()
            self.redraw()
        return 'break'

    def cancel_polygon(self):
        if self.drag is not None:
            index, _, original = self.drag
            self.polygons[index] = original
            self.drag = None
            self.redraw()
        elif self.pending:
            self.pending = []
            self.on_change()
            self.redraw()
        return 'break'

    def delete_selected(self):
        if self.drag is not None or self.pending:
            return 'break'
        if self.selected is not None:
            index = self.selected
            del self.polygons[index]
            self.hidden = {i - 1 if i > index else i for i in self.hidden if i != index}
            self.selected = None
            self.on_change()
            self.redraw()
            self.on_selection()
        return 'break'

    def _pan_start(self, event):
        self.pan = (event.x, event.y, *self.offset)

    def _pan_move(self, event):
        if self.pan is not None and self.image is not None:
            self.auto_fit = False
            x, y, ox, oy = self.pan
            self.offset = [ox + event.x - x, oy + event.y - y]
            self.redraw(bitmap=True)

    def _wheel(self, event):
        if event.delta:
            self._zoom(event.x, event.y, 1.15 if event.delta > 0 else 1 / 1.15)
        return 'break'

    def _zoom(self, x, y, factor):
        if not isinstance(factor, (int, float)) or not math.isfinite(factor) or factor <= 0:
            raise ValueError('Масштаб должен быть положительным числом.')
        if self.image is not None:
            anchor = self._point(x, y)
            self.scale = max(0.01, min(64.0, self.scale * factor))
            self.offset = [x - anchor[0] * self.scale, y - anchor[1] * self.scale]
            self.auto_fit = False
            self.redraw(bitmap=True)

    def _render_image(self):
        self.canvas.delete('placeholder')
        self.canvas.delete('bitmap')
        if self.image is None:
            self.photo = None
            return
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        left, top, right, bottom = self.bounds
        x0 = max(left, math.floor(-self.offset[0] / self.scale))
        y0 = max(top, math.floor(-self.offset[1] / self.scale))
        x1 = min(right + 1, math.ceil((width - self.offset[0]) / self.scale))
        y1 = min(bottom + 1, math.ceil((height - self.offset[1]) / self.scale))
        if x1 > x0 and y1 > y0:
            cropped = self.image.crop((x0, y0, x1, y1))
            visible = cropped.resize((max(1, round((x1 - x0) * self.scale)),
                                      max(1, round((y1 - y0) * self.scale))), Image.Resampling.BILINEAR)
            self.photo = ImageTk.PhotoImage(visible, master=self.canvas)
            self.canvas.create_image(*self._screen((x0, y0)), anchor='nw', image=self.photo, tags='bitmap')
            self.canvas.tag_lower('bitmap')
            cropped.close()
            visible.close()
        else:
            self.photo = None

    def redraw(self, *, bitmap=False):
        if bitmap:
            self._render_image()
        self.canvas.delete('overlay')
        if self.image is None:
            return
        for index, polygon in enumerate(self.polygons):
            if index in self.hidden or not polygon:
                continue
            coordinates = [value for point in polygon for value in self._screen(point)]
            tags = ('overlay', f'polygon:{index}')
            self.canvas.create_polygon(*coordinates, fill=GREEN, stipple='gray12', outline='', tags=tags)
            closed = coordinates + coordinates[:2]
            if index == self.selected:
                self.canvas.create_line(*closed, fill='#fff29a', width=3.5, tags=tags)
            self.canvas.create_line(*closed, fill=EDGE, width=1.2, tags=tags)
            x, y = self._screen(polygon[0])
            self.canvas.create_text(x + 8, y - 10, text=str(index + 1), fill='#142c19',
                                    font=('Segoe UI', 9), tags=tags)
            self.canvas.create_text(x + 7, y - 11, text=str(index + 1), fill='#ddffd1',
                                    font=('Segoe UI', 9), tags=tags)
        # Draw every visible vertex last, so crossing contours never cover the handles.
        for index, polygon in enumerate(self.polygons):
            if index not in self.hidden:
                for vertex, point in enumerate(polygon):
                    x, y = self._screen(point)
                    self.canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=GREEN,
                                            outline=RIM, width=1,
                                            tags=('overlay', 'vertices', f'polygon:{index}', f'vertex:{index}:{vertex}'))
        self._draw_preview()

    def _draw_preview(self):
        self.canvas.delete('preview')
        if not self.pending:
            return
        coordinates = [value for point in self.pending for value in self._screen(point)]
        if len(self.pending) > 1:
            self.canvas.create_line(*coordinates, fill=EDGE, width=1.2, tags='preview')
        closing = (self.mode == 'draw' and self.cursor is not None and len(self.pending) >= 3
                   and math.dist(self._screen(self.pending[0]), self.cursor) <= 10)
        if self.mode == 'draw' and self.cursor is not None:
            target = self._screen(self.pending[0]) if closing else self.cursor
            self.canvas.create_line(*self._screen(self.pending[-1]), *target,
                                    fill=EDGE, width=1.2, dash=(4, 3), tags=('preview', 'rubber'))
        for index, point in enumerate(self.pending):
            x, y = self._screen(point)
            radius = 5 if index == 0 and closing else 3
            self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                    fill='#fff29a' if index == 0 and closing else GREEN,
                                    outline=RIM, width=1, tags=('preview', 'pending_vertex'))
