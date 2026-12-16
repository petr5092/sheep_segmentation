"""Local desktop interface for Sheep Segmentation."""
from pathlib import Path
import os
from queue import Empty, Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from editor import PolygonEditor
from project import Project
from export import export_coco, export_yolo, export_visualizations
from gallery import AnnotationGallery
from video_import import import_video

STATUSES = {'new': 'Новый', 'draft': 'Черновик', 'accepted': 'Принят', 'negative': 'Нет овец'}


def frame_label(frame, index=None):
    """Show scene numbers in bundled demos and ordinary video timecodes elsewhere."""
    if index is not None:
        for prefix, scene in [('01-Pasture · ', 'Пастбище'), ('02-Under-tree · ', 'У дерева'), ('03-Fence · ', 'Ограда')]:
            if frame['name'].startswith(prefix):
                return f'{index + 1:02d} · {scene}'
    video = frame.get('video')
    if not isinstance(video, dict):
        return frame['name']
    seconds, milliseconds = divmod(int(video['timestamp_ms']), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}.{milliseconds:03d}'


def frame_context(frame):
    video = frame.get('video')
    return f"{video['name']} · {frame_label(frame)}" if isinstance(video, dict) else frame['name']


class Application:
    def __init__(self, root):
        self.root, self.project, self.index = root, None, None
        self.startup_manager = None
        self.dirty = self.loading = self._importing = False
        self._syncing_objects = False
        self._icons = []
        root.title('Sheep Segmentation')
        root.geometry(f'{min(1280, max(960, root.winfo_screenwidth() - 70))}x{min(820, max(620, root.winfo_screenheight() - 100))}')
        root.minsize(960, 620)
        root.configure(background='#f4f6f5')
        root.protocol('WM_DELETE_WINDOW', self.close)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', font=('Segoe UI', 10), background='#f4f6f5', foreground='#263b30')
        style.configure('TButton', padding=(8, 5), background='#e7ece9', borderwidth=0)
        style.map('TButton', background=[('active', '#d2e7d9')])
        style.configure('Tool.TButton', font=('Segoe UI', 9), padding=(3, 4), anchor='center')
        style.configure('Active.Tool.TButton', background='#cdebd7')
        style.configure('Accent.TButton', background='#15803d', foreground='white')
        style.map('Accent.TButton', background=[('active', '#166534')], foreground=[('active', 'white')])
        style.configure('Treeview', background='white', fieldbackground='white', rowheight=25, borderwidth=0)
        style.configure('Treeview.Heading', font=('Segoe UI', 9, 'bold'), padding=4)
        style.map('Treeview', background=[('selected', '#cce8d6')], foreground=[('selected', '#14532d')])
        style.configure('Horizontal.TProgressbar', background='#16a34a', troughcolor='#e1e9e4', borderwidth=0)
        from startup import bundled_directory
        has_demo = (bundled_directory() / 'demo/project.json').is_file()
        menu = tk.Menu(root)
        root.configure(menu=menu)
        for title, commands in (
            ('Файл', [('Создать из фотографий…', self.create_project), ('Открыть проект…', self.open_project), ('Открыть видео…', self.open_video), ('Сохранить черновик', lambda: self.save('draft')), ('Просмотр разметки', self.open_gallery), ('Открыть демонстрацию', self.open_demo), ('Папка текущего проекта', self.open_project_folder), ('Экспорт COCO…', lambda: self.export('COCO')), ('Экспорт YOLO Segmentation…', lambda: self.export('YOLO Segmentation')), ('Экспорт PNG с разметкой…', lambda: self.export('PNG с разметкой')), ('Выход', self.close)]),
            ('Правка', [('Создать полигон (W)', lambda: self.set_mode('draw')), ('Редактировать (E)', lambda: self.set_mode('select')), ('Отменить вершину (Ctrl+Z)', lambda: self.editor.undo_point()), ('Удалить маску (Delete)', lambda: self.editor.delete_selected())]),
            ('Вид', [('Вписать фотографию', lambda: self.editor.reset_view()), ('Увеличить', lambda: self.editor.zoom_by(1.2)), ('Уменьшить', lambda: self.editor.zoom_by(1 / 1.2))]),
            ('Помощь', [('Управление', self.show_help), ('Первый запуск', self.show_quickstart)])):
            submenu = tk.Menu(menu, tearoff=False)
            for label, command in commands:
                if label == 'Открыть демонстрацию' and not has_demo:
                    continue
                submenu.add_command(label=label, command=command)
            menu.add_cascade(label=title, menu=submenu)
        self.message = tk.StringVar(value='Меню Файл: открыть проект, создать из фотографий или открыть видео.')
        bottom = ttk.Frame(root, padding=(8, 4))
        bottom.pack(side='bottom', fill='x')
        self.frame_label = ttk.Label(bottom, text='', width=22, anchor='e')
        self.frame_label.pack(side='right')
        ttk.Label(bottom, textvariable=self.message, width=1, anchor='w').pack(side='left', fill='x', expand=True)
        body = ttk.Frame(root, padding=5)
        body.pack(fill='both', expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        tools = ttk.Frame(body)
        tools.grid(row=0, column=0, sticky='ns', padx=(0, 5))
        self.mode = tk.StringVar(value='draw')
        for text, icon, command, attribute in (
            ('Открыть', 'open', self.open_project, None),
            ('Сохранить', 'save', lambda: self.save('draft'), None),
            ('Назад', 'left', lambda: self.navigate(-1), None),
            ('Вперёд', 'right', lambda: self.navigate(1), None),
            ('Полигон W', 'polygon', lambda: self.set_mode('draw'), 'draw_button'),
            ('Правка E', 'edit', lambda: self.set_mode('select'), 'select_button'),
            ('↶ Точка', 'undo', lambda: self.editor.undo_point(), 'undo_button'),
            ('Удалить', 'delete', lambda: self.editor.delete_selected(), None),
            ('Вписать', 'fit', lambda: self.editor.reset_view(), None)):
            image = self.make_icon(icon)
            button = ttk.Button(tools, text=text, image=image, compound='top', width=10, style='Tool.TButton', command=command)
            button.pack(fill='x', pady=(0, 3))
            if attribute:
                setattr(self, attribute, button)
        center = ttk.Frame(body)
        center.grid(row=0, column=1, sticky='nsew')
        self.project_label = ttk.Label(center, text='Одна овца — один полигон', width=20, padding=(5, 3))
        self.project_label.pack(fill='x')
        self.editor = PolygonEditor(center, self.changed, self.status, on_selection=self.sync_objects)
        self.editor.canvas.configure(width=320, height=180)
        self.editor.pack(fill='both', expand=True)
        right = ttk.Frame(body, width=250, padding=(7, 0, 0, 0))
        right.grid(row=0, column=2, sticky='nsew')
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        right.rowconfigure(3, weight=2)
        ttk.Label(right, text='КЛАСС   ● Овца', font=('Segoe UI', 10, 'bold'), padding=(4, 6)).grid(row=0, column=0, sticky='ew')
        object_panel = ttk.Frame(right)
        object_panel.grid(row=1, column=0, sticky='nsew')
        self.objects = ttk.Treeview(object_panel, columns=('visible', 'name'), show='headings', selectmode='browse', height=5)
        self.objects.heading('visible', text='✓')
        self.objects.heading('name', text='Объекты')
        self.objects.column('visible', width=30, minwidth=30, stretch=False, anchor='center')
        self.objects.column('name', width=175, minwidth=90)
        object_scroll = ttk.Scrollbar(object_panel, orient='vertical', command=self.objects.yview)
        self.objects.configure(yscrollcommand=object_scroll.set)
        self.objects.pack(side='left', fill='both', expand=True)
        object_scroll.pack(side='right', fill='y')
        self.objects.bind('<<TreeviewSelect>>', self.select_object)
        self.objects.bind('<Button-1>', self.object_click)
        self.objects.bind('<space>', self.object_visibility)
        ttk.Label(right, text='КАДРЫ', font=('Segoe UI', 9, 'bold'), padding=(4, 7)).grid(row=2, column=0, sticky='ew')
        files = ttk.Frame(right)
        files.grid(row=3, column=0, sticky='nsew')
        self.tree = ttk.Treeview(files, columns=('name', 'status'), show='headings', selectmode='browse', height=6)
        self.tree.heading('name', text='Файл')
        self.tree.heading('status', text='Статус')
        self.tree.column('name', width=135, minwidth=65)
        self.tree.column('status', width=78, minwidth=70, stretch=False)
        scroll = ttk.Scrollbar(files, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.tree.bind('<<TreeviewSelect>>', self.select_frame)
        self.progress_label = ttk.Label(right, text='Нет проекта', padding=(0, 5))
        self.progress_label.grid(row=4, column=0, sticky='ew')
        self.progress = ttk.Progressbar(right)
        self.progress.grid(row=5, column=0, sticky='ew', pady=(0, 6))
        actions = ttk.Frame(right)
        actions.grid(row=6, column=0, sticky='ew')
        ttk.Button(actions, text='Принять кадр', style='Accent.TButton', command=lambda: self.save('accepted')).pack(side='left', fill='x', expand=True)
        ttk.Button(actions, text='Нет овец', command=self.negative).pack(side='left', padx=(4, 0))
        ttk.Button(right, text='Просмотр разметки', style='Accent.TButton', command=self.open_gallery).grid(row=7, column=0, sticky='ew', pady=(5, 0))
        self.export_format = tk.StringVar(value='COCO')
        ttk.Combobox(right, textvariable=self.export_format, values=('COCO', 'YOLO Segmentation', 'PNG с разметкой'), state='readonly', width=20).grid(row=8, column=0, sticky='ew', pady=(5, 3))
        ttk.Button(right, text='Экспорт…', command=self.export).grid(row=9, column=0, sticky='ew')
        root.bind('<Control-s>', lambda e: self.shortcut(lambda: self.save('draft')))
        root.bind('<Control-Return>', lambda e: self.shortcut(lambda: self.save('accepted')))
        self.editor.canvas.bind('<Control-Return>', lambda e: self.shortcut(lambda: self.save('accepted')))
        root.bind('<Alt-Left>', lambda e: self.navigate(-1))
        root.bind('<Alt-Right>', lambda e: self.navigate(1))
        for sequence, command in (('<Key-w>', lambda: self.set_mode('draw')), ('<Key-e>', lambda: self.set_mode('select')), ('<Control-z>', lambda: self.editor.undo_point())):
            root.bind(sequence, lambda e, command=command: self.shortcut(command))
        for sequence, command in (('<Return>', self.editor.close_polygon), ('<Escape>', self.editor.cancel_polygon), ('<Delete>', self.editor.delete_selected), ('<BackSpace>', self.editor.undo_point)):
            root.bind(sequence, lambda e, command=command: self.shortcut(command) if e.widget is not self.editor.canvas else None)
        for sequence, command in (('<Key-Cyrillic_tse>', lambda: self.set_mode('draw')), ('<Key-Cyrillic_u>', lambda: self.set_mode('select')), ('<Control-Cyrillic_ya>', self.editor.undo_point)):
            root.bind(sequence, lambda e, command=command: self.shortcut(command))
        self.sync_objects()

    def make_icon(self, name):
        """Small pixel drawings, independent of platform icon fonts and files."""
        paths = {
            'open': [[(2, 5), (8, 5), (10, 7), (20, 7), (18, 19), (2, 19), (2, 5)]],
            'save': [[(3, 3), (18, 3), (21, 6), (21, 21), (3, 21), (3, 3)], [(7, 3), (7, 10), (16, 10), (16, 3)], [(7, 21), (7, 15), (17, 15), (17, 21)]],
            'left': [[(17, 4), (7, 12), (17, 20)]],
            'right': [[(7, 4), (17, 12), (7, 20)]],
            'polygon': [[(4, 19), (8, 4), (20, 9), (17, 20), (4, 19)]],
            'edit': [[(4, 20), (7, 14), (17, 4), (21, 8), (11, 18), (4, 20)]],
            'undo': [[(8, 5), (3, 10), (8, 14)], [(3, 10), (15, 10), (20, 14), (19, 19)]],
            'delete': [[(5, 6), (19, 6)], [(9, 3), (15, 3)], [(7, 8), (8, 21), (17, 21), (18, 8)], [(11, 10), (11, 18)], [(14, 10), (14, 18)]],
            'fit': [[(3, 9), (3, 3), (9, 3)], [(15, 3), (21, 3), (21, 9)], [(21, 15), (21, 21), (15, 21)], [(9, 21), (3, 21), (3, 15)]]}
        icon = tk.PhotoImage(master=self.root, width=24, height=24)
        for path in paths[name]:
            for (x1, y1), (x2, y2) in zip(path, path[1:]):
                steps = max(abs(x2 - x1), abs(y2 - y1))
                for step in range(steps + 1):
                    x, y = round(x1 + (x2 - x1) * step / steps), round(y1 + (y2 - y1) * step / steps)
                    icon.put('#326249', to=(x, y, x + 2, y + 2))
        self._icons.append(icon)
        return icon

    def shortcut(self, command):
        if not self._importing:
            command()
        return 'break'

    def set_mode(self, mode):
        self.mode.set(mode)
        self.change_mode()

    def show_help(self):
        messagebox.showinfo('Управление', 'Файл → создать из фотографий, открыть видео или проект.\nW / Ц — создать полигон. E / У — редактировать.\nEnter или первая вершина — замкнуть.\nCtrl+Z / Backspace — отменить вершину. Esc — отменить контур.\nКлик по ребру — вставить вершину. Shift+клик — удалить вершину.\nDelete — удалить выбранную овцу. Ctrl+S — черновик.\nCtrl+Enter — принять кадр.\nКолесо — масштаб. Правая / средняя кнопка — перемещение.\nГалка в списке объектов — временная видимость маски.', parent=self.root)

    def sync_objects(self):
        if not hasattr(self, 'editor') or not hasattr(self, 'objects'):
            return
        self._syncing_objects = True
        try:
            expected = tuple(str(i) for i in range(len(self.editor.polygons)))
            for item in self.objects.get_children():
                if item not in expected:
                    self.objects.delete(item)
            for i, item in enumerate(expected):
                values = ('☐' if i in self.editor.hidden else '☑', f'Овца {i + 1:03d}')
                if self.objects.exists(item):
                    if tuple(self.objects.item(item, 'values')) != values:
                        self.objects.item(item, values=values)
                else:
                    self.objects.insert('', 'end', iid=item, values=values)
            selection = () if self.editor.selected is None else (str(self.editor.selected),)
            if self.objects.selection() != selection:
                self.objects.selection_set(selection)
                if selection:
                    self.objects.see(selection[0])
            self.mode.set(self.editor.mode)
            self.undo_button.configure(state='normal' if self.editor.mode == 'draw' else 'disabled')
            self.draw_button.configure(style='Active.Tool.TButton' if self.editor.mode == 'draw' else 'Tool.TButton')
            self.select_button.configure(style='Active.Tool.TButton' if self.editor.mode == 'select' else 'Tool.TButton')
        finally:
            self._syncing_objects = False

    def select_object(self, event=None):
        if self._syncing_objects or self._importing:
            return
        selection = self.objects.selection()
        if not selection:
            return
        index = int(selection[0])
        if self.editor.selected == index:
            return
        if self.editor.pending:
            self.status('Сначала замкните контур (Enter) или отмените его (Esc).')
            self.sync_objects()
            return
        self.set_mode('select')
        self.editor.select_polygon(index)

    def object_click(self, event):
        if self._importing:
            return 'break'
        item = self.objects.identify_row(event.y)
        if not item:
            return
        if self.editor.pending:
            self.status('Сначала замкните контур (Enter) или отмените его (Esc).')
            return 'break'
        if self.objects.identify_column(event.x) == '#1':
            self.editor.toggle_visibility(int(item))
            return 'break'
        # Selecting the already highlighted row must also switch to edit mode.
        self.set_mode('select')
        self.editor.select_polygon(int(item))
        return 'break'

    def object_visibility(self, event=None):
        if self.objects.selection() and not self.editor.pending and not self._importing:
            self.editor.toggle_visibility(int(self.objects.selection()[0]))
        return 'break'

    def status(self, text):
        self.message.set(text)

    def changed(self):
        self.dirty = True
        self.update_caption()
        self.sync_objects()
        self.status('Есть несохранённые изменения. Ctrl+S — сохранить черновик.')

    def update_caption(self):
        if self.project is not None and self.index is not None:
            name = self.project.frames[self.index]['name']
            self.frame_label.configure(text=f'{self.index + 1} / {len(self.project.frames)} · {len(self.editor.polygons)} масок' + (' *' if self.dirty else ''))
            self.root.title(f'{"* " if self.dirty else ""}{name} · Sheep Segmentation')

    def change_mode(self):
        if self._importing:
            return
        if self.mode.get() == 'select' and self.editor.pending:
            self.mode.set(self.editor.mode)
            self.status('Сначала замкните контур (Enter) или отмените его (Esc).')
            return
        self.editor.set_mode(self.mode.get())
        self.sync_objects()
        self.status('Выберите маску или вершину.' if self.mode.get() == 'select' else 'Обведите овцу точками. Enter — замкнуть контур.')

    def confirm_leave(self):
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel('Несохранённые изменения', 'Сохранить текущий кадр как черновик перед переходом?\n\nДа — сохранить; Нет — отбросить; Отмена — остаться.', parent=self.root)
        if answer is None:
            return False
        if answer:
            return self.save('draft')
        return True

    def open_video(self):
        if self._importing or not self.confirm_leave():
            return
        source = filedialog.askopenfilename(
            title='Открыть локальное видео', parent=self.root,
            filetypes=[('Видео', '*.mp4 *.mov *.m4v *.avi *.mkv *.webm'), ('Все файлы', '*.*')])
        if not source:
            return
        target = filedialog.askdirectory(title='Новая или пустая папка проекта из видео', parent=self.root, mustexist=False)
        if not target:
            return
        value = simpledialog.askstring('Интервал кадров', 'Сохранять кадр каждые N секунд (0,1–3600):', initialvalue='1', parent=self.root)
        if value is None:
            return
        try:
            interval = float(value.strip().replace(',', '.'))
            if not 0.1 <= interval <= 3600:
                raise ValueError
        except ValueError:
            messagebox.showerror('Неверный интервал', 'Укажите число от 0,1 до 3600 секунд.', parent=self.root)
            return
        size = simpledialog.askinteger('Размер кадра', 'Размер квадратного кадра: 512, 640 или 1024', initialvalue=640, parent=self.root)
        if size is None:
            return
        if size not in (512, 640, 1024):
            messagebox.showerror('Неверный размер', 'Выберите 512, 640 или 1024.', parent=self.root)
            return
        self._start_video_import(Path(source), Path(target), size, interval)

    def _start_video_import(self, source, target, size, interval):
        if self._importing:
            return
        self._importing = True
        self._import_cancel = Event()
        self._import_queue = Queue()
        dialog = self._import_dialog = tk.Toplevel(self.root)
        dialog.title('Импорт видео')
        dialog.transient(self.root)
        dialog.resizable(False, False)
        panel = ttk.Frame(dialog, padding=22)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='Извлекаем кадры из видео', font=('Segoe UI', 13, 'bold')).pack(anchor='w')
        self._import_text = tk.StringVar(value='Подготовка видео…')
        ttk.Label(panel, textvariable=self._import_text, width=48, padding=(0, 12)).pack(anchor='w')
        self._import_bar = ttk.Progressbar(panel, mode='indeterminate', length=360)
        self._import_bar.pack(fill='x', pady=(0, 12))
        self._import_bar.start(15)
        self._import_button = ttk.Button(panel, text='Отменить импорт', command=self._cancel_video_import)
        self._import_button.pack(anchor='e')
        dialog.protocol('WM_DELETE_WINDOW', self._cancel_video_import)
        dialog.grab_set()
        # Worker callbacks only write to a queue. All Tk access stays in after().
        updates, cancelled = self._import_queue, self._import_cancel
        def worker():
            try:
                result = import_video(source, target, size, interval,
                                      progress=lambda count, seconds: updates.put(('progress', (count, seconds))),
                                      cancelled=cancelled.is_set)
                updates.put(('done', result))
            except Exception as exc:
                updates.put(('error', exc))
        Thread(target=worker, name='video-import', daemon=True).start()
        self.root.after(70, self._poll_video_import)

    def _cancel_video_import(self):
        if self._importing:
            self._import_cancel.set()
            self._import_text.set('Отмена… Дождитесь очистки временных файлов.')
            self._import_button.configure(state='disabled')

    def _poll_video_import(self):
        if not self._importing:
            return
        while True:
            try:
                kind, value = self._import_queue.get_nowait()
            except Empty:
                self.root.after(70, self._poll_video_import)
                return
            if kind == 'progress':
                if not self._import_cancel.is_set():
                    count, seconds = value
                    self._import_text.set(f'Кадров: {count} · позиция видео: {seconds:.1f} с')
                continue
            self._import_bar.stop()
            self._import_dialog.grab_release()
            self._import_dialog.destroy()
            self._importing = False
            if kind == 'done':
                try:
                    self.attach(value)
                except Exception as exc:
                    messagebox.showerror('Не удалось открыть проект из видео', str(exc), parent=self.root)
            elif isinstance(value, InterruptedError):
                self.status('Импорт видео отменён. Текущий проект сохранён.')
            else:
                messagebox.showerror('Не удалось импортировать видео', str(value), parent=self.root)
            return

    def create_project(self):
        if self._importing:
            return
        if not self.confirm_leave():
            return
        source = filedialog.askdirectory(title='Папка исходных фотографий JPEG / PNG', parent=self.root)
        if not source:
            return
        target = filedialog.askdirectory(title='Отдельная пустая папка для нового проекта', parent=self.root, mustexist=False)
        if not target:
            return
        size = simpledialog.askinteger('Размер кадра', 'Размер квадратного кадра: 512, 640 или 1024\nПропорции сохраняются, свободное место заполняется полями.', initialvalue=640, parent=self.root)
        if size is None:
            return
        if size not in (512, 640, 1024):
            messagebox.showerror('Неверный размер', 'Выберите 512, 640 или 1024.', parent=self.root)
            return
        try:
            self.root.configure(cursor='watch')
            self.root.update_idletasks()
            project = Project.create(Path(source), Path(target), size)
            self.attach(project)
        except Exception as exc:
            messagebox.showerror('Не удалось создать проект', str(exc), parent=self.root)
        finally:
            self.root.configure(cursor='')

    def open_project(self):
        if self._importing:
            return
        if not self.confirm_leave():
            return
        target = filedialog.askdirectory(title='Открыть папку проекта', parent=self.root)
        if target:
            try:
                self.attach(Project.open(Path(target)))
            except Exception as exc:
                messagebox.showerror('Не удалось открыть проект', str(exc), parent=self.root)

    def attach(self, project):
        # Read the first frame before replacing the current, potentially dirty project.
        if not project.frames:
            raise ValueError('В проекте нет кадров.')
        first = project.load(0)
        self.editor.load(project.image_path(0), first, project.frames[0]['bounds'])
        self.project, self.index, self.dirty = project, 0, False
        self.loading = True
        try:
            self.tree.delete(*self.tree.get_children())
            for i, frame in enumerate(project.frames):
                self.tree.insert('', 'end', iid=str(i), values=(frame_label(frame, i), STATUSES.get(frame['status'], frame['status'])))
            self.tree.selection_set('0')
        finally:
            self.loading = False
        self.project_label.configure(text=f'{project.root} · {project.size} × {project.size}')
        self.update_progress()
        self.update_caption()
        first_frame = project.frames[0]
        if isinstance(first_frame.get('video'), dict):
            self.status(f'{frame_context(first_frame)} · {STATUSES[first_frame["status"]]}')
        else:
            self.status('Проект открыт. Обведите каждую овцу отдельной маской.')

        self.remember_session()

    def select_frame(self, event=None):
        if self._importing:
            return
        selection = self.tree.selection()
        if self.loading or not selection:
            return
        target = int(selection[0])
        if target == self.index:
            return
        if not self.confirm_leave():
            self.restore_selection()
            return
        self.load_frame(target)

    def restore_selection(self):
        if self.index is not None:
            self.loading = True
            self.tree.selection_set(str(self.index))
            self.tree.see(str(self.index))
            self.loading = False

    def load_frame(self, target):
        try:
            polygons = self.project.load(target)
            self.editor.load(self.project.image_path(target), polygons, self.project.frames[target]['bounds'])
        except Exception as exc:
            self.restore_selection()
            messagebox.showerror('Не удалось открыть кадр', str(exc), parent=self.root)
            return False
        self.index, self.dirty = target, False
        self.restore_selection()
        self.update_caption()
        self.status(f'{frame_context(self.project.frames[target])} · {STATUSES[self.project.frames[target]["status"]]}')
        self.remember_session()
        return True

    def navigate(self, step):
        if self._importing:
            return 'break'
        if self.project is None or self.index is None:
            return 'break'
        target = self.index + step
        if 0 <= target < len(self.project.frames) and self.confirm_leave():
            self.load_frame(target)
        return 'break'

    def save(self, status):
        if self._importing:
            return False
        if self.project is None or self.index is None:
            self.status('Сначала создайте или откройте проект.')
            return False
        if self.editor.pending:
            messagebox.showinfo('Контур не завершён', 'Замкните текущий контур клавишей Enter или отмените его клавишей Esc. Затем сохраните кадр.', parent=self.root)
            return False
        try:
            self.project.save(self.index, self.editor.polygons, status)
        except Exception as exc:
            messagebox.showerror('Не удалось сохранить кадр', str(exc), parent=self.root)
            return False
        self.dirty = False
        frame = self.project.frames[self.index]
        self.tree.item(str(self.index), values=(frame_label(frame, self.index), STATUSES[frame['status']]))
        self.update_caption()
        self.update_progress()
        self.status(f'Сохранено: {frame_context(frame)} · {STATUSES[frame["status"]]}')
        return True

    def negative(self):
        if self._importing:
            return
        if self.project is None:
            return
        if self.editor.polygons or self.editor.pending:
            if not messagebox.askyesno('Подтвердите отсутствие овец', 'Все маски и незавершённый контур будут удалены. На кадре точно нет овец?', parent=self.root):
                return
        polygons, pending, selected = self.editor.polygons, self.editor.pending, self.editor.selected
        self.editor.polygons, self.editor.pending, self.editor.selected = [], [], None
        if not self.save('negative'):
            self.editor.polygons, self.editor.pending, self.editor.selected = polygons, pending, selected
        else:
            self.editor.hidden.clear()
        self.sync_objects()
        self.editor.redraw()

    def update_progress(self):
        completed = sum(frame['status'] in ('accepted', 'negative') for frame in self.project.frames)
        self.progress.configure(maximum=len(self.project.frames), value=completed)
        self.progress_label.configure(text=f'Готово: {completed} / {len(self.project.frames)} кадров')

    def open_gallery(self):
        if self._importing:
            return
        if self.project is None:
            self.status('Сначала создайте или откройте проект.')
            return
        if not self.confirm_leave():
            return
        try:
            # The gallery is a saved snapshot, never an in-progress contour.
            snapshot = Project.open(self.project.root)
            self.gallery = AnnotationGallery(self.root, snapshot, self.edit_gallery_frame, initial_index=self.index)
        except Exception as exc:
            messagebox.showerror('Не удалось открыть просмотр разметки', str(exc), parent=self.root)

    def edit_gallery_frame(self, index):
        # Changes were confirmed before opening the modal gallery.
        if self.load_frame(index):
            self.set_mode('select')
            self.editor.canvas.focus_set()
            return True
        return False

    def export(self, format_name=None):
        if self._importing:
            return
        if self.project is None:
            self.status('Сначала создайте или откройте проект.')
            return
        if self.dirty:
            messagebox.showinfo('Сначала сохраните кадр', 'Сохраните изменения или завершите текущую разметку перед экспортом.', parent=self.root)
            return
        name = format_name or self.export_format.get()
        exporters = {'COCO': export_coco, 'YOLO Segmentation': export_yolo, 'PNG с разметкой': export_visualizations}
        try:
            path, frames, masks = exporters[name](self.project)
        except Exception as exc:
            messagebox.showerror(f'Не удалось экспортировать {name}', str(exc), parent=self.root)
            return
        if name == 'YOLO Segmentation':
            note = 'train и val совпадают для проверки формата. Для оценки качества нужна отдельная выборка.'
        elif name == 'PNG с разметкой':
            note = 'Включены принятые кадры и сохранённые черновики с масками.'
        else:
            note = 'Черновики и новые кадры не включены.'
        messagebox.showinfo(f'{name} готов', f'Папка экспорта:\n{path}\n\nКадров: {frames}\nМасок овец: {masks}\n\n{note}', parent=self.root)
        self.status(f'Экспорт {name}: {path} · {frames} кадров, {masks} масок')

    def remember_session(self):
        if self.startup_manager is not None and self.project is not None:
            try:
                self.startup_manager.remember(self.project, self.index)
            except (OSError, ValueError) as exc:
                self.status(f'Не удалось запомнить последний проект: {exc}')

    def open_demo(self):
        if self._importing or not self.confirm_leave():
            return
        if self.startup_manager is None:
            self.status('Демонстрация доступна в автономной сборке с учебными кадрами.')
            return
        try:
            project = self.startup_manager.demo_project()
            self.attach(project)
            self.load_frame(min(19, len(project.frames) - 1))
            self.set_mode('select')
            self.status(f'{frame_label(project.frames[self.index], self.index)} · {frame_context(project.frames[self.index])}')
        except (OSError, ValueError) as exc:
            messagebox.showerror('Не удалось открыть демонстрацию', str(exc), parent=self.root)

    def open_project_folder(self):
        if self.project is None:
            self.status('Сначала откройте проект.')
            return
        if hasattr(os, 'startfile'):
            try:
                os.startfile(str(self.project.root))
            except OSError as exc:
                messagebox.showerror('Не удалось открыть папку', str(exc), parent=self.root)
        else:
            messagebox.showinfo('Папка проекта', str(self.project.root), parent=self.root)

    def show_quickstart(self):
        from startup import bundled_directory
        try:
            text = (bundled_directory() / 'QUICKSTART.txt').read_text(encoding='utf-8-sig')
        except OSError:
            self.show_help()
            return
        window = tk.Toplevel(self.root)
        window.title('Первый запуск')
        window.geometry('760x560')
        box = tk.Text(window, wrap='word', padx=15, pady=15, font=('Segoe UI', 11))
        scrollbar = ttk.Scrollbar(window, command=box.yview)
        scrollbar.pack(side='right', fill='y')
        box.configure(yscrollcommand=scrollbar.set)
        box.pack(fill='both', expand=True)
        box.insert('1.0', text)
        box.configure(state='disabled')

    def close(self):
        if self._importing:
            self._cancel_video_import()
            return
        if self.confirm_leave():
            self.root.destroy()
