"""Local media metadata, timeline state and dependency checks."""
from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from fractions import Fraction
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from .media_segmenter import NO_CONSOLE, probe_media
from .youtube_source import YoutubePreview, download_youtube_audio

TOOLS = ("ffmpeg", "ffprobe")
TIMECODE_PATTERN = r"(?:(\d{1,9}):)?(\d{1,9}):([0-5]\d)(?:\.(\d{1,3}))?"
PASTED_TIMECODE = re.compile(rf"(?<![\w:.-]){TIMECODE_PATTERN}(?![\w:.])", re.ASCII)
PASTED_URL = re.compile(r"https?://[^\s<>\[\]()]+", re.IGNORECASE)


def find_tools(directory: Path | None = None) -> tuple[dict[str, str], list[str]]:
    found, missing = {}, []
    for name in TOOLS:
        executable = shutil.which(name, path=None if directory is None else str(directory))
        if not executable:
            missing.append(name)
            continue
        try:
            subprocess.run(
                [executable, "-version"], check=True, timeout=5,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=NO_CONSOLE,
            )
        except (OSError, subprocess.SubprocessError):
            missing.append(name)
        else:
            found[name] = str(Path(executable).resolve())
    return found, missing


def timecode(milliseconds: int, *, show_hours: bool = False) -> str:
    whole_seconds, fraction = divmod(milliseconds, 1000)
    minutes, seconds = divmod(whole_seconds, 60)
    if show_hours and minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{fraction:03d}"
    return f"{minutes:02d}:{seconds:02d}.{fraction:03d}"


def parse_timecode(value: str) -> int | None:
    match = re.fullmatch(TIMECODE_PATTERN, value.strip(), re.ASCII)
    if not match:
        return None
    hours, minutes, seconds, fraction = match.groups()
    if hours is not None and int(minutes) >= 60:
        return None
    seconds_total = (int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)
    return seconds_total * 1000 + int((fraction or "").ljust(3, "0"))


def parse_cut_times(value: str, duration: int) -> list[int]:
    cuts = set()
    for match in PASTED_TIMECODE.finditer(PASTED_URL.sub(" ", value)):
        position = parse_timecode(match.group())
        if position is not None and 0 < position < duration:
            cuts.add(position)
    return sorted(cuts)


@dataclass
class Clip:
    path: Path | None
    duration: int
    video_info: str
    audio_info: str
    cuts: list[int] = field(default_factory=list)
    position: int = 0
    selected: int = 0
    peaks: list[float] | None = None
    detailed_peaks: list[float] | None = None
    waveform_status: str = ""
    selected_cut: int | None = None
    selected_segments: set[int] = field(default_factory=lambda: {0})
    youtube: YoutubePreview | None = None
    video_codec: str = ""
    custom_project_name: str = ""
    _cut_history: list[tuple[tuple[int, ...], int | None]] = field(
        default_factory=list, init=False, repr=False, compare=False,
    )

    @property
    def name(self) -> str:
        return self.youtube.title if self.youtube else self.path.name

    @property
    def source_missing(self) -> bool:
        return self.youtube is None and self.path is not None and not self.path.is_file()

    @property
    def project_name(self) -> str:
        return self.custom_project_name or (self.youtube.title if self.youtube else self.path.stem)

    @property
    def export_prefix(self) -> str:
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", self.project_name)[:150].strip(" .") or "Проєкт"

    @classmethod
    def load(cls, path: Path, ffprobe: str) -> "Clip":
        metadata = probe_media(path, ffprobe)
        duration = float(metadata.get("format", {}).get("duration", "nan"))
        if not math.isfinite(duration) or round(duration * 1000) <= 0:
            raise ValueError("Не вдалося визначити тривалість медіафайлу.")
        streams = metadata.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video"
                      and not s.get("disposition", {}).get("attached_pic")), None)
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if video is None and audio is None:
            raise ValueError("У файлі немає відео чи аудіо.")
        video_info = audio_info = ""
        if video:
            video_info = f"{video.get('width', '?')} × {video.get('height', '?')}"
            try:
                fps = float(Fraction(video.get("avg_frame_rate", "0/0")))
            except (ValueError, ZeroDivisionError):
                fps = 0
            if fps:
                video_info += f"  ·  {fps:.2f}".rstrip("0").rstrip(".") + " FPS"
        if audio:
            channels = audio.get("channels", 0)
            sample_rate = int(audio.get("sample_rate") or 0)
            audio_info = f"{sample_rate / 1000:g} кГц  ·  {channels} кан."
        return cls(path, round(duration * 1000), video_info, audio_info,
                   video_codec=(video.get("codec_name") or "") if video else "")

    @property
    def active_cuts(self) -> list[int]:
        return self.cuts[:bisect_left(self.cuts, self.duration)]

    @property
    def segments(self) -> list[tuple[int, int]]:
        cuts = self.active_cuts
        return list(zip([0, *cuts], [*cuts, self.duration]))

    def select_at(self, position: int, *, toggle: bool = False, extend: bool = False) -> None:
        self.selected_cut = None
        self.position = max(0, min(position, self.duration))
        index = bisect_right(self.cuts, self.position, hi=bisect_left(self.cuts, self.duration))
        if extend:
            first, last = sorted((self.selected, index))
            self.selected_segments = set(range(first, last + 1))
        elif toggle:
            self.selected_segments.symmetric_difference_update({index})
            self.selected = index
        else:
            self.selected_segments = {index}
            self.selected = index

    def select_cut(self, position: int) -> bool:
        if position >= self.duration or position not in self.cuts:
            return False
        self.selected_cut = position
        return True

    def cut_snapshot(self) -> tuple[tuple[int, ...], int | None]:
        return tuple(self.cuts), self.selected_cut

    def record_cut_change(self, previous: tuple[tuple[int, ...], int | None]) -> None:
        if previous[0] != tuple(self.cuts):
            self._cut_history.append(previous)

    def undo_cut_change(self) -> bool:
        if not self._cut_history:
            return False
        cuts, selected_cut = self._cut_history.pop()
        self.cuts = list(cuts)
        self.select_at(self.position)
        if selected_cut is not None:
            self.select_cut(selected_cut)
        return True

    def add_cut(self) -> bool:
        if not 0 < self.position < self.duration or self.position in self.cuts:
            return False
        previous = self.cut_snapshot()
        self.cuts.insert(bisect_right(self.cuts, self.position), self.position)
        self.select_at(self.position)
        self.select_cut(self.position)
        self.record_cut_change(previous)
        return True

    def replace_cuts(self, value: str) -> None:
        cuts = parse_cut_times(value, self.duration) + self.cuts[bisect_left(self.cuts, self.duration):]
        if cuts != self.cuts:
            previous = self.cut_snapshot()
            self.cuts = cuts
            self.select_at(self.position)
            self.record_cut_change(previous)

    def remove_cut(self) -> bool:
        if self.selected_cut is None:
            return False
        previous = self.cut_snapshot()
        self.cuts.remove(self.selected_cut)
        self.select_at(self.position)
        self.record_cut_change(previous)
        return True

    def move_selected_cut(self, position: int, *, record: bool = True) -> bool:
        if self.selected_cut is None:
            return False
        target = max(1, min(position, self.duration - 1))
        if target in self.cuts:
            return False
        previous = self.cut_snapshot() if record else None
        self.cuts.remove(self.selected_cut)
        self.cuts.insert(bisect_right(self.cuts, target), target)
        self.selected_cut = target
        if previous is not None:
            self.record_cut_change(previous)
        return True

    def ranges(self, selected_only: bool) -> list[tuple[float, float | None]]:
        segments = self.segments
        if selected_only:
            segments = [segments[index] for index in sorted(self.selected_segments)]
        return [(start / 1000, None if end == self.duration else end / 1000)
                for start, end in segments]


def youtube_waveform_samples(clip: Clip, ffmpeg: str, runtime: tuple[str, str, str]) -> array:
    with TemporaryDirectory(prefix="youtube-waveform-") as directory:
        source = download_youtube_audio(clip.youtube.video_id, runtime, Path(directory))
        return waveform_samples(source, ffmpeg)


def waveform(clip: Clip, ffmpeg: str, bins: int = 1200, *, source: Path | None = None) -> list[float]:
    return waveform_peaks(waveform_samples(source or clip.path, ffmpeg), clip.duration, bins)


def waveform_samples(source: Path, ffmpeg: str) -> array:
    """Return peak levels for equal time bins on the first audio track."""
    sample_rate = 1000
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-i", str(source), "-map", "0:a:0",
         "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "pipe:1"],
        capture_output=True, check=True, creationflags=NO_CONSOLE,
    )
    samples = array("h", result.stdout)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def waveform_peaks(samples: array, duration_ms: int, bins: int) -> list[float]:
    sample_count = duration_ms
    count = min(bins, max(1, sample_count))
    peaks = []
    for index in range(count):
        bucket = samples[index * sample_count // count:(index + 1) * sample_count // count]
        peaks.append(max(abs(min(bucket)), abs(max(bucket))) if bucket else 0)
    maximum = max(peaks) or 1
    return [peak / maximum for peak in peaks]
