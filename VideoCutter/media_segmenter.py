import argparse
import json
import math
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

SegmentRanges = list[tuple[float, float | None]]

DEFAULT_VIDEO_FORMAT = "mp4"
DEFAULT_AUDIO_FORMAT = "mp3"
VIDEO_FORMATS = {
    "mp4": ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart"),
    "mkv": ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"),
    "webm": ("-c:v", "libvpx-vp9", "-c:a", "libopus"),
}
AUDIO_FORMATS = {
    "mp3": ("-c:a", "libmp3lame", "-b:a", "192k"),
    "m4a": ("-c:a", "aac", "-b:a", "192k"),
    "wav": ("-c:a", "pcm_s16le"),
    "flac": ("-c:a", "flac"),
}

NO_CONSOLE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def probe_media(source: Path, ffprobe: str) -> dict:
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(source)],
        check=True, capture_output=True, encoding="utf-8", errors="replace",
        creationflags=NO_CONSOLE,
    )
    return json.loads(probe.stdout)


class MediaSegmenter:
    """Split local media files with FFmpeg and FFprobe."""

    HELP = (
        "Single video only. Leave blank for the full file. "
        "0:35 splits into 2 parts; 0:35 1:44 splits into 3 parts; "
        "0:35-0:55 1:35-2:55 saves only those 2 ranges. "
        "0:10-0:20-0:30 saves 0:10-0:20 and 0:20-0:30."
    )


    @staticmethod
    def _parse_time(value: str) -> int:
        parts = value.split(":")
        if (len(parts) not in (2, 3) or
                not all(part.isascii() and part.isdecimal() for part in parts)):
            raise ValueError(f"Invalid timecode: {value}. Use M:SS or H:MM:SS.")
        numbers = [int(part) for part in parts]
        if any(number >= 60 for number in numbers[1:]):
            raise ValueError(f"Invalid timecode: {value}.")
        return sum(number * 60 ** index for index, number in enumerate(reversed(numbers)))


    @classmethod
    def parse(cls, value: str) -> SegmentRanges:
        tokens = value.split()
        if not tokens:
            return []
        if all("-" in token for token in tokens):
            ranges = []
            for token in tokens:
                bounds = [cls._parse_time(value) for value in token.split("-")]
                for start, end in zip(bounds, bounds[1:]):
                    if start >= end:
                        raise ValueError(f"Range timecodes must be in increasing order: {token}.")
                    if (start, end) not in ranges:
                        ranges.append((start, end))
            return ranges
        if any("-" in token for token in tokens):
            raise ValueError("Use either split points or ranges.")
        cuts = sorted(set(map(cls._parse_time, tokens)))
        if cuts[0] == 0:
            raise ValueError("Split points must be after 0:00. A range can start at 0:00.")
        return list(zip([0, *cuts], [*cuts, None]))


    @staticmethod
    def _time_label(seconds: float) -> str:
        whole_seconds, milliseconds = divmod(round(seconds * 1000), 1000)
        minutes, seconds = divmod(whole_seconds, 60)
        fraction = f".{milliseconds:03d}" if milliseconds else ""
        return f"{minutes:02d}.{seconds:02d}{fraction}"


    @classmethod
    def split(cls, source: Path, directory: Path, title: str, is_video: bool | None,
              segments: SegmentRanges, *, output_format: str | None = None,
              binaries: tuple[str, str] | None = None,
              timeline_offset: float = 0, encode_timeout: float | None = None) -> list[Path]:
        if output_format is not None and output_format not in (VIDEO_FORMATS | AUDIO_FORMATS):
            raise ValueError(f"Unsupported output format: {output_format}")
        ffmpeg, ffprobe = binaries or (shutil.which("ffmpeg"), shutil.which("ffprobe"))
        if not ffmpeg or not ffprobe:
            raise ValueError("Segments requires FFmpeg and FFprobe in PATH.")

        saved = []
        with TemporaryDirectory(prefix=".segments-", dir=directory) as scratch:
            work = Path(scratch)
            metadata = probe_media(source, ffprobe)
            duration = float(metadata.get("format", {}).get("duration", "nan"))
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("Could not determine the media duration.")
            streams = metadata.get("streams", [])
            has_video = any(stream.get("codec_type") == "video"
                            and not stream.get("disposition", {}).get("attached_pic")
                            for stream in streams)
            has_audio = any(stream.get("codec_type") == "audio" for stream in streams)
            if is_video is None:
                is_video = has_video
            if output_format is None:
                output_format = DEFAULT_VIDEO_FORMAT if is_video else DEFAULT_AUDIO_FORMAT
            if output_format in VIDEO_FORMATS:
                if not has_video:
                    raise ValueError(f"Output format {output_format} requires a video stream.")
                encoding = ("-map", "0:V:0", "-map", "0:a:0?", *VIDEO_FORMATS[output_format])
            else:
                if not has_audio:
                    raise ValueError(f"Output format {output_format} requires an audio stream.")
                encoding = ("-map", "0:a:0", *AUDIO_FORMATS[output_format])
            actual_ranges = []
            for start, end in segments:
                if (not math.isfinite(start) or start < 0 or start >= duration or
                        (end is not None and
                         (not math.isfinite(end) or not start < end <= math.ceil(duration)))):
                    raise ValueError(f"Segment {start}-{end} exceeds the media duration.")
                actual_ranges.append((start, duration if end is None else min(end, duration)))

            for index, ((start, end), (requested_start, requested_end)) in enumerate(zip(actual_ranges, segments)):
                legacy_range = isinstance(requested_start, int) and (
                    requested_end is None or isinstance(requested_end, int)
                )
                label_end = max(start + 1, round(end)) if legacy_range else end
                label = f"{cls._time_label(start + timeline_offset)}-{cls._time_label(label_end + timeline_offset)}"
                output = directory / f"{title} ({label}).{output_format}"
                if output.exists():
                    print(f"Already exists: {output.name}")
                    continue
                partial = work / f"segment-{index}.{output_format}"
                subprocess.run(
                    [ffmpeg, "-nostdin", "-v", "error", "-ss", str(start),
                     "-i", str(source), "-t", str(end - start), *encoding, str(partial)],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    encoding="utf-8", errors="replace", creationflags=NO_CONSOLE,
                    timeout=encode_timeout,
                )
                try:
                    with output.open("xb") as destination, partial.open("rb") as completed:
                        try:
                            shutil.copyfileobj(completed, destination)
                        except OSError:
                            destination.close()
                            output.unlink()
                            raise
                except FileExistsError:
                    print(f"Already exists: {output.name}")
                else:
                    saved.append(output)
                    print(f"Saved: {output.name}")
        return saved


def main() -> None:
    parser = argparse.ArgumentParser(description="Split a local video or audio file.")
    parser.add_argument("source", type=Path, help="Path to the input file.")
    parser.add_argument("segments", nargs="+",
                        help="Split points (0:35 1:44), ranges (0:35-0:55), or chains (0:10-0:20-0:30).")
    parser.add_argument("-o", "--output-dir", type=Path, help="Output folder. Defaults to the input file's folder.")
    parser.add_argument("-f", "--format", choices=sorted(VIDEO_FORMATS | AUDIO_FORMATS), type=str.lower,
                        help=f"Output format. Defaults to {DEFAULT_VIDEO_FORMAT} for video or {DEFAULT_AUDIO_FORMAT} for audio.")
    args = parser.parse_args()

    try:
        source = args.source.resolve(strict=True)
        if not source.is_file():
            raise ValueError(f"Input must be a file: {source}")
        segments = MediaSegmenter.parse(" ".join(args.segments))
        if not segments:
            raise ValueError("Enter at least one split point or range.")
        directory = args.output_dir or source.parent
        directory.mkdir(parents=True, exist_ok=True)
        MediaSegmenter.split(source, directory, source.stem, None, segments, output_format=args.format)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None)
        parser.exit(1, f"Error: {detail.strip() if detail else error}\n")


if __name__ == "__main__":
    main()
