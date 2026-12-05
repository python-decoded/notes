from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from VideoCutter.workspace import Clip, find_tools, waveform
from VideoCutter.session_state import SessionState
from VideoCutter.diagnostics import safe_detail
from VideoCutter.youtube_source import (
    download_youtube_audio, download_youtube_section, find_youtube_runtime, preview_youtube,
    YoutubePreview, youtube_video_id,
)
from VideoCutter.media_segmenter import MediaSegmenter


class WorkspaceTests(unittest.TestCase):
    def test_diagnostics_hide_stream_url_but_keep_http_status(self):
        self.assertEqual(
            safe_detail("HTTP error 429\nFailed to open https://example.test/video?token=private"),
            "HTTP error 429 Failed to open [URL hidden]",
        )

    def test_youtube_stream_is_refreshed_before_expiry(self):
        preview = YoutubePreview("QKo3uGvjlKY", "Video", "", {}, 8000, 640, 360)
        with patch("VideoCutter.youtube_source.time.time", return_value=1000):
            self.assertFalse(preview.stream_usable())
            preview.resource = "https://example.test/video?expire=1029"
            self.assertFalse(preview.stream_usable())
            preview.resource = "https://example.test/video?expire=1100"
            self.assertTrue(preview.stream_usable())

    def test_shorter_source_preserves_hidden_cuts(self):
        clip = Clip(Path("short.mp4"), 4_000, "Video", "Audio", cuts=[1_000, 4_000, 7_000])
        clip.select_at(4_000)
        self.assertEqual(clip.active_cuts, [1_000])
        self.assertEqual(clip.ranges(False), [(0.0, 1.0), (1.0, None)])
        self.assertEqual(clip.ranges(True), [(1.0, None)])
        self.assertFalse(clip.select_cut(4_000))
        clip.replace_cuts("00:02")
        self.assertEqual(clip.cuts, [2_000, 4_000, 7_000])
        clip.duration = 8_000
        self.assertEqual(clip.active_cuts, [2_000, 4_000, 7_000])

    def test_missing_local_project_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "missing.mp4"
            session = SessionState(root)
            clip = Clip(path, 8000, "Video", "Audio", cuts=[3000], custom_project_name="Проєкт")
            session.active_clip = clip
            session.save({path: clip})

            restored = session.load()[path]
            self.assertTrue(restored.source_missing)
            self.assertIs(session.active_clip, restored)
            self.assertEqual(restored.cuts, [3000])
            self.assertEqual(restored.project_name, "Проєкт")

    def test_cached_youtube_entry_survives_restart_and_can_be_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = SessionState(root)
            video_id = "QKo3uGvjlKY"
            original = root / "original.mp4"
            original.touch()
            preview = YoutubePreview(video_id, "Video", "https://example.test/signed", {}, 8000, 640, 360)
            clip = Clip(None, 8000, "Video", "Audio", cuts=[3000], position=4500, youtube=preview)
            self.assertEqual(clip.export_prefix, "Video")
            clip.custom_project_name = "Мій проєкт"
            session.active_clip = clip
            session.save({video_id: clip, original: Clip(original, 8000, "Video", "Audio")})
            session.cache.mkdir()
            clip.peaks, clip.detailed_peaks = [0.5], [0.2, 0.5]
            session.save_waveform(clip)
            video = session.cache / f"{video_id}.video.mp4"
            audio = session.cache / f"{video_id}.audio.m4a"
            unrelated = session.cache / "other.video.mp4"
            for path in (video, audio, unrelated):
                path.touch()

            reopened = SessionState(root)
            restored = reopened.load()
            self.assertIs(reopened.active_clip, restored[video_id])
            self.assertEqual(restored[video_id].cuts, [3000])
            self.assertEqual(restored[video_id].position, 4500)
            self.assertEqual(restored[video_id].export_prefix, "Мій проєкт")
            self.assertEqual(restored[video_id].name, "Video")
            self.assertEqual(restored[video_id].youtube.resource, "")
            self.assertIn(original, restored)
            self.assertEqual(restored[original].export_prefix, "original")
            self.assertEqual(reopened.cached_media(video_id, audio_only=True), video)
            self.assertEqual(reopened.load_waveform(video_id, 8000), ([0.5], [0.2, 0.5]))
            self.assertIsNone(reopened.load_waveform(video_id, 9000))
            reopened.remove_cached_media(video_id)
            del restored[video_id]
            reopened.save(restored)
            self.assertIsNone(reopened.cached_media(video_id, audio_only=True))
            self.assertIsNone(reopened.load_waveform(video_id, 8000))
            self.assertNotIn(video_id, reopened.load())
            self.assertIsNone(reopened.active_clip)
            self.assertTrue(unrelated.exists())
            self.assertTrue(original.exists())

    def test_youtube_waveform_download_requests_audio_only(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            audio = folder / "waveform-audio.m4a"
            audio.touch()
            def write_path(command, *, stdout, **kwargs):
                stdout.write(str(audio).encode("utf-8"))
                return subprocess.CompletedProcess(command, 0)
            with patch("VideoCutter.youtube_source.youtube_packages_installed", return_value=True), patch(
                "VideoCutter.youtube_source.subprocess.run", side_effect=write_path
            ) as run:
                output = download_youtube_audio("QKo3uGvjlKY", ("node", "node", "22.1.0"), folder)
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("--format") + 1], "worstaudio")
            self.assertEqual(output, audio.resolve())

    def test_pasted_cut_times(self):
        clip = Clip(Path("sample.mp4"), 900_000, "", "")
        clip.replace_cuts("12:23\n00:54 00:45 00:54; 01:02.5")
        self.assertEqual(clip.cuts, [45_000, 54_000, 62_500, 743_000])
        clip.replace_cuts("00:45 15:00 invalid 00:00 01:99 01:60:00 01:03.125")
        self.assertEqual(clip.cuts, [45_000, 63_125])
        clip.replace_cuts("")
        self.assertEqual(clip.cuts, [])

    def test_undo_cut_edits_including_a_whole_drag(self):
        clip = Clip(Path("sample.mp4"), 10_000, "", "", cuts=[2_000], position=5_000)
        self.assertTrue(clip.add_cut())
        drag_start = clip.cut_snapshot()
        self.assertTrue(clip.move_selected_cut(5_100, record=False))
        self.assertTrue(clip.move_selected_cut(5_500, record=False))
        clip.record_cut_change(drag_start)
        self.assertTrue(clip.move_selected_cut(6_500))
        self.assertTrue(clip.remove_cut())
        clip.replace_cuts("00:03 00:08")
        clip.replace_cuts("00:08 00:03")
        for cuts in ([2_000], [2_000, 6_500], [2_000, 5_500], [2_000, 5_000], [2_000]):
            self.assertTrue(clip.undo_cut_change())
            self.assertEqual(clip.cuts, cuts)
            self.assertEqual(clip.position, 5_000)
        self.assertFalse(clip.undo_cut_change())

    def test_pasted_youtube_chapters(self):
        clip = Clip(Path("sample.mp4"), 6_000_000, "", "")
        clip.replace_cuts(
            "[[01:34:23](https://www.youtube.com/watch?v=QKo3uGvjlKY&t=5663s)] - Track "
            "[[00:00:00](https://www.youtube.com/watch?v=QKo3uGvjlKY)] - Intro "
            "1:34:23.968 00:34 1:34:23.9 0:34 1:34:23.96 "
            "https://example.com/time/00:12 01:60:00 00:44.1234"
        )
        self.assertEqual(clip.cuts, [34_000, 5_663_000, 5_663_900, 5_663_960, 5_663_968])

    def test_youtube_export_requests_only_the_selected_section(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            section = folder / "section-30.125-40.125.webm"
            section.touch()
            def write_path(command, *, stdout, **kwargs):
                stdout.write(str(section).encode("utf-8"))
                return subprocess.CompletedProcess(command, 0)
            with patch("VideoCutter.youtube_source.youtube_packages_installed", return_value=True), patch(
                "VideoCutter.youtube_source.subprocess.run", side_effect=write_path
            ) as run:
                output = download_youtube_section(
                    "QKo3uGvjlKY", "ffmpeg", ("node", "node", "22.1.0"), folder, 30.125, 40.125,
                    audio_only=True,
                )
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("--download-sections") + 1], "*30.125-40.125")
            self.assertIn("--force-keyframes-at-cuts", command)
            self.assertEqual(command[command.index("--format") + 1], "bestaudio")
            self.assertEqual(run.call_args.kwargs["timeout"], 90)
            self.assertEqual(output, section.resolve())

    def test_youtube_download_timeout_returns_a_readable_error(self):
        with tempfile.TemporaryDirectory() as directory, patch(
            "VideoCutter.youtube_source.youtube_packages_installed", return_value=True
        ), patch(
            "VideoCutter.youtube_source.subprocess.run",
            side_effect=subprocess.TimeoutExpired("yt-dlp", 90),
        ):
            with self.assertRaisesRegex(ValueError, "90"):
                download_youtube_section(
                    "QKo3uGvjlKY", "ffmpeg", ("node", "node", "22.1.0"), Path(directory), 10, 20,
                )

    def test_youtube_preview_only_requests_stream_metadata(self):
        result = subprocess.CompletedProcess([], 0, stdout=(
            '{"url":"https://example.test/stream.mp4","title":"Demo",'
            '"duration":5.25,"width":640,"height":360,"http_headers":{"User-Agent":"Demo"}}'
        ))
        with patch("VideoCutter.youtube_source.youtube_packages_installed", return_value=True), patch(
            "VideoCutter.youtube_source.subprocess.run", return_value=result
        ) as run:
            preview = preview_youtube("QKo3uGvjlKY", ("node", "node", "22.1.0"), avoid_format="18")
        command = run.call_args.args[0]
        self.assertIn("--skip-download", command)
        self.assertNotIn("--output", command)
        self.assertIn("format_id!=18", command[command.index("--format") + 1])
        self.assertEqual(preview.duration_ms, 5250)
        self.assertEqual(preview.headers, {"User-Agent": "Demo"})

    def test_youtube_runtime_prefers_supported_deno_and_falls_back_to_node(self):
        deno = subprocess.CompletedProcess([], 0, stdout="deno 2.3.0\n")
        old_deno = subprocess.CompletedProcess([], 0, stdout="deno 2.2.9\n")
        node = subprocess.CompletedProcess([], 0, stdout="v22.1.0\n")
        with patch("VideoCutter.youtube_source.shutil.which", side_effect=["deno"]), patch(
            "VideoCutter.youtube_source.subprocess.run", return_value=deno
        ):
            self.assertEqual(find_youtube_runtime(), ("deno", "deno", "2.3.0"))
        with patch("VideoCutter.youtube_source.shutil.which", side_effect=["deno", "node"]), patch(
            "VideoCutter.youtube_source.subprocess.run", side_effect=[old_deno, node]
        ):
            self.assertEqual(find_youtube_runtime(), ("node", "node", "22.1.0"))

    def test_youtube_url_and_id(self):
        video_id = "QKo3uGvjlKY"
        for source in (video_id, f"https://www.youtube.com/watch?v={video_id}&list=playlist",
                       f"https://youtu.be/{video_id}", f"https://youtube.com/shorts/{video_id}"):
            with self.subTest(source=source):
                self.assertEqual(youtube_video_id(source), video_id)
        for source in ("https://example.com/watch?v=QKo3uGvjlKY",
                       "https://www.youtube.com/playlist?list=playlist", "invalid"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                youtube_video_id(source)

    def test_multiple_segments_export_in_timeline_order(self):
        clip = Clip(Path("sample.mp4"), 5000, "", "", cuts=[1000, 2000, 3000, 4000])
        clip.select_at(3200)
        clip.select_at(1200, toggle=True)
        self.assertEqual(clip.ranges(True), [(1, 2), (3, 4)])
        clip.select_at(3200, toggle=True)
        self.assertEqual(clip.ranges(True), [(1, 2)])
        clip.select_at(500, extend=True)
        self.assertEqual(clip.ranges(True), [(0, 1), (1, 2), (2, 3), (3, 4)])
        clip.select_at(4500)
        self.assertEqual(clip.ranges(True), [(4, None)])
        clip.select_at(4500, toggle=True)
        self.assertEqual(clip.ranges(True), [])

    def test_selected_range_tracks_cut_edits(self):
        clip = Clip(Path("sample.mp4"), 3000, "1920 × 1080", "")
        clip.select_at(1250)
        self.assertTrue(clip.add_cut())
        clip.select_at(2450)
        self.assertTrue(clip.add_cut())
        self.assertEqual(clip.ranges(False), [(0, 1.25), (1.25, 2.45), (2.45, None)])
        clip.select_at(1550)
        self.assertEqual(clip.ranges(True), [(1.25, 2.45)])
        self.assertFalse(clip.remove_cut())
        self.assertTrue(clip.select_cut(2450))
        self.assertTrue(clip.remove_cut())
        self.assertEqual(clip.ranges(True), [(1.25, None)])

    def test_drag_moves_selected_cut_across_other_cuts(self):
        clip = Clip(Path("sample.mp4"), 3000, "", "", cuts=[500, 1000, 2000])
        self.assertTrue(clip.select_cut(1000))
        self.assertTrue(clip.move_selected_cut(1400))
        self.assertEqual(clip.selected_cut, 1400)
        self.assertEqual(clip.ranges(False), [(0, .5), (.5, 1.4), (1.4, 2), (2, None)])
        self.assertFalse(clip.move_selected_cut(2000))
        self.assertTrue(clip.move_selected_cut(2500))
        self.assertEqual(clip.cuts, [500, 2000, 2500])
        self.assertTrue(clip.move_selected_cut(250))
        self.assertEqual(clip.cuts, [250, 500, 2000])
        self.assertEqual(clip.selected_cut, 250)
        self.assertTrue(clip.move_selected_cut(3001))
        self.assertEqual(clip.cuts, [500, 2000, 2999])

    def test_dependency_check_reports_missing_and_unusable_tools(self):
        with patch("VideoCutter.workspace.shutil.which", side_effect=["ffmpeg", None]), patch(
            "VideoCutter.workspace.subprocess.run", side_effect=OSError("cannot run")
        ):
            self.assertEqual(find_tools(), ({}, ["ffmpeg", "ffprobe"]))

    def test_local_video_waveform_and_fractional_export(self):
        tools, missing = find_tools()
        if missing:
            self.skipTest("FFmpeg and FFprobe are required")
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / "Вихідне відео.mp4"
            subprocess.run(
                [tools["ffmpeg"], "-v", "error", "-f", "lavfi", "-i", "color=size=64x64:rate=25",
                 "-f", "lavfi", "-i", "sine=frequency=220", "-t", "2", str(source)],
                check=True, capture_output=True, timeout=30,
            )
            clip = Clip.load(source, tools["ffprobe"])
            self.assertEqual(clip.duration, 2000)
            self.assertTrue(clip.video_info)
            self.assertTrue(clip.audio_info)
            self.assertEqual(max(waveform(clip, tools["ffmpeg"])), 1)
            clip.select_at(640)
            self.assertTrue(clip.add_cut())
            clip.select_at(1480)
            self.assertTrue(clip.add_cut())
            clip.select_at(900)
            binaries = (tools["ffmpeg"], tools["ffprobe"])
            shifted_paths = MediaSegmenter.split(
                source, folder, "Remote clip", None, [(0.0, .84)],
                output_format="mp4", binaries=binaries, timeline_offset=30.125,
            )
            self.assertEqual(shifted_paths[0].name, "Remote clip (00.30.125-00.30.965).mp4")
            self.assertAlmostEqual(Clip.load(shifted_paths[0], tools["ffprobe"]).duration, 840, delta=45)
            for extension in ("mp4", "wav"):
                paths = MediaSegmenter.split(
                    source, folder, source.stem, None, clip.ranges(True),
                    output_format=extension, binaries=binaries,
                )
                self.assertEqual([p.name for p in paths], [f"{source.stem} (00.00.640-00.01.480).{extension}"])
                self.assertAlmostEqual(Clip.load(paths[0], tools["ffprobe"]).duration, 840, delta=45)
                self.assertEqual(MediaSegmenter.split(
                    source, folder, source.stem, None, clip.ranges(True),
                    output_format=extension, binaries=binaries,
                ), [])
