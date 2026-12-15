"""Synthetic local-only tests for dataset and visual presentation exports."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from export import (export_coco, export_visualizations, export_yolo, render_frame,
                    visualization_indices, _contains, _label_point)
from project import Project, atomic_json


class ExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        source = self.base / 'source'
        source.mkdir()
        self.background = (101, 123, 147)
        for index in range(5):
            Image.new('RGB', (200, 100), self.background).save(source / f'{index}.png')
        self.project = Project.create(source, self.base / 'project', 512)
        self.first = [(20.1234567890123, 150.25), (120.75, 150.25), (120.75, 240.5), (20.1234567890123, 240.5)]
        self.second = [(180.5, 170.125), (260.25, 170.125), (260.25, 260.5), (180.5, 260.5)]
        self.project.save(0, [self.first, self.second], 'accepted')
        self.project.save(1, [], 'negative')
        self.project.save(2, [self.second], 'draft')
        self.project.save(3, [], 'draft')
        # Fifth frame remains new.
        manifest_path = self.project.root / 'project.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['frames'][0]['video'] = {'name': 'flock.mp4', 'timestamp_ms': 1234,
                                        'frame_index': 37, 'rotation_degrees': 0}
        atomic_json(manifest_path, manifest)
        self.project = Project.open(self.project.root)

    def snapshot(self):
        return {str(path.relative_to(self.project.root)): path.read_bytes()
                for folder in ('images_original', 'images_fixed', 'annotations')
                for path in (self.project.root / folder).iterdir()}

    def test_yolo_selection_precision_negatives_and_portability(self):
        before = self.snapshot()
        folder, frames, masks = export_yolo(self.project)
        self.assertEqual((frames, masks), (2, 2))
        self.assertEqual({path.name for path in (folder / 'images').iterdir()}, {'000001.png', '000002.png'})
        self.assertEqual({path.name for path in (folder / 'labels').iterdir()}, {'000001.txt', '000002.txt'})
        self.assertEqual((folder / 'labels/000002.txt').read_bytes(), b'')
        lines = (folder / 'labels/000001.txt').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(lines), 2)
        for line, polygon in zip(lines, (self.first, self.second)):
            tokens = line.split()
            self.assertEqual(tokens[0], '0')
            coordinates = [float(token) for token in tokens[1:]]
            self.assertEqual(coordinates, [value / 512 for point in polygon for value in point])
            self.assertTrue(all(0 <= value <= 1 for value in coordinates))
        yaml = (folder / 'data.yaml').read_text(encoding='utf-8')
        self.assertIn('train: images\n', yaml)
        self.assertIn('val: images\n', yaml)
        self.assertIn('  0: sheep\n', yaml)
        self.assertIn('# Use a separate validation set', yaml)
        self.assertFalse(any(line.startswith('path:') for line in yaml.splitlines()))
        report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
        self.assertEqual(report['negative_count'], 1)
        self.assertEqual(report['excluded_count'], 3)
        self.assertEqual(report['frames'][0]['source_name'], '0.png')
        self.assertEqual(report['frames'][0]['video']['timestamp_ms'], 1234)
        self.assertEqual(self.snapshot(), before)

    def test_visualization_status_filter_and_clean_crop(self):
        self.assertEqual(visualization_indices(self.project), [0, 2])
        before = self.snapshot()
        clean = render_frame(self.project, 0, show_masks=False)
        annotated = render_frame(self.project, 0)
        try:
            self.assertEqual(clean.mode, 'RGB')
            self.assertEqual(clean.size, (512, 256))
            self.assertEqual(clean.getpixel((0, 0)), self.background)
            self.assertEqual(clean.getpixel((511, 255)), self.background)
            self.assertEqual(annotated.mode, 'RGB')
            self.assertEqual(annotated.size, clean.size)
            self.assertNotEqual(clean.tobytes(), annotated.tobytes())
            # Away from masks the original photo remains intact.
            self.assertEqual(annotated.getpixel((400, 200)), self.background)
            # Distinct instance colors also produce distinct translucent fills.
            self.assertNotEqual(annotated.getpixel((35, 40)), annotated.getpixel((200, 65)))
        finally:
            clean.close()
            annotated.close()
        self.assertEqual(self.snapshot(), before)

    def test_visualization_export_pngs_and_report(self):
        folder, frames, masks = export_visualizations(self.project)
        self.assertEqual((frames, masks), (2, 3))
        self.assertEqual(folder.name, 'visualizations')
        self.assertEqual({path.name for path in folder.iterdir()}, {'000001.png', '000002.png'})
        for path in folder.iterdir():
            with Image.open(path) as image:
                self.assertEqual((image.format, image.mode, image.size), ('PNG', 'RGB', (512, 256)))
                image.load()
        report = json.loads((folder.parent / 'report.json').read_text(encoding='utf-8'))
        self.assertEqual(report['status_counts'], {'new': 0, 'draft': 1, 'accepted': 1, 'negative': 0})
        self.assertEqual([frame['status'] for frame in report['frames']], ['accepted', 'draft'])
        self.assertEqual(report['frames'][0]['video']['frame_index'], 37)
        self.assertEqual(report['frames'][1]['project_index'], 2)
        self.assertEqual(report['frames'][0]['output_size'], [512, 256])
        self.assertEqual(report['frames'][0]['file_name'], 'visualizations/000001.png')

    def test_coco_contract_is_retained_and_all_exports_are_distinct(self):
        coco_folder, frames, masks = export_coco(self.project)
        self.assertEqual((frames, masks), (2, 2))
        document = json.loads((coco_folder / 'annotations.json').read_text(encoding='utf-8'))
        self.assertEqual(len(document['images']), 2)
        self.assertEqual(len(document['annotations']), 2)
        self.assertEqual(document['annotations'][0]['segmentation'],
                         [[coordinate for point in self.first for coordinate in point]])
        self.assertEqual(document['categories'][0]['name'], 'sheep')
        folders = [coco_folder]
        for exporter in (export_coco, export_yolo, export_yolo, export_visualizations, export_visualizations):
            folder, _, _ = exporter(self.project)
            folders.append(folder.parent if folder.name == 'visualizations' else folder)
        self.assertEqual(len(folders), len(set(folders)))
        self.assertTrue((coco_folder / 'annotations.json').is_file())
        self.assertFalse(any(path.name.startswith('.export-') for path in (self.project.root / 'exports').iterdir()))

    def test_failed_image_or_report_leaves_no_partial_export(self):
        exports = self.project.root / 'exports'
        for exporter in (export_coco, export_yolo, export_visualizations):
            with self.subTest(exporter=exporter.__name__):
                with patch('export._verify_png', side_effect=ValueError('bad PNG')):
                    with self.assertRaises(ValueError):
                        exporter(self.project)
                self.assertEqual(list(exports.iterdir()), [])
                with patch('export._write_json', side_effect=OSError('disk error')):
                    with self.assertRaises(OSError):
                        exporter(self.project)
                self.assertEqual(list(exports.iterdir()), [])
        self.project.image_path(0).write_bytes(b'broken image')
        for exporter in (export_yolo, export_visualizations):
            with self.subTest(corrupt=exporter.__name__), self.assertRaises(ValueError):
                exporter(self.project)
            self.assertEqual(list(exports.iterdir()), [])

    def test_empty_selection_refused_without_creating_export(self):
        for index in range(len(self.project.frames)):
            self.project.save(index, [], 'new')
        self.assertEqual(visualization_indices(self.project), [])
        for exporter in (export_coco, export_yolo, export_visualizations):
            with self.subTest(exporter=exporter.__name__), self.assertRaises(ValueError):
                exporter(self.project)
        self.assertEqual(list((self.project.root / 'exports').iterdir()), [])

    def test_render_returns_independent_image_and_rejects_bad_index(self):
        polygons = deepcopy(self.project.load(0))
        rendered = render_frame(self.project, 0, show_masks=False)
        rendered.putpixel((0, 0), (0, 0, 0))
        rendered.close()
        with render_frame(self.project, 0, show_masks=False) as fresh:
            self.assertEqual(fresh.getpixel((0, 0)), self.background)
        self.assertEqual(self.project.load(0), polygons)
        with self.assertRaises(ValueError):
            render_frame(self.project, -1)

    def test_label_centers_stay_inside_concave_polygons(self):
        polygons = [self.first, [(0, 0), (100, 0), (100, 20), (20, 20), (20, 100), (0, 100)],
                    [(0, 0), (100, 0), (40, 4)]]
        for polygon in polygons:
            with self.subTest(polygon=polygon):
                point, clearance = _label_point(polygon)
                self.assertTrue(_contains(point, polygon))
                self.assertGreater(clearance, 0)


if __name__ == '__main__':
    unittest.main()
