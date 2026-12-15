"""Synthetic project and COCO integration tests; no network or private photos."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from export import export_coco
from project import Project, atomic_json, validate_polygon


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.source = self.base / "source"
        self.source.mkdir()
        Image.new("RGB", (200, 100), "red").save(self.source / "a.jpg")
        Image.new("RGBA", (100, 200), (0, 0, 255, 0)).save(self.source / "b.png")
        self.root = self.source / "project"

    def create(self):
        return Project.create(self.source, self.root, 512)

    def test_import_fit_original_and_nonrecursive_source(self):
        nested = self.source / "nested"
        nested.mkdir()
        Image.new("RGB", (20, 20)).save(nested / "ignored.png")
        original = (self.source / "a.jpg").read_bytes()
        project = self.create()
        self.assertEqual(len(project.frames), 2)
        self.assertEqual(project.frames[0]["bounds"], [0, 128, 511, 383])
        self.assertEqual(project.frames[0]["scale"], [2.56, 2.56])
        self.assertEqual((self.root / project.frames[0]["original"]).read_bytes(), original)
        with Image.open(project.image_path(0)) as image:
            self.assertEqual(image.size, (512, 512))
            self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        with Image.open(project.image_path(1)) as image:
            self.assertEqual(image.getpixel((256, 256)), (255, 255, 255))

    def test_exif_orientation(self):
        for file in self.source.iterdir():
            file.unlink()
        image = Image.new("RGB", (200, 100), "red")
        exif = Image.Exif()
        exif[274] = 6
        image.save(self.source / "rotated.jpg", exif=exif)
        project = self.create()
        self.assertEqual(project.frames[0]["source_size"], [100, 200])
        self.assertEqual(project.frames[0]["bounds"], [128, 0, 383, 511])

    def test_save_reload_and_edit_copy(self):
        project = self.create()
        polygon = [(1, 129), (50, 129), (50, 180)]
        project.save(0, [polygon], "accepted")
        loaded = project.load(0)
        loaded[0][0] = (20, 140)
        reopened = Project.open(self.root)
        self.assertEqual(reopened.frames[0]["status"], "accepted")
        self.assertEqual(reopened.load(0), [polygon])
        project.save(0, [], "draft")
        self.assertEqual(Project.open(self.root).frames[0]["status"], "draft")
        for status in ("negative", "new"):
            project.save(0, [], status)
            self.assertEqual(Project.open(self.root).frames[0]["status"], status)

    def test_invalid_status_transitions_preserve_previous_annotation(self):
        project = self.create()
        polygon = [(1, 129), (50, 129), (50, 180)]
        project.save(0, [polygon], "draft")
        for polygons, status in (([], "accepted"), ([polygon], "negative"),
                                 ([polygon], "new"), ([], "unknown")):
            with self.subTest(status=status), self.assertRaises(ValueError):
                project.save(0, polygons, status)
        self.assertEqual(project.load(0), [polygon])
        self.assertEqual(project.frames[0]["status"], "draft")
        with self.assertRaises(ValueError):
            project.load(-1)

    def test_atomic_save_failure_retains_annotation_and_status(self):
        project = self.create()
        annotation = self.root / project.frames[0]["annotation"]
        before = annotation.read_bytes()
        with patch("project.os.replace", side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                project.save(0, [], "negative")
        self.assertEqual(annotation.read_bytes(), before)
        self.assertEqual(project.frames[0]["status"], "new")
        self.assertEqual(list(annotation.parent.glob(".save-*")), [])

    def test_json_paths_cannot_escape(self):
        project = self.create()
        manifest_path = self.root / "project.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for path in ("../source.jpg", "/tmp/outside.jpg", "C:/outside.jpg", "..\\outside.jpg"):
            with self.subTest(path=path):
                manifest["frames"][0]["fixed"] = path
                atomic_json(manifest_path, manifest)
                with self.assertRaises(ValueError):
                    Project.open(project.root)

    def test_import_rejects_nonempty_and_corrupt_input(self):
        self.root.mkdir()
        sentinel = self.root / "keep.txt"
        sentinel.write_text("keep", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
        sentinel.unlink()
        (self.source / "bad.png").write_bytes(b"not an image")
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_coco_selection_geometry_and_distinct_exports(self):
        project = self.create()
        polygon = [(10, 140), (30, 140), (30, 160), (10, 160)]
        project.save(0, [polygon], "accepted")
        project.save(1, [], "negative")
        folder, frames, masks = export_coco(project)
        self.assertEqual((frames, masks), (2, 1))
        coco = json.loads((folder / "annotations.json").read_text(encoding="utf-8"))
        annotation = coco["annotations"][0]
        self.assertEqual(annotation["bbox"], [10, 140, 20, 20])
        self.assertEqual(annotation["area"], 400)
        self.assertEqual(annotation["segmentation"], [[10, 140, 30, 140, 30, 160, 10, 160]])
        self.assertEqual([a["image_id"] for a in coco["annotations"]], [1])
        for image in coco["images"]:
            self.assertTrue((folder / image["file_name"]).is_file())
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["negative_count"], 1)
        second, _, _ = export_coco(project)
        self.assertNotEqual(folder, second)
        self.assertTrue((folder / "annotations.json").exists())
        project.save(0, [polygon], "draft")
        _, frames, masks = export_coco(project)
        self.assertEqual((frames, masks), (1, 0))
        project.save(1, [], "new")
        with self.assertRaises(ValueError):
            export_coco(project)


    def test_export_rejects_corrupt_or_wrong_size_png(self):
        project = self.create()
        project.save(0, [], "negative")
        fixed = project.image_path(0)
        for damage in ("corrupt", "wrong_size"):
            if damage == "corrupt":
                fixed.write_bytes(b"not a png")
            else:
                Image.new("RGB", (40, 40)).save(fixed, format="PNG")
            with self.subTest(damage=damage), self.assertRaises(ValueError):
                export_coco(project)
            self.assertEqual(list((project.root / "exports").iterdir()), [])

    def test_annotation_symlink_cannot_overwrite_original(self):
        project = self.create()
        annotation = project.root / project.frames[0]["annotation"]
        original = project.root / project.frames[0]["original"]
        before = original.read_bytes()
        annotation.unlink()
        try:
            annotation.symlink_to(original)
        except (OSError, NotImplementedError):
            self.skipTest("Symbolic links unavailable on this system")
        with self.assertRaises(ValueError):
            project.save(0, [], "negative")
        self.assertEqual(original.read_bytes(), before)
        with self.assertRaises(ValueError):
            Project.open(project.root)


class PolygonTests(unittest.TestCase):
    def test_valid_polygons_including_boundary_and_concave(self):
        for polygon in ([(0, 0), (10, 0), (10, 10)],
                        [(0, 0), (10, 0), (5, 5), (10, 10), (0, 10)]):
            validate_polygon(polygon, [0, 0, 10, 10])
            validate_polygon(list(reversed(polygon)), [0, 0, 10, 10])

    def test_rejects_invalid_polygons(self):
        polygons = [[], [(1, 1), (2, 2)], [(0, 0), (5, 5), (10, 10)],
                    [(0, 0), (10, 10), (0, 10), (10, 0)],
                    [(0, 0), (10, 0), (10, 10), (0, 0)],
                    [(-1, 0), (5, 0), (5, 5)],
                    [(0, 0), (10, 0), (float("nan"), 5)],
                    [(0, 0), (10, 0), (True, 5)],
                    [(0, 0), (10, 0), (5, 0), (5, 5)],
                    [(0, 0), (5, 0), (10, 0), (10, 5), (5, 0), (0, 5)]]
        for polygon in polygons:
            with self.subTest(polygon=polygon), self.assertRaises(ValueError):
                validate_polygon(polygon, [0, 0, 10, 10])
        with self.assertRaises(ValueError):
            validate_polygon([(1, 127), (10, 140), (1, 150)], [0, 128, 511, 383])


if __name__ == "__main__":
    unittest.main()
