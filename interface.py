"""Local desktop interface for Sheep Segmentation."""
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from editor import PolygonEditor
from project import Project
from export import export_coco
from video_import import import_video

STATUSES = {'new': 'Новый', 'draft': 'Черновик', 'accepted': 'Принят', 'negative': 'Нет овец'}


def frame_label(frame):
    """Use a compact source-video timecode while retaining original photo names."""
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
        self.root = root
        self.project = None
        self.index = None
        self.dirty = False
        self.loading = False
        self._importing = False
        root.title('Sheep Segmentation · Разметка овец')
        width = min(1280, max(960, root.winfo_screenwidth() - 70))
        height = min(820, max(620, root.winfo_screenheight() - 100))
        root.geometry(f'{width}x{height}')
        root.minsize(960, 620)
        root.configure(background='#f5f8f6')
        root.protocol('WM_DELETE_WINDOW', self.close)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', font=('Segoe UI', 10), background='#f5f8f6', foreground='#203b2c')
        style.configure('TButton', padding=(12, 8), background='#e7eee9', borderwidth=0)
        style.map('TButton', background=[('active', '#d2e7d9')])
        style.configure('Accent.TButton', background='#15803d', foreground='white')
        style.map('Accent.TButton', background=[('active', '#166534')], foreground=[('active', 'white')])
        style.configure('Title.TLabel', font=('Segoe UI', 19, 'bold'))
        style.configure('Treeview', background='white', fieldbackground='white', rowheight=31, borderwidth=0)
        style.configure('Treeview.Heading', font=('Segoe UI', 10, 'bold'), padding=7)
        style.map('Treeview', background=[('selected', '#d7efdf')], foreground=[('selected', '#14532d')])
        style.configure('Horizontal.TProgressbar', background='#16a34a', troughcolor='#e1e9e4', borderwidth=0)
        header = ttk.Frame(root, padding=(18, 10))
        header.pack(fill='x')
        ttk.Label(header, text='Sheep Segmentation', style='Title.TLabel').pack(side='left')
        ttk.Button(header, text='Открыть видео', command=self.open_video).pack(side='right', padx=(8, 0))
        ttk.Button(header, text='Открыть проект', command=self.open_project).pack(side='right', padx=(8, 0))
        ttk.Button(header, text='Создать проект', command=self.create_project, style='Accent.TButton').pack(side='right')
        self.project_label = ttk.Label(root, text='Локальная разметка · одна овца — одна маска', padding=(18, 0, 18, 8))
        self.project_label.pack(fill='x')
        body = ttk.Panedwindow(root, orient='horizontal')
        sidebar = ttk.Frame(body, padding=(0, 0, 12, 0))
        body.add(sidebar, weight=0)
        ttk.Label(sidebar, text='КАДРЫ', font=('Segoe UI', 10, 'bold')).pack(anchor='w', pady=(0, 9))
        files = ttk.Frame(sidebar)
        self.tree = ttk.Treeview(files, columns=('name', 'status'), show='headings', selectmode='browse', height=6)
        self.tree.heading('name', text='Файл')
        self.tree.heading('status', text='Статус')
        self.tree.column('name', width=165, minwidth=80)
        self.tree.column('status', width=94, minwidth=70, stretch=False)
        scroll = ttk.Scrollbar(files, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.tree.bind('<<TreeviewSelect>>', self.select_frame)
        self.progress_label = ttk.Label(sidebar, text='Нет проекта')
        self.progress_label.pack(anchor='w', pady=(8, 4))
        self.progress = ttk.Progressbar(sidebar)
        self.progress.pack(fill='x')
        ttk.Button(sidebar, text='Экспорт COCO…', command=self.export).pack(fill='x', pady=(8, 0))
        files.pack(fill='both', expand=True)
        center = ttk.Frame(body)
        body.add(center, weight=1)
        toolbar = ttk.Frame(center)
        toolbar.pack(fill='x', pady=(0, 5))
        modes = ttk.Frame(toolbar)
        modes.pack(fill='x', pady=(0, 4))
        tools = ttk.Frame(toolbar)
        tools.pack(fill='x')
        self.mode = tk.StringVar(value='draw')
        ttk.Radiobutton(modes, text='Рисовать', variable=self.mode, value='draw', command=self.change_mode).pack(side='left', padx=(0, 10))
        ttk.Radiobutton(modes, text='Выбрать / вершины', variable=self.mode, value='select', command=self.change_mode).pack(side='left')
        ttk.Button(tools, text='Удалить маску', command=lambda: self.editor.delete_selected()).pack(side='left')
        ttk.Button(tools, text='Сброс вида', command=lambda: self.editor.reset_view()).pack(side='left', padx=6)
        self.undo_button = ttk.Button(tools, text='↶ Точка', command=lambda: self.editor.undo_point())
        self.undo_button.pack(side='left', padx=8)
        self.editor = PolygonEditor(center, self.changed, self.status)
        self.editor.canvas.configure(width=320, height=180)
        ttk.Label(center, text='Точки → Enter / первая точка: замкнуть · Backspace: отменить точку · Esc: отменить контур\nКолесо: масштаб · правая / средняя кнопка: перемещение · выбор маски → перетаскивание вершин', wraplength=540, padding=(0, 5)).pack(fill='x')
        self.editor.pack(fill='both', expand=True)
        actions = ttk.Frame(root, padding=(18, 7))
        actions.pack(side='bottom', fill='x')
        navigation = ttk.Frame(actions)
        navigation.pack(fill='x', pady=(0, 5))
        saving = ttk.Frame(actions)
        saving.pack(fill='x')
        ttk.Button(navigation, text='← Назад', command=lambda: self.navigate(-1)).pack(side='left')
        ttk.Button(navigation, text='Вперёд →', command=lambda: self.navigate(1)).pack(side='left', padx=6)
        self.frame_label = ttk.Label(navigation, text='')
        self.frame_label.pack(side='left', padx=10)
        ttk.Button(saving, text='Принять кадр', style='Accent.TButton', command=lambda: self.save('accepted')).pack(side='right')
        ttk.Button(saving, text='Нет овец', command=self.negative).pack(side='right', padx=6)
        ttk.Button(saving, text='Сохранить черновик', command=lambda: self.save('draft')).pack(side='right')
        self.message = tk.StringVar(value='Создайте проект из папки JPEG/PNG или откройте существующий.')
        ttk.Label(root, textvariable=self.message, padding=(18, 5), relief='flat', wraplength=880).pack(side='bottom', fill='x')
        # Pack flexible content last so fixed actions always receive their space.
        body.pack(fill='both', expand=True, padx=18)
        root.bind('<Control-s>', lambda e: self.save('draft'))
        root.bind('<Control-Return>', lambda e: self.save('accepted'))
        root.bind('<Alt-Left>', lambda e: self.navigate(-1))
        root.bind('<Alt-Right>', lambda e: self.navigate(1))

    def status(self, text):
        self.message.set(text)

    def changed(self):
        self.dirty = True
        self.update_caption()
        self.status('Есть несохранённые изменения. Ctrl+S — сохранить черновик.')

    def update_caption(self):
        if self.project is not None and self.index is not None:
            name = self.project.frames[self.index]['name']
            self.frame_label.configure(text=f'{self.index + 1} / {len(self.project.frames)} · {len(self.editor.polygons)} масок' + (' *' if self.dirty else ''))
            self.root.title(f'{"* " if self.dirty else ""}{name} · Sheep Segmentation')

    def change_mode(self):
        self.editor.set_mode(self.mode.get())
        self.undo_button.configure(state='normal' if self.mode.get() == 'draw' else 'disabled')
        self.status('Выберите маску и перетащите её вершину.' if self.mode.get() == 'select' else 'Обведите одну овцу точками. Enter замыкает контур.')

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
                self.tree.insert('', 'end', iid=str(i), values=(frame_label(frame), STATUSES.get(frame['status'], frame['status'])))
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
            return
        self.index, self.dirty = target, False
        self.restore_selection()
        self.update_caption()
        self.status(f'{frame_context(self.project.frames[target])} · {STATUSES[self.project.frames[target]["status"]]}')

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
        self.tree.item(str(self.index), values=(frame_label(frame), STATUSES[frame['status']]))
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
        self.editor.redraw()

    def update_progress(self):
        completed = sum(frame['status'] in ('accepted', 'negative') for frame in self.project.frames)
        self.progress.configure(maximum=len(self.project.frames), value=completed)
        self.progress_label.configure(text=f'Готово: {completed} / {len(self.project.frames)} кадров')

    def export(self):
        if self._importing:
            return
        if self.project is None:
            self.status('Сначала создайте или откройте проект.')
            return
        if self.dirty:
            messagebox.showinfo('Сначала сохраните кадр', 'Сохраните изменения или завершите текущую разметку перед экспортом. В экспорт попадут только принятые кадры и кадры «Нет овец».', parent=self.root)
            return
        try:
            path, frames, masks = export_coco(self.project)
        except Exception as exc:
            messagebox.showerror('Не удалось экспортировать COCO', str(exc), parent=self.root)
            return
        messagebox.showinfo('COCO готов', f'Папка экспорта:\n{path}\n\nКадров: {frames}\nМасок овец: {masks}\n\nЧерновики и новые кадры не включены.', parent=self.root)
        self.status(f'Экспорт COCO: {path} · {frames} кадров, {masks} масок')

    def close(self):
        if self._importing:
            self._cancel_video_import()
            return
        if self.confirm_leave():
            self.root.destroy()
