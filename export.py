"""Local COCO/YOLO datasets and cropped, numbered mask visualizations."""
from contextlib import contextmanager
from datetime import datetime, timezone
import math
from pathlib import Path
import os
import shutil
import tempfile
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont

from project import Project, atomic_json, polygon_area, read_json, safe_path

PALETTE = ('#35e06d', '#2fc7ff', '#ffad32', '#ef68e0', '#8e9bff', '#f3e34d', '#ff6868', '#41dfc5')


def _verify_png(path: Path, size) -> None:
    expected = (size, size) if isinstance(size, int) else tuple(size)
    try:
        with Image.open(path) as image:
            if image.format != 'PNG' or image.size != expected:
                raise ValueError('Формат или размер изображения не совпадает с проектом.')
            image.verify()
        with Image.open(path) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f'Не удалось проверить экспортируемый кадр {path.name}: {exc}') from exc


@contextmanager
def _export_folder(project, kind):
    exports = safe_path(project.root, 'exports')
    exports.mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.export-', dir=exports))
    created = datetime.now(timezone.utc)
    destination = exports / f'{kind}_{created:%Y%m%d_%H%M%S}_{uuid4().hex}'
    try:
        yield stage, destination, created
        if destination.exists() or destination.is_symlink():
            raise ValueError('Папка экспорта уже существует; выберите новую выгрузку.')
        os.rename(stage, destination)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def _write_json(path, document):
    atomic_json(path, document)
    if read_json(path) != document:
        raise ValueError(f'Проверка записанного файла {path.name} не пройдена.')


def _training_frames(project):
    selected = [index for index, frame in enumerate(project.frames)
                if frame['status'] in {'accepted', 'negative'}]
    if not selected:
        raise ValueError('Нет принятых кадров или кадров без овец для экспорта.')
    return selected


def _provenance(project, index, image_id, count, filename):
    frame = project.frames[index]
    result = {'image_id': image_id, 'project_index': index, 'file_name': filename,
              'source_name': frame['name'], 'status': frame['status'], 'mask_count': count,
              'bounds': frame['bounds'], 'source_size': frame.get('source_size'),
              'scale': frame.get('scale'), 'offset': frame.get('offset')}
    if 'video' in frame:
        result['video'] = frame['video']
    return result


def _report(project, created, frames, kind):
    counts = {status: sum(frame['status'] == status for frame in frames)
              for status in ('new', 'draft', 'accepted', 'negative')}
    return {'created_utc': created.isoformat(), 'format': kind, 'image_size': project.size,
            'image_count': len(frames), 'mask_count': sum(frame['mask_count'] for frame in frames),
            'accepted_count': counts['accepted'], 'negative_count': counts['negative'],
            'draft_count': counts['draft'], 'status_counts': counts,
            'excluded_count': len(project.frames) - len(frames),
            'coordinate_system': 'Prepared square images; continuous polygon area; inclusive vertex bounds.',
            'frames': frames}


def export_coco(project: Project) -> tuple[Path, int, int]:
    project = Project.open(project.root)
    selected = _training_frames(project)
    with _export_folder(project, 'coco') as (stage, destination, created):
        (stage / 'images').mkdir()
        images, annotations, provenance = [], [], []
        for image_id, index in enumerate(selected, start=1):
            filename = f'images/{image_id:06d}.png'
            shutil.copyfile(project.image_path(index), stage / filename)
            _verify_png(stage / filename, project.size)
            images.append({'id': image_id, 'file_name': filename,
                           'width': project.size, 'height': project.size})
            polygons = project.load(index)
            for polygon in polygons:
                xs, ys = zip(*polygon)
                annotations.append({
                    'id': len(annotations) + 1, 'image_id': image_id, 'category_id': 1,
                    'segmentation': [[coordinate for point in polygon for coordinate in point]],
                    'bbox': [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)],
                    'area': polygon_area(polygon), 'iscrowd': 0,
                })
            provenance.append(_provenance(project, index, image_id, len(polygons), filename))
        _write_json(stage / 'annotations.json', {
            'info': {'description': 'Sheep Segmentation', 'version': '1.0', 'date_created': created.isoformat()},
            'images': images, 'annotations': annotations,
            'categories': [{'id': 1, 'name': 'sheep', 'supercategory': 'animal'}],
        })
        _write_json(stage / 'report.json', _report(project, created, provenance, 'coco'))
    return destination, len(images), len(annotations)


def export_yolo(project: Project) -> tuple[Path, int, int]:
    project = Project.open(project.root)
    selected = _training_frames(project)
    with _export_folder(project, 'yolo') as (stage, destination, created):
        (stage / 'images').mkdir()
        (stage / 'labels').mkdir()
        provenance = []
        for image_id, index in enumerate(selected, start=1):
            filename = f'images/{image_id:06d}.png'
            shutil.copyfile(project.image_path(index), stage / filename)
            _verify_png(stage / filename, project.size)
            polygons = project.load(index)
            # repr preserves the complete round-trippable float precision; normalization
            # uses the square image side, including padding, exactly as YOLO expects.
            lines = ['0 ' + ' '.join(repr(coordinate / project.size)
                                    for point in polygon for coordinate in point)
                     for polygon in polygons]
            text = ''.join(line + '\n' for line in lines)
            label = stage / 'labels' / f'{image_id:06d}.txt'
            label.write_text(text, encoding='utf-8')
            if label.read_text(encoding='utf-8') != text:
                raise ValueError('Не удалось проверить записанные YOLO-метки.')
            provenance.append(_provenance(project, index, image_id, len(polygons), filename))
            provenance[-1]['label_file'] = f'labels/{image_id:06d}.txt'
        (stage / 'data.yaml').write_text(
            '# train and val share images only to check the dataset format.\n'
            '# Use a separate validation set for meaningful evaluation.\n'
            'train: images\nval: images\nnc: 1\nnames:\n  0: sheep\n', encoding='utf-8')
        report = _report(project, created, provenance, 'yolo-segmentation')
        report['coordinate_system'] = 'Polygon coordinates divided by the prepared square image side.'
        report['validation_note'] = 'train and val are identical for format checking; split before evaluation.'
        _write_json(stage / 'report.json', report)
    return destination, len(provenance), sum(frame['mask_count'] for frame in provenance)


def visualization_indices(project: Project) -> list[int]:
    """Saved accepted/draft frames with at least one polygon; visibility is an editor preference."""
    result = []
    for index in range(len(project.frames)):
        polygons = project.load(index)
        if project.frames[index]['status'] in {'accepted', 'draft'} and polygons:
            result.append(index)
    return result


def _contains(point, polygon):
    x, y = point
    inside = False
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return inside


def _edge_distance(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = max(0, min(1, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length)) if length else 0
    return math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy)


def _label_point(polygon):
    """Find a wide interior point, including for concave sheep outlines."""
    xs, ys = zip(*polygon)
    candidates = []
    # Horizontal interior intervals also find thin shapes missed by a rectangular grid.
    for row in range(1, 24):
        y = min(ys) + (max(ys) - min(ys)) * row / 24
        cuts = sorted(a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1])
                      for a, b in zip(polygon, polygon[1:] + polygon[:1])
                      if (a[1] > y) != (b[1] > y))
        for left, right in zip(cuts[::2], cuts[1::2]):
            candidates.append(((left + right) / 2, y))
    center = (sum(xs) / len(xs), sum(ys) / len(ys))
    if _contains(center, polygon):
        candidates.append(center)
    def clearance(point):
        return min(_edge_distance(point, a, b) for a, b in zip(polygon, polygon[1:] + polygon[:1]))
    best = max(candidates, key=clearance)
    return best, clearance(best)


def _draw_number(image, polygon, number, color):
    point, clearance = _label_point(polygon)
    font = ImageFont.load_default(size=16)
    text = str(number)
    left, top, right, bottom = font.getbbox(text)
    width, height = right - left + 8, bottom - top + 6
    badge = Image.new('RGBA', (width, height))
    drawing = ImageDraw.Draw(badge)
    drawing.rounded_rectangle((0, 0, width - 1, height - 1), radius=3,
                              fill=(18, 27, 35, 205), outline=(*color, 255), width=1)
    drawing.text((4 - left, 3 - top), text, font=font, fill='white')
    # Keep the entire badge inside an inscribed circle; tiny sheep get smaller labels.
    scale = min(1.0, 2 * clearance / (math.hypot(width, height) + 2))
    if scale < 1:
        resized = badge.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.Resampling.LANCZOS)
        badge.close()
        badge = resized
    image.alpha_composite(badge, (round(point[0] - badge.width / 2), round(point[1] - badge.height / 2)))
    badge.close()


def render_frame(project: Project, index: int, show_masks: bool = True) -> Image.Image:
    """Return a caller-owned RGB photo crop; disk coordinates and original files stay untouched."""
    frame = project._frame(index)
    try:
        with Image.open(project.image_path(index)) as source:
            if source.format != 'PNG' or source.size != (project.size, project.size):
                raise ValueError('Размер или формат подготовленного кадра не совпадает с проектом.')
            left, top, right, bottom = frame['bounds']
            rgb = source.convert('RGB')
            cropped = rgb.crop((left, top, right + 1, bottom + 1))
            rgb.close()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f'Не удалось открыть кадр для просмотра: {exc}') from exc
    if not show_masks:
        return cropped
    polygons = [[(x - left, y - top) for x, y in polygon] for polygon in project.load(index)]
    if not polygons:
        return cropped
    factor = 2
    overlay = Image.new('RGBA', (cropped.width * factor, cropped.height * factor))
    drawing = ImageDraw.Draw(overlay)
    colors, outlines = [], []
    for index, polygon in enumerate(polygons):
        hex_color = PALETTE[index % len(PALETTE)]
        color = tuple(int(hex_color[offset:offset + 2], 16) for offset in (1, 3, 5))
        colors.append(color)
        points = [(x * factor, y * factor) for x, y in polygon]
        drawing.polygon(points, fill=(*color, 38))
        outlines.append((points, color))
    for points, color in outlines:
        drawing.line(points + points[:1], fill=(*color, 245), width=3, joint='curve')
    reduced = overlay.resize(cropped.size, Image.Resampling.LANCZOS)
    overlay.close()
    base = cropped.convert('RGBA')
    cropped.close()
    annotated = Image.alpha_composite(base, reduced)
    base.close()
    reduced.close()
    for number, (polygon, color) in enumerate(zip(polygons, colors), start=1):
        _draw_number(annotated, polygon, number, color)
    result = annotated.convert('RGB')
    annotated.close()
    return result


def export_visualizations(project: Project) -> tuple[Path, int, int]:
    project = Project.open(project.root)
    selected = visualization_indices(project)
    if not selected:
        raise ValueError('Нет принятых кадров или сохранённых черновиков с масками для выгрузки PNG.')
    with _export_folder(project, 'visualizations') as (stage, destination, created):
        (stage / 'visualizations').mkdir()
        provenance = []
        for image_id, index in enumerate(selected, start=1):
            filename = f'visualizations/{image_id:06d}.png'
            image = render_frame(project, index)
            try:
                image.save(stage / filename, format='PNG')
                _verify_png(stage / filename, image.size)
                size = list(image.size)
            finally:
                image.close()
            provenance.append(_provenance(project, index, image_id, len(project.load(index)), filename))
            provenance[-1]['output_size'] = size
        report = _report(project, created, provenance, 'visualizations')
        report['coordinate_system'] = 'RGB PNG crops to inclusive photo bounds, with colored masks and numbered instances.'
        _write_json(stage / 'report.json', report)
    return destination / 'visualizations', len(provenance), sum(frame['mask_count'] for frame in provenance)
