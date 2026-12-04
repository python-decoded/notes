import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from youtube_download.media_segmenter import AUDIO_FORMATS, VIDEO_FORMATS, MediaSegmenter


class ParseSegmentsTests(unittest.TestCase):
    def test_parse_supported_inputs(self):
        cases = {
            "  ": [],
            "0:35": [(0, 35), (35, None)],
            "1:44 0:35 0:35": [(0, 35), (35, 104), (104, None)],
            "0:35-0:55 1:35-2:55": [(35, 55), (95, 175)],
            "0:10-0:20-0:30": [(10, 20), (20, 30)],
            "0:10-0:20-0:30 0:20-0:30 0:40-0:50": [(10, 20), (20, 30), (40, 50)],
            "0:00-1:02:03": [(0, 3723)],
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(MediaSegmenter.parse(value), expected)

    def test_reject_invalid_inputs(self):
        for value in ("0:00", "0:60", "abc", "0:10-0:05", "0:10-0:10",
                      "0:10-0:20-0:15", "0:10-0:20-", "0:10 0:20-0:30"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    MediaSegmenter.parse(value)

    def test_missing_ffmpeg_or_ffprobe(self):
        for commands in ((None, "ffprobe"), ("ffmpeg", None)):
            with self.subTest(commands=commands):
                with patch("youtube_download.media_segmenter.shutil.which", side_effect=commands):
                    with self.assertRaisesRegex(ValueError, "requires FFmpeg and FFprobe"):
                        MediaSegmenter.split(Path("input.mp3"), Path("."), "input", False, [(0, 1)])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "FFmpeg and FFprobe are required for media integration tests")
class MediaSegmenterIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.script = Path(__file__).resolve().parents[1] / "media_segmenter.py"

    def create_media(self, extension):
        source = self.directory / f"sample media.{extension}"
        video = ["-f", "lavfi", "-i", "color=size=64x64:rate=20"] if extension == "mp4" else []
        subprocess.run(
            ["ffmpeg", "-v", "error", *video, "-f", "lavfi", "-i", "sine=frequency=440",
             "-t", "3", str(source)],
            check=True, capture_output=True, timeout=30,
        )
        return source

    def run_cli(self, source, *args):
        return subprocess.run(
            [sys.executable, str(self.script), str(source), *args],
            capture_output=True, text=True, timeout=30,
        )

    def assert_duration(self, path, expected):
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, check=True, timeout=30,
        )
        self.assertAlmostEqual(float(result.stdout), expected, delta=0.12)

    def test_cli_splits_mp4_next_to_source(self):
        source = self.create_media("mp4")
        result = self.run_cli(source, "0:01", "0:02")
        self.assertEqual(result.returncode, 0, result.stderr)
        outputs = sorted(self.directory.glob("sample media (*.mp4"))
        self.assertEqual([file.name for file in outputs], [
            "sample media (00.00-00.01).mp4",
            "sample media (00.01-00.02).mp4",
            "sample media (00.02-00.03).mp4",
        ])
        for output in outputs:
            self.assert_duration(output, 1)

    def test_cli_saves_only_requested_mp3_ranges_to_output_dir(self):
        source = self.create_media("mp3")
        destination = self.directory / "clips"
        result = self.run_cli(source, "0:00-0:01 0:02-0:03", "--output-dir", str(destination))
        self.assertEqual(result.returncode, 0, result.stderr)
        outputs = sorted(destination.iterdir())
        self.assertEqual([file.name for file in outputs], [
            "sample media (00.00-00.01).mp3",
            "sample media (00.02-00.03).mp3",
        ])
        for output in outputs:
            self.assert_duration(output, 1)

    def test_cli_rejects_out_of_bounds_ranges_before_writing(self):
        source = self.create_media("mp3")
        result = self.run_cli(source, "0:00-0:01", "0:02-0:10")
        self.assertEqual(result.returncode, 1)
        self.assertIn("exceeds the media duration", result.stderr)
        self.assertEqual(list(self.directory.iterdir()), [source])

    def test_cli_splits_chain_into_adjacent_ranges(self):
        source = self.create_media("mp3")
        result = self.run_cli(source, "0:01-0:02-0:03")
        self.assertEqual(result.returncode, 0, result.stderr)
        outputs = sorted(self.directory.glob("sample media (*.mp3"))
        self.assertEqual([file.name for file in outputs], [
            "sample media (00.01-00.02).mp3",
            "sample media (00.02-00.03).mp3",
        ])

    def test_cli_exports_supported_formats(self):
        source = self.create_media("mp4")
        for extension in VIDEO_FORMATS | AUDIO_FORMATS:
            with self.subTest(extension=extension):
                result = self.run_cli(source, "0:00-0:01", "--format", extension)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_duration(self.directory / f"sample media (00.00-00.01).{extension}", 1)

    def test_cli_rejects_video_output_for_audio_only_input(self):
        source = self.create_media("mp3")
        result = self.run_cli(source, "0:00-0:01", "--format", "mkv")
        self.assertEqual(result.returncode, 1)
        self.assertIn("requires a video stream", result.stderr)

    def test_split_preserves_existing_output(self):
        source = self.create_media("mp3")
        existing = self.directory / "sample media (00.00-00.01).mp3"
        existing.write_bytes(b"existing output")
        MediaSegmenter.split(source, self.directory, source.stem, False, [(0, 1), (1, 2)])
        self.assertEqual(existing.read_bytes(), b"existing output")
        self.assert_duration(self.directory / "sample media (00.01-00.02).mp3", 1)
