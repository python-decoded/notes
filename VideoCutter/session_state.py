"""Persistent media list and application-owned YouTube cache."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .workspace import Clip
from .youtube_source import VIDEO_ID, YoutubePreview, download_youtube_media


def data_folder() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "VideoCutter"


class SessionState:
    def __init__(self, root: Path):
        self.root = root
        self.file = root / "session.json"
        self.cache = root / "youtube"
        self.active_clip: Clip | None = None

    def load(self) -> dict:
        self.active_clip = None
        try:
            entries = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(entries, list):
            return {}
        clips = {}
        for entry in entries:
            try:
                metadata = entry["youtube"]
                path = Path(entry["path"]) if entry["path"] else None
                if metadata:
                    preview = YoutubePreview(resource="", headers={}, **metadata)
                    if not VIDEO_ID.fullmatch(preview.video_id):
                        continue
                    key = preview.video_id
                elif path is not None:
                    key, preview = path, None
                else:
                    continue
                clip = Clip(path, entry["duration"], entry["video_info"], entry["audio_info"],
                            cuts=entry["cuts"], youtube=preview, video_codec=entry.get("video_codec", ""),
                            custom_project_name=entry.get("project_name") or "")
                clip.select_at(entry["position"])
                clips[key] = clip
                if entry.get("active") is True:
                    self.active_clip = clip
            except (KeyError, OSError, TypeError, ValueError):
                continue
        return clips

    def save(self, clips) -> None:
        entries = []
        for clip in clips.values():
            metadata = None
            if clip.youtube:
                video = clip.youtube
                metadata = {
                    "video_id": video.video_id, "title": video.title,
                    "duration_ms": video.duration_ms, "width": video.width, "height": video.height,
                }
            entries.append({
                "path": str(clip.path) if clip.path else None, "youtube": metadata,
                "duration": clip.duration, "video_info": clip.video_info, "audio_info": clip.audio_info,
                "position": clip.position, "cuts": clip.cuts,
                "video_codec": clip.video_codec,
                "project_name": clip.custom_project_name,
                "active": clip is self.active_clip,
            })
        self.write_json(self.file, entries)

    @staticmethod
    def write_json(destination: Path, value) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent, delete=False) as work:
            path = Path(work.name)
            json.dump(value, work, ensure_ascii=False)
        try:
            path.replace(destination)
        finally:
            path.unlink(missing_ok=True)

    def load_waveform(self, video_id: str, duration: int):
        if not VIDEO_ID.fullmatch(video_id):
            return None
        try:
            data = json.loads((self.cache / f"{video_id}.waveform.json").read_text(encoding="utf-8"))
            if data["duration"] != duration:
                return None
            levels = data["base"], data["detail"]
            if all(isinstance(level, list) and level and all(
                isinstance(peak, (int, float)) and 0 <= peak <= 1 for peak in level
            ) for level in levels):
                return levels
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return None

    def save_waveform(self, clip: Clip) -> None:
        video_id = clip.youtube.video_id
        if VIDEO_ID.fullmatch(video_id):
            self.write_json(self.cache / f"{video_id}.waveform.json", {
                "duration": clip.duration, "base": clip.peaks, "detail": clip.detailed_peaks,
            })

    def cached_media(self, video_id: str, *, audio_only: bool = False) -> Path | None:
        if not VIDEO_ID.fullmatch(video_id):
            return None
        kinds = ("video", "audio") if audio_only else ("video",)
        for kind in kinds:
            for path in self.cache.glob(f"{video_id}.{kind}.*"):
                if not path.is_symlink() and path.is_file():
                    return path
        return None

    def cache_source(self, clip, runtime, ffmpeg, *, audio_only, cancel=None):
        video_id = clip.youtube.video_id
        existing = self.cached_media(video_id, audio_only=audio_only)
        if existing:
            return existing
        self.cache.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.cache, ignore_cleanup_errors=True) as scratch:
            source = download_youtube_media(video_id, runtime, Path(scratch), [
                "--ffmpeg-location", str(Path(ffmpeg).parent),
                "--format", "bestaudio" if audio_only else "bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv+ba/b",
                "--output", "source.%(ext)s",
            ], timeout=max(300, clip.duration / 1000 * 2), cancel=cancel)
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Завантаження скасовано.")
            kind = "audio" if audio_only else "video"
            return source.replace(self.cache / f"{video_id}.{kind}{source.suffix}")

    def remove_cached_media(self, video_id: str) -> None:
        if VIDEO_ID.fullmatch(video_id):
            (self.cache / f"{video_id}.waveform.json").unlink(missing_ok=True)
            for kind in ("video", "audio"):
                for path in self.cache.glob(f"{video_id}.{kind}.*"):
                    if path.is_file() or path.is_symlink():
                        path.unlink()
