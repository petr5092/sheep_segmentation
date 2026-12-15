"""Bounded, paginated preview of saved annotations. No project data is modified."""
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from export import render_frame, visualization_indices


class AnnotationGallery(tk.Toplevel):
    PAGE_SIZE = 5

    def __init__(self, master, project, on_edit, initial_index=None):
        indices = visualization_indices(project)
        super().__init__(master)
        self.withdraw()
        self.project, self.on_edit = project, on_edit
        self.indices = indices
        self.position, self.page = 0, 0
        self.current_image = None
        self.thumbnail_images = []
        self._thumbnail_buttons = {}
        self._rendered_page = None
        self.photo = None
        self.show_masks = tk.BooleanVar(value=True)
        self.title('Просмотр разметки')
        self.geometry(f'{min(1100, max(820, self.winfo_screenwidth() - 100))}x{min(760, max(540, self.winfo_screenheight() - 120))}')
        self.minsize(800, 540)
        self.transient(master)
        self.protocol('WM_DELETE_WINDOW', self.close)
        top = ttk.Frame(self, padding=(12, 8))
        top.pack(fill='x')
        self.caption = ttk.Label(top, text='Сохранённая разметка', font=('Segoe UI', 11, 'bold'), width=1)
        self.caption.pack(side='left', fill='x', expand=True)
        ttk.Checkbutton(top, text='Показать маски', variable=self.show_masks, command=self.toggle_masks).pack(side='right')
        bottom = ttk.Frame(self, padding=(12, 8))
        bottom.pack(side='bottom', fill='x')
        self.previous_button = ttk.Button(bottom, text='← Назад', command=lambda: self.navigate(-1))
        self.previous_button.pack(side='left')
        self.next_button = ttk.Button(bottom, text='Вперёд →', command=lambda: self.navigate(1))
        self.next_button.pack(side='left', padx=5)
        self.counter = ttk.Label(bottom, text='')
        self.counter.pack(side='left', padx=8)
        self.edit_button = ttk.Button(bottom, text='Редактировать', style='Accent.TButton', command=self.edit, state='disabled')
        self.edit_button.pack(side='right')
        pages = ttk.Frame(self, padding=(12, 0))
        pages.pack(side='bottom', fill='x')
        self.page_previous = ttk.Button(pages, text='← Миниатюры', command=lambda: self.change_page(-1))
        self.page_previous.pack(side='left')
        self.page_next = ttk.Button(pages, text='Миниатюры →', command=lambda: self.change_page(1))
        self.page_next.pack(side='right')
        self.page_label = ttk.Label(pages, anchor='center')
        self.page_label.pack(fill='x')
        self.thumbnails = ttk.Frame(self, padding=(10, 4))
        self.thumbnails.pack(side='bottom', fill='x')
        self.canvas = tk.Canvas(self, background='#e1e7e3', highlightthickness=0, width=500, height=240)
        self.canvas.pack(fill='both', expand=True, padx=10, pady=(0, 5))
        self.canvas.bind('<Configure>', lambda e: self.draw_image())
        self.bind('<Left>', lambda e: self.navigate(-1))
        self.bind('<Right>', lambda e: self.navigate(1))
        self.bind('<Escape>', lambda e: self.close())
        if self.indices:
            self.position = self.indices.index(initial_index) if initial_index in self.indices else 0
            self.page = self.position // self.PAGE_SIZE
            if not self.show_position(self.position):
                self.previous_button.configure(state='normal' if self.position else 'disabled')
                self.next_button.configure(state='normal' if self.position + 1 < len(self.indices) else 'disabled')
                self.refresh_thumbnails()
        else:
            self.caption.configure(text='Нет сохранённых масок для просмотра')
            self.canvas.create_text(400, 140, text='Примите кадр или сохраните черновик с масками.', fill='#4b6455')
            for button in (self.edit_button, self.next_button, self.previous_button, self.page_next, self.page_previous):
                button.configure(state='disabled')
        self.deiconify()
        self.grab_set()
        self.focus_set()

    @staticmethod
    def frame_name(frame):
        video = frame.get('video')
        if not isinstance(video, dict):
            return frame['name']
        seconds, ms = divmod(int(video['timestamp_ms']), 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f'{video["name"]} · {hours:02}:{minutes:02}:{seconds:02}.{ms:03}'

    def show_position(self, position):
        if not 0 <= position < len(self.indices):
            return False
        index = self.indices[position]
        try:
            masks = len(self.project.load(index))
            image = render_frame(self.project, index, self.show_masks.get())
        except Exception as exc:
            messagebox.showerror('Не удалось прочитать разметку', str(exc), parent=self)
            return False
        if self.current_image is not None:
            self.current_image.close()
        self.current_image, self.position = image, position
        frame = self.project.frames[index]
        self.caption.configure(text=f'{self.frame_name(frame)} · овец: {masks}')
        self.counter.configure(text=f'{position + 1} / {len(self.indices)}')
        self.previous_button.configure(state='normal' if position else 'disabled')
        self.next_button.configure(state='normal' if position + 1 < len(self.indices) else 'disabled')
        self.edit_button.configure(state='normal')
        self.draw_image()
        self.page = position // self.PAGE_SIZE
        self.refresh_thumbnails()
        return True

    def draw_image(self):
        if self.current_image is None:
            return
        self.canvas.delete('all')
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        image = self.current_image.copy()
        image.thumbnail((width, height), Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(image, master=self)
        image.close()
        self.canvas.create_image(width / 2, height / 2, image=self.photo)

    def refresh_thumbnails(self):
        if self._rendered_page == self.page:
            for position, button in self._thumbnail_buttons.items():
                button.configure(style='Accent.TButton' if position == self.position else 'TButton')
            return
        self._rendered_page = self.page
        self._thumbnail_buttons.clear()
        for child in self.thumbnails.winfo_children():
            child.destroy()
        self.thumbnail_images.clear()
        start = self.page * self.PAGE_SIZE
        for column, position in enumerate(range(start, min(start + self.PAGE_SIZE, len(self.indices)))):
            index = self.indices[position]
            frame = self.project.frames[index]
            try:
                count = len(self.project.load(index))
                with render_frame(self.project, index, True) as image:
                    image.thumbnail((112, 64), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(image, master=self)
                self.thumbnail_images.append(photo)
                status = 'Принят' if frame['status'] == 'accepted' else 'Черновик'
                text = f'{position + 1}. {status} · {count}'
            except Exception:
                photo, text = '', f'{position + 1}. Ошибка чтения'
            button = ttk.Button(self.thumbnails, text=text, image=photo, compound='top',
                                style='Accent.TButton' if position == self.position else 'TButton',
                                command=lambda p=position: self.show_position(p))
            self._thumbnail_buttons[position] = button
            button.grid(row=0, column=column, sticky='nsew', padx=3)
            self.thumbnails.columnconfigure(column, weight=1, uniform='thumbnail')
        pages = max(1, (len(self.indices) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self.page_label.configure(text=f'Страница {self.page + 1} / {pages}')
        self.page_previous.configure(state='normal' if self.page else 'disabled')
        self.page_next.configure(state='normal' if self.page + 1 < pages else 'disabled')

    def change_page(self, step):
        page = self.page + step
        if 0 <= page * self.PAGE_SIZE < len(self.indices):
            self.page = page
            self.refresh_thumbnails()

    def navigate(self, step):
        self.show_position(self.position + step)
        return 'break'

    def toggle_masks(self):
        if self.indices and not self.show_position(self.position):
            self.show_masks.set(not self.show_masks.get())

    def edit(self):
        if self.indices and self.on_edit(self.indices[self.position]):
            self.close()

    def close(self):
        if self.current_image is not None:
            self.current_image.close()
            self.current_image = None
        self.grab_release()
        self.destroy()
