"""Image preparation; originals are copied without recompression."""
from pathlib import Path
import shutil

from PIL import Image, ImageOps


SIZES = (512, 640, 1024)


def prepare_image(source: Path, original: Path, fixed: Path, size: int) -> dict:
    """Apply EXIF orientation, fit into a square and record the actual transform."""
    if size not in SIZES:
        raise ValueError("Размер кадра должен быть 512, 640 или 1024.")
    # Video extraction writes directly into our private images_original staging directory.
    if source.resolve() != original.resolve():
        shutil.copyfile(source, original)
    try:
        with Image.open(original) as raw:
            if raw.format not in ("JPEG", "PNG"):
                raise ValueError("Поддерживаются только JPEG и PNG.")
            oriented = ImageOps.exif_transpose(raw)
            width, height = oriented.size
            ratio = min(size / width, size / height)
            target = (max(1, round(width * ratio)), max(1, round(height * ratio)))
            # Composite transparent images onto the same background as the padding.
            rgba = oriented.convert("RGBA")
            rgb = Image.new("RGB", rgba.size, "white")
            rgb.paste(rgba, mask=rgba.getchannel("A"))
            resized = rgb.resize(target, Image.Resampling.LANCZOS)
            left, top = (size - target[0]) // 2, (size - target[1]) // 2
            canvas = Image.new("RGB", (size, size), "white")
            canvas.paste(resized, (left, top))
            canvas.save(fixed, format="PNG")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(f"Не удалось подготовить изображение «{source.name}»: {exc}") from exc
    return {
        "source_size": [width, height],
        "resized_size": list(target),
        "scale": [target[0] / width, target[1] / height],
        "offset": [left, top],
        "bounds": [left, top, left + target[0] - 1, top + target[1] - 1],
    }
