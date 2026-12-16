"""Persistent local first-run demo and last-project selection for the bundled app."""
from pathlib import Path
import json
import os
import shutil
import sys
import tempfile

from PIL import Image

from project import Project, atomic_json


def bundled_directory():
    # In distlib the modules live inside SheepSegmentation.exe, next to demo/.
    return Path(__file__).resolve().parent.parent if '.exe' in str(Path(__file__).parent).lower() else Path(__file__).resolve().parent


def local_project_path(value):
    if not isinstance(value, str) or not value or value.startswith(('\\\\', '//')):
        raise ValueError('Автоматическое открытие сетевого пути не поддерживается.')
    if os.name == 'nt' and (not Path(value).is_absolute() or value.startswith('\\')):
        raise ValueError('Для восстановления нужен локальный абсолютный путь.')
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('Ожидался абсолютный путь проекта.')
    return path


class Startup:
    def __init__(self, base, demo):
        self.base, self.demo = Path(base), Path(demo)
        self.state_path = self.base / 'session.json'
        self.state = {}
        try:
            record = json.loads(self.state_path.read_text(encoding='utf-8'))
            if isinstance(record, dict):
                self.state = record
        except (OSError, ValueError):
            pass
        self.notice = None

    def demo_project(self):
        target = self.base / 'Projects' / 'Demo'
        if target.is_symlink():
            raise ValueError('Папка демонстрации не должна быть символической ссылкой.')
        if target.exists():
            return Project.open(target)
        Project.open(self.demo)
        if any(path.is_symlink() for path in self.demo.rglob('*')):
            raise ValueError('В демонстрации обнаружена символическая ссылка.')
        target.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix='.demo-', dir=target.parent))
        try:
            shutil.copytree(self.demo, stage, dirs_exist_ok=True)
            Project.open(stage)
            if target.exists() or target.is_symlink():
                raise ValueError('Демонстрация уже создана. Откройте её повторно.')
            os.rename(stage, target)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
        return Project.open(target)

    def choose(self):
        value = self.state.get('project')
        if value:
            try:
                project = Project.open(local_project_path(value))
                index = self.state.get('frame', 0)
                if type(index) is not int or not 0 <= index < len(project.frames):
                    index = 0
                # Check both images the UI needs before committing to this choice.
                for frame in {0, index}:
                    with Image.open(project.image_path(frame)) as image:
                        image.load()
                return project, index
            except (OSError, ValueError):
                self.notice = 'Последний проект недоступен. Открыта ваша сохранённая демонстрация.'
        project = self.demo_project()
        return project, min(19, len(project.frames) - 1)

    def remember(self, project, index):
        self.state['project'] = str(project.root)
        self.state['frame'] = index
        self.flush()

    def flush(self):
        self.base.mkdir(parents=True, exist_ok=True)
        atomic_json(self.state_path, self.state)


def configure(app, base=None, demo=None):
    directory = bundled_directory()
    demo = Path(demo) if demo is not None else directory / 'demo'
    # Source and legacy portable builds keep their ordinary empty start screen.
    if not (demo / 'project.json').is_file():
        return None
    if base is None:
        folder = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else None
        if not folder:
            return None
        base = Path(folder) / 'SheepSegmentation'
    manager = Startup(base, demo)
    app.startup_manager = manager
    project, index = manager.choose()
    app.attach(project)
    if index:
        app.load_frame(index)
    app.set_mode('select')
    from interface import frame_context, frame_label
    frame = project.frames[index]
    app.status(f'{frame_label(frame, index)} · {frame_context(frame)}')
    # Let Tk finish sizing and paint the loaded photograph before the intro opens.
    if app.root is not None:
        app.root.update_idletasks()
    if manager.notice:
        from tkinter import messagebox
        messagebox.showinfo('Открыта демонстрация', manager.notice, parent=app.root)
    if not manager.state.get('introduced'):
        from tkinter import messagebox
        messagebox.showinfo('Добро пожаловать',
            'Перед вами готовая разметка овец.\n\n'
            'Нажмите «Просмотр разметки», чтобы листать фотографии и включать маски.\n'
            'Для правки выберите овцу справа и перетащите зелёную точку.\n'
            'Ctrl+S сохранит черновик, Ctrl+Enter примет кадр.\n\n'
            'В меню «Файл» можно открыть видео, вернуться к демонстрации или найти папку проекта.\n'
            'Подробная инструкция находится в меню «Помощь».', parent=app.root)
        manager.state['introduced'] = True
        manager.flush()
    return manager
