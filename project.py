"""Local project storage. Per-frame annotation files own their status atomically."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import tempfile

from images import SIZES, prepare_image

STATUSES = {"new", "draft", "accepted", "negative"}
EPSILON = 1e-9


def atomic_json(path: Path, data: object) -> None:
    """Replace one JSON file atomically, retaining its previous value on failure."""
    descriptor, temporary = tempfile.mkstemp(prefix=".save-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path: Path) -> object:
    try:
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError) as exc:
        raise ValueError(f"Не удалось прочитать {path.name}: {exc}") from exc


def safe_path(root: Path, relative: object) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise ValueError("Некорректный относительный путь в проекте.")
    path = Path(relative)
    if path.is_absolute() or ":" in relative or ".." in path.parts:
        raise ValueError("Путь в проекте выходит за пределы папки.")
    candidate = root.resolve() / path
    result = candidate.resolve()
    if candidate != result:
        raise ValueError("Символические ссылки в файлах проекта не поддерживаются.")
    if not result.is_relative_to(root.resolve()) or result == root.resolve():
        raise ValueError("Путь в проекте выходит за пределы папки.")
    return result


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def polygon_area(points) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1]
                   for a, b in zip(points, points[1:] + points[:1]))) / 2


def _on_segment(a, b, c):
    return (abs(_cross(a, b, c)) <= EPSILON
            and min(a[0], b[0]) - EPSILON <= c[0] <= max(a[0], b[0]) + EPSILON
            and min(a[1], b[1]) - EPSILON <= c[1] <= max(a[1], b[1]) + EPSILON)


def _intersects(a, b, c, d):
    ab_c, ab_d = _cross(a, b, c), _cross(a, b, d)
    cd_a, cd_b = _cross(c, d, a), _cross(c, d, b)
    return (((ab_c > 0) != (ab_d > 0) and (cd_a > 0) != (cd_b > 0))
            or _on_segment(a, b, c) or _on_segment(a, b, d)
            or _on_segment(c, d, a) or _on_segment(c, d, b))


def validate_polygon(points, bounds) -> None:
    if not isinstance(points, (list, tuple)) or len(points) < 3:
        raise ValueError("Маска должна содержать хотя бы три вершины.")
    left, top, right, bottom = bounds
    normalized = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError("У каждой вершины должны быть две координаты.")
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not math.isfinite(v) for v in point):
            raise ValueError("Координаты вершин должны быть конечными числами.")
        x, y = point
        if not left <= x <= right or not top <= y <= bottom:
            raise ValueError("Вершины маски должны находиться внутри фотографии, вне полей.")
        normalized.append((float(x), float(y)))
    if len(set(normalized)) != len(normalized):
        raise ValueError("Маска содержит повторяющиеся вершины; замыкать её вручную не нужно.")
    count = len(normalized)
    for i in range(count):
        a, b, c = normalized[i - 1], normalized[i], normalized[(i + 1) % count]
        if (abs(_cross(a, b, c)) <= EPSILON
                and (_on_segment(a, b, c) or _on_segment(b, c, a))):
            raise ValueError("Соседние стороны маски накладываются друг на друга.")
        for j in range(i + 1, count):
            if j == i + 1 or (i == 0 and j == count - 1):
                continue
            if _intersects(normalized[i], normalized[(i + 1) % count],
                           normalized[j], normalized[(j + 1) % count]):
                raise ValueError("Маска пересекает или касается сама себя.")
    if polygon_area(normalized) <= EPSILON:
        raise ValueError("Площадь маски должна быть больше нуля.")


def _validated(polygons, status, bounds):
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError("Неизвестный статус кадра.")
    if not isinstance(polygons, (list, tuple)):
        raise ValueError("Маски должны быть списком полигонов.")
    if status == "accepted" and not polygons:
        raise ValueError("Для принятого кадра нужна хотя бы одна маска.")
    if status in {"new", "negative"} and polygons:
        raise ValueError("Новый кадр и кадр без овец не должны содержать маски.")
    result = []
    for points in polygons:
        validate_polygon(points, bounds)
        result.append([(float(x), float(y)) for x, y in points])
    return result


class Project:
    def __init__(self, root: Path, size: int, frames: list[dict]):
        self.root, self.size, self.frames = root.resolve(), size, frames

    @classmethod
    def create(cls, source: Path, root: Path, size: int) -> Project:
        source, root = Path(source).resolve(), Path(root).resolve()
        if type(size) is not int or size not in SIZES:
            raise ValueError("Размер кадра должен быть 512, 640 или 1024.")
        if not source.is_dir():
            raise ValueError("Папка исходных фотографий не найдена.")
        if root == source:
            raise ValueError("Для проекта выберите отдельную папку.")
        if root.exists() and (not root.is_dir() or any(root.iterdir())):
            raise ValueError("Папка проекта должна быть новой или пустой.")
        sources = sorted((p for p in source.iterdir() if p.is_file()
                          and p.suffix.lower() in {".jpg", ".jpeg", ".png"}),
                         key=lambda p: (p.name.casefold(), p.name))
        if not sources:
            raise ValueError("В исходной папке нет фотографий JPEG или PNG.")
        root.mkdir(parents=True, exist_ok=True)
        # Stage all files first; project.json becomes visible only after a complete import.
        stage = Path(tempfile.mkdtemp(prefix=".import-", dir=root))
        try:
            for name in ("images_original", "images_fixed", "annotations", "exports"):
                (stage / name).mkdir()
            frames = []
            for index, src in enumerate(sources):
                stem = f"{index:06d}"
                original = f"images_original/{stem}{src.suffix.lower()}"
                fixed, annotation = f"images_fixed/{stem}.png", f"annotations/{stem}.json"
                metadata = prepare_image(src, stage / original, stage / fixed, size)
                frames.append({"name": src.name, "original": original, "fixed": fixed,
                               "annotation": annotation, **metadata})
                atomic_json(stage / annotation, {"status": "new", "polygons": []})
            atomic_json(stage / "project.json", {"version": 1, "size": size, "frames": frames})
            for name in ("images_original", "images_fixed", "annotations", "exports", "project.json"):
                os.replace(stage / name, root / name)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        return cls.open(root)

    @classmethod
    def open(cls, root: Path) -> Project:
        root = Path(root).resolve()
        data = read_json(safe_path(root, "project.json"))
        if (not isinstance(data, dict) or data.get("version") != 1
                or type(data.get("size")) is not int or data["size"] not in SIZES
                or not isinstance(data.get("frames"), list) or not data["frames"]):
            raise ValueError("Неверный формат или версия проекта.")
        frames, seen = [], set()
        for raw in data["frames"]:
            if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
                raise ValueError("Повреждены сведения о кадре.")
            frame = dict(raw)
            bounds = frame.get("bounds")
            if (not isinstance(bounds, list) or len(bounds) != 4
                    or any(type(v) is not int for v in bounds)
                    or not 0 <= bounds[0] <= bounds[2] < data["size"]
                    or not 0 <= bounds[1] <= bounds[3] < data["size"]):
                raise ValueError("Некорректные границы фотографии.")
            for key, folder in (("original", "images_original"), ("fixed", "images_fixed"),
                                ("annotation", "annotations")):
                path = safe_path(root, frame.get(key))
                if path.parent != (root / folder).resolve() or not path.is_file() or path in seen:
                    raise ValueError("Файлы кадров отсутствуют или пути повторяются.")
                seen.add(path)
            record = read_json(safe_path(root, frame["annotation"]))
            if not isinstance(record, dict):
                raise ValueError("Повреждён файл разметки.")
            _validated(record.get("polygons"), record.get("status"), bounds)
            frame["status"] = record["status"]
            frames.append(frame)
        return cls(root, data["size"], frames)

    def _frame(self, index: int) -> dict:
        if type(index) is not int or not 0 <= index < len(self.frames):
            raise ValueError("Номер кадра вне диапазона проекта.")
        return self.frames[index]

    def image_path(self, index: int) -> Path:
        return safe_path(self.root, self._frame(index)["fixed"])

    def load(self, index: int) -> list[list[tuple[float, float]]]:
        frame = self._frame(index)
        record = read_json(safe_path(self.root, frame["annotation"]))
        if not isinstance(record, dict):
            raise ValueError("Повреждён файл разметки.")
        polygons = _validated(record.get("polygons"), record.get("status"), frame["bounds"])
        frame["status"] = record["status"]
        return polygons

    def save(self, index: int, polygons, status: str) -> None:
        frame = self._frame(index)
        normalized = _validated(polygons, status, frame["bounds"])
        atomic_json(safe_path(self.root, frame["annotation"]),
                    {"status": status, "polygons": normalized})
        frame["status"] = status
