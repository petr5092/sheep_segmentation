"""COCO instance export in prepared-image coordinates (one polygon per sheep)."""
from datetime import datetime, timezone
from pathlib import Path
import os
import shutil
import tempfile
from uuid import uuid4

from PIL import Image

from project import Project, atomic_json, polygon_area, read_json, safe_path


def _verify_png(path: Path, size: int) -> None:
    try:
        with Image.open(path) as image:
            if image.format != "PNG" or image.size != (size, size):
                raise ValueError("Формат или размер изображения не совпадает с проектом.")
            image.verify()
        # verify checks structure; load also requires successful pixel decoding.
        with Image.open(path) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f"Не удалось проверить экспортируемый кадр {path.name}: {exc}") from exc


def export_coco(project: Project) -> tuple[Path, int, int]:
    # Reopen the disk snapshot so an externally modified status cannot bypass validation.
    project = Project.open(project.root)
    selected = [(index, frame) for index, frame in enumerate(project.frames)
                if frame["status"] in {"accepted", "negative"}]
    if not selected:
        raise ValueError("Нет принятых кадров или кадров без овец для экспорта.")
    exports = safe_path(project.root, "exports")
    exports.mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".export-", dir=exports))
    created = datetime.now(timezone.utc)
    destination = exports / f"coco_{created:%Y%m%d_%H%M%S}_{uuid4().hex}"
    try:
        (stage / "images").mkdir()
        images, annotations, provenance = [], [], []
        for image_id, (index, frame) in enumerate(selected, start=1):
            filename = f"{image_id:06d}.png"
            copied = stage / "images" / filename
            shutil.copyfile(project.image_path(index), copied)
            _verify_png(copied, project.size)
            images.append({"id": image_id, "file_name": f"images/{filename}",
                           "width": project.size, "height": project.size})
            polygons = project.load(index)
            for polygon in polygons:
                xs, ys = zip(*polygon)
                annotations.append({
                    "id": len(annotations) + 1, "image_id": image_id, "category_id": 1,
                    "segmentation": [[coordinate for point in polygon for coordinate in point]],
                    "bbox": [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)],
                    "area": polygon_area(polygon), "iscrowd": 0,
                })
            provenance.append({"image_id": image_id, "source_name": frame["name"],
                               "status": frame["status"], "mask_count": len(polygons),
                               "bounds": frame["bounds"], "source_size": frame.get("source_size"),
                               "scale": frame.get("scale"), "offset": frame.get("offset")})
            if "video" in frame:
                provenance[-1]["video"] = frame["video"]
        coco = {
            "info": {"description": "Sheep Segmentation", "version": "1.0",
                     "date_created": created.isoformat()},
            "images": images, "annotations": annotations,
            "categories": [{"id": 1, "name": "sheep", "supercategory": "animal"}],
        }
        report = {
            "created_utc": created.isoformat(), "image_size": project.size,
            "image_count": len(images), "mask_count": len(annotations),
            "accepted_count": sum(frame["status"] == "accepted" for _, frame in selected),
            "negative_count": sum(frame["status"] == "negative" for _, frame in selected),
            "excluded_count": len(project.frames) - len(selected),
            "coordinate_system": "Prepared square images; continuous polygon area; inclusive vertex bounds.",
            "frames": provenance,
        }
        for name, document in (("annotations.json", coco), ("report.json", report)):
            atomic_json(stage / name, document)
            if read_json(stage / name) != document:
                raise ValueError(f"Проверка записанного файла {name} не пройдена.")
        os.rename(stage, destination)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return destination, len(images), len(annotations)
