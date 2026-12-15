"""Local synthetic videos only. PyAV is needed for integration cases; no NumPy."""
from fractions import Fraction
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from export import export_coco
from images import prepare_image
from project import Project
from video_import import _Timeline, _deny_external, _rotation, import_video

try:
    import av
except ImportError:
    av = None


class TimelineTests(unittest.TestCase):
    def test_pts_relative_to_first_and_rate_fallback(self):
        timeline = _Timeline(Fraction(10))
        def frame(pts):
            return SimpleNamespace(pts=pts, time_base=Fraction(1, 1000))
        self.assertEqual(timeline.time(frame(5000), 0), (0, "pts"))
        self.assertEqual(timeline.time(frame(5150), 1), (Fraction(3, 20), "pts"))
        self.assertEqual(timeline.time(frame(None), 2), (Fraction(1, 4), "rate"))
        self.assertEqual(timeline.time(frame(5400), 3), (Fraction(2, 5), "pts"))

    def test_missing_initial_pts_and_missing_rate(self):
        timeline = _Timeline(Fraction(5))
        self.assertEqual(timeline.time(SimpleNamespace(pts=None, time_base=None), 0)[0], 0)
        self.assertEqual(timeline.time(SimpleNamespace(pts=700, time_base=Fraction(1, 1000)), 1)[0],
                         Fraction(1, 5))
        timeline = _Timeline(None)
        timeline.time(SimpleNamespace(pts=None, time_base=None), 0)
        with self.assertRaisesRegex(ValueError, "частота"):
            timeline.time(SimpleNamespace(pts=None, time_base=None), 1)

    def test_external_io_is_denied_and_legacy_rotation(self):
        for url in ("https://example.invalid/video", "file:/tmp/video", "pipe:0"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "ссылки"):
                _deny_external(url, 0, {})
        frame = SimpleNamespace(side_data=[])
        stream = SimpleNamespace(metadata={"rotate": "90"})
        self.assertEqual(_rotation(frame, stream), -90)


@unittest.skipIf(av is None, "PyAV is not installed")
class VideoImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.source = self.base / "synthetic.mkv"
        self.root = self.base / "project"
        self.make_video(self.source)

    @staticmethod
    def make_video(path, timestamps=None):
        timestamps = list(range(25)) if timestamps is None else timestamps
        with av.open(str(path), mode="w", format="matroska") as output:
            stream = output.add_stream("ffv1", rate=10)
            stream.width, stream.height, stream.pix_fmt = 64, 32, "bgr0"
            for index, timestamp in enumerate(timestamps):
                with Image.new("RGB", (64, 32), (index * 7 % 256, 20, 40)) as image:
                    frame = av.VideoFrame.from_image(image)
                frame.pts, frame.time_base = timestamp, Fraction(1, 10)
                for packet in stream.encode(frame):
                    output.mux(packet)
            for packet in stream.encode():
                output.mux(packet)

    def test_selection_project_and_provenance(self):
        before = self.source.read_bytes()
        events = []
        with patch("images.shutil.copyfile", side_effect=AssertionError("Unexpected PNG copy")):
            project = import_video(self.source, self.root, 512,
                                   progress=lambda count, seconds: events.append((count, seconds)))
        self.assertEqual([frame["video"]["frame_index"] for frame in project.frames], [0, 10, 20])
        self.assertEqual([frame["video"]["timestamp_ms"] for frame in project.frames], [0, 1000, 2000])
        self.assertEqual(len(project.frames), 3)
        self.assertEqual(events[-1], (3, 2.0))
        self.assertEqual(events, sorted(events))
        self.assertEqual(self.source.read_bytes(), before)
        manifest = json.loads((self.root / "project.json").read_text(encoding="utf-8"))
        for index, frame in enumerate(manifest["frames"]):
            self.assertEqual(frame["video"]["name"], self.source.name)
            self.assertIn(f"{index * 1000:012d}ms", frame["name"])
            self.assertIn("ms_f", frame["original"])
            self.assertEqual(frame["source_size"], [64, 32])
            project.save(index, [], "negative")
        folder, count, masks = export_coco(project)
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        self.assertEqual((count, masks), (3, 0))
        self.assertEqual(report["frames"][2]["video"]["frame_index"], 20)
        self.assertEqual(Project.open(self.root).frames[1]["video"]["timestamp_ms"], 1000)

    def test_variable_pts_no_drift_and_no_duplicate_selection(self):
        self.source.unlink()
        self.make_video(self.source, [0, 3, 11, 12, 21, 40, 41, 52])
        project = import_video(self.source, self.root, 512)
        self.assertEqual([frame["video"]["frame_index"] for frame in project.frames], [0, 2, 4, 5, 7])
        self.assertEqual([frame["video"]["timestamp_ms"] for frame in project.frames],
                         [0, 1100, 2100, 4000, 5200])

    def test_cancel_during_extraction_cleans_only_staging(self):
        before = self.source.read_bytes()
        stop = [False]
        def progress(count, seconds):
            if count == 2:
                stop[0] = True
        with self.assertRaises(InterruptedError):
            import_video(self.source, self.root, 512, progress=progress, cancelled=lambda: stop[0])
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), before)

    def test_cancel_during_preparation(self):
        stop = [False]
        def prepare(*args, **kwargs):
            result = prepare_image(*args, **kwargs)
            stop[0] = True
            return result
        with patch("project.prepare_image", side_effect=prepare):
            with self.assertRaises(InterruptedError):
                import_video(self.source, self.root, 512, cancelled=lambda: stop[0])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_errors_and_preservation_of_nonempty_destination(self):
        for interval in (0, 0.09, 3601, float("nan"), float("inf"), True, "1"):
            with self.subTest(interval=interval), self.assertRaisesRegex(ValueError, "Интервал"):
                import_video(self.source, self.root, 512, interval)
        with self.assertRaises(ValueError):
            import_video(self.base / "missing.mp4", self.root, 512)
        self.root.mkdir()
        sentinel = self.root / "keep.txt"
        sentinel.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "пустой"):
            import_video(self.source, self.root, 512)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
        sentinel.unlink()
        corrupt = self.base / "playlist.mp4"
        corrupt.write_text("#EXTM3U\nhttps://example.invalid/video.ts\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "импортировать"):
            import_video(corrupt, self.root, 512)
        self.assertEqual(list(self.root.iterdir()), [])
        with patch("project.shutil.disk_usage", return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(ValueError, "свободного места"):
                import_video(self.source, self.root, 512)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_corrupt_video_metadata_is_rejected(self):
        import_video(self.source, self.root, 512)
        manifest_path = self.root / "project.json"
        original = json.loads(manifest_path.read_text(encoding="utf-8"))
        invalid = (("name", "../movie.mp4"), ("name", 12), ("name", ""),
                   ("timestamp_ms", -1), ("timestamp_ms", True), ("timestamp_ms", "1000"),
                   ("frame_index", -1))
        for field, value in invalid:
            document = json.loads(json.dumps(original))
            document["frames"][0]["video"][field] = value
            manifest_path.write_text(json.dumps(document), encoding="utf-8")
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "происхождение"):
                Project.open(self.root)

    def test_unc_and_url_are_rejected_before_path_resolution(self):
        for source in ("\\\\server\\share\\movie.mp4", "//server/share/movie.mp4",
                       "https://example.invalid/movie.mp4", "https:/example.invalid/movie.mp4"):
            with self.subTest(source=source), patch("video_import.Path.resolve", side_effect=AssertionError("resolve")):
                with self.assertRaisesRegex(ValueError, "локальный путь"):
                    import_video(source, self.root, 512)

    def test_open_uses_file_object_and_denies_secondary_inputs(self):
        original_open = av.open
        def checked_open(handle, **kwargs):
            self.assertTrue(hasattr(handle, "read"))
            self.assertEqual(kwargs["format"], "matroska")
            self.assertEqual(kwargs["options"]["protocol_whitelist"], "pipe")
            self.assertIs(kwargs["io_open"], _deny_external)
            return original_open(handle, **kwargs)
        with patch("av.open", side_effect=checked_open):
            import_video(self.source, self.root, 512)


if __name__ == "__main__":
    unittest.main()
