"""Local-only video import. Full-resolution PNGs are extracted once into private staging."""
from __future__ import annotations

from fractions import Fraction
import math
from pathlib import Path
import struct

from images import SIZES
from project import Project, check_cancelled, ensure_space

FORMATS = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".avi": "avi",
           ".mkv": "matroska", ".webm": "matroska"}


def _deny_external(url, flags, options):
    raise ValueError("Внешние ссылки внутри видео запрещены.")


class _Timeline:
    """Use exact PTS fractions; missing PTS advance from the last time by the stream rate."""
    def __init__(self, rate):
        self.step = Fraction(1, 1) / Fraction(rate) if rate and rate > 0 else None
        self.origin = None
        self.previous = Fraction(0)

    def time(self, frame, index):
        raw = (Fraction(frame.pts) * Fraction(frame.time_base)
               if frame.pts is not None and frame.time_base is not None else None)
        if index == 0:
            self.origin = raw
            return Fraction(0), "pts" if raw is not None else "rate"
        if raw is not None:
            if self.origin is None:
                if self.step is None:
                    raise ValueError("В видео отсутствуют начальные метки времени и частота кадров.")
                self.origin = raw - index * self.step
            seconds = raw - self.origin
            kind = "pts"
        else:
            if self.step is None:
                raise ValueError("В видео отсутствуют метки времени и пригодная частота кадров.")
            seconds, kind = self.previous + self.step, "rate"
        self.previous = max(self.previous, seconds)
        return seconds, kind


def _rotation(frame, stream) -> float:
    """FFmpeg display-matrix rotation is counterclockwise, like Pillow.rotate."""
    for side in getattr(frame, "side_data", ()):
        if getattr(getattr(side, "type", None), "name", "") == "DISPLAYMATRIX":
            data = bytes(side)
            if len(data) >= 36:
                matrix = struct.unpack("=9i", data[:36])
                if matrix[0] * matrix[4] - matrix[1] * matrix[3] < 0:
                    raise ValueError("Зеркальная матрица ориентации видео пока не поддерживается.")
                return -math.degrees(math.atan2(matrix[1], matrix[0]))
    rotation = getattr(frame, "rotation", None)
    if rotation is not None and rotation != 0:
        return float(rotation)
    # Legacy rotate tags use clockwise degrees.
    try:
        return -float(stream.metadata.get("rotate", 0))
    except (ValueError, TypeError) as exc:
        raise ValueError("Не удалось прочитать ориентацию видео.") from exc


def _extract(av, source, folder, size, interval, progress, cancelled):
    records = []
    # The primary input is our existing file object, never an FFmpeg URL. The forced
    # demuxer excludes playlists; io_open denies secondary local and remote inputs.
    with source.open("rb") as handle:
        with av.open(handle, mode="r", format=FORMATS[source.suffix.lower()],
                     options={"protocol_whitelist": "pipe", "enable_drefs": "0",
                              "use_absolute_path": "0"}, io_open=_deny_external) as container:
            if not container.streams.video:
                raise ValueError("В файле нет видеодорожки.")
            stream = container.streams.video[0]
            rate = stream.average_rate or stream.guessed_rate
            timeline = _Timeline(rate)
            tick = 0
            last_selected = None
            for index, frame in enumerate(container.decode(stream)):
                check_cancelled(cancelled)
                seconds, timing = timeline.time(frame, index)
                # Target times remain k * interval, regardless of preceding overshoot.
                if last_selected is not None and (seconds <= last_selected or seconds < tick * interval):
                    continue
                rotation = _rotation(frame, stream)
                if not math.isfinite(rotation):
                    raise ValueError("Некорректная ориентация видео.")
                rotation %= 360
                # Conservative uncompressed PNG estimate plus all pending fixed frames.
                ensure_space(folder, frame.width * frame.height * 8
                             + (len(records) + 1) * size * size * 4)
                image = frame.to_image()
                if rotation:
                    rotated = image.rotate(rotation, expand=True)
                    image.close()
                    image = rotated
                timestamp_ms = round(seconds * 1000)
                stem = f"{timestamp_ms:012d}ms_f{index:09d}"
                path = folder / f"{stem}.png"
                try:
                    image.save(path, format="PNG")
                finally:
                    image.close()
                records.append({"path": path, "stem": stem,
                                "name": f"{source.stem}_{stem}.png",
                                "video": {"name": source.name, "timestamp_ms": timestamp_ms,
                                          "frame_index": index, "timestamp_source": timing,
                                          "rotation_degrees": rotation}})
                last_selected = seconds
                tick = seconds // interval + 1
                check_cancelled(cancelled)
                if progress:
                    progress(len(records), float(seconds))
    if not records:
        raise ValueError("Видеодорожка не содержит декодируемых кадров.")
    return records


def import_video(source: Path, root: Path, size: int, interval: float = 1.0,
                 progress=None, cancelled=None) -> Project:
    """Import the first video track; progress(count, seconds) reports extracted frames.

    Cancellation is checked per decoded frame and per prepared image. During the
    preparation pass progress keeps the final extraction count/time (never resets).
    """
    for path in (source, root):
        text = str(path)
        drive_path = len(text) > 1 and text[1] == ":" and text[0].isascii() and text[0].isalpha()
        if text.startswith(("\\\\", "//")) or "://" in text or (":" in text and not drive_path):
            raise ValueError("Выберите локальный путь: URL и сетевые UNC-пути не поддерживаются.")
    source, root = Path(source).resolve(), Path(root).resolve()
    if source.suffix.lower() not in FORMATS or not source.is_file():
        raise ValueError("Выберите локальный файл MP4, MOV, M4V, AVI, MKV или WebM.")
    if type(size) is not int or size not in SIZES:
        raise ValueError("Размер кадра должен быть 512, 640 или 1024.")
    if (isinstance(interval, bool) or not isinstance(interval, (int, float))
            or not math.isfinite(interval) or not 0.1 <= interval <= 3600):
        raise ValueError("Интервал должен быть числом от 0,1 до 3600 секунд.")
    check_cancelled(cancelled)
    try:
        import av
    except ImportError as exc:
        raise ValueError("Для импорта видео установите зависимость av (PyAV).") from exc
    final_progress = [0, 0.0]

    def notify(count, seconds):
        final_progress[:] = [count, seconds]
        if progress:
            progress(count, seconds)

    def records(folder):
        return _extract(av, source, folder, size, Fraction(str(interval)), notify, cancelled)

    def preparing(count, seconds):
        if progress:
            progress(*final_progress)

    try:
        return Project._create_records(root, size, records, cancelled=cancelled, progress=preparing)
    except InterruptedError:
        raise
    except (av.error.FFmpegError, OSError) as exc:
        raise ValueError(f"Не удалось импортировать видео «{source.name}»: {exc}") from exc
