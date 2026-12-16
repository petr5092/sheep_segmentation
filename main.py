"""Launch the local Sheep Segmentation desktop application."""
import tkinter as tk
from tkinter import messagebox

from interface import Application


def main():
    root = tk.Tk()
    app = Application(root)
    def start():
        try:
            from startup import configure
            configure(app)
        except Exception as exc:
            messagebox.showerror('Не удалось открыть стартовый проект',
                                 f'{exc}\n\nОткройте проект через меню «Файл». Ваши сохранённые данные остаются в папке проекта.', parent=root)
    root.after(100, start)
    root.mainloop()


if __name__ == '__main__':
    main()
