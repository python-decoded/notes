"""Download an individual YouTube video as local editing media."""
from dataclasses import dataclass
from importlib.util import find_spec
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryFile
from threading import Event
from urllib.parse import parse_qs, urlsplit

from .media_segmenter import NO_CONSOLE

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
MINIMUM_JS_VERSIONS = {"deno": (2, 3, 0), "node": (22, 0, 0)}


def youtube_packages_installed() -> bool:
    return all(find_spec(package) is not None for package in ("yt_dlp", "yt_dlp_ejs"))


def find_youtube_runtime() -> tuple[str, str, str] | None:
    for name, minimum in MINIMUM_JS_VERSIONS.items():
        executable = shutil.which(name)
        if not executable:
            continue
        try:
            result = subprocess.run(
                [executable, "--version"], check=True, capture_output=True,
                text=True, timeout=3, creationflags=NO_CONSOLE,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        match = re.match(r"(?:deno\s+|v)?(\d+)\.(\d+)\.(\d+)", result.stdout.strip())
        if match and tuple(map(int, match.groups())) >= minimum:
            return name, executable, match.group(0).removeprefix("deno ").removeprefix("v")
    return None


def youtube_video_id(value: str) -> str:
    value = value.strip()
    if VIDEO_ID.fullmatch(value):
        return value

    url = urlsplit(value)
    parts = url.path.strip("/").split("/")
    candidate = ""
    if url.scheme in {"http", "https"}:
        if url.hostname in {"youtu.be", "www.youtu.be"} and len(parts) == 1:
            candidate = parts[0]
        elif url.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
            if parts == ["watch"]:
                candidate = parse_qs(url.query).get("v", [""])[0]
            elif len(parts) == 2 and parts[0] in {"shorts", "live", "embed"}:
                candidate = parts[1]
    if not VIDEO_ID.fullmatch(candidate):
        raise ValueError("Вставте посилання на окреме відео YouTube або його ID з 11 символів.")
    return candidate


def youtube_command(runtime: tuple[str, str, str]) -> list[str]:
    if not youtube_packages_installed():
        raise ValueError("Компоненти імпорту YouTube недоступні. Перевірте розділ «Залежності».")
    name, executable, _ = runtime
    launcher = ["--run-yt-dlp"] if getattr(sys, "frozen", False) else ["-m", "yt_dlp"]
    return [
        sys.executable, *launcher, "--ignore-config", "--no-playlist",
        "--encoding", "utf-8", "--no-progress",
        "--no-js-runtimes", "--js-runtimes", f"{name}:{executable}",
    ]


def youtube_folder() -> Path:
    downloads = Path.home() / "Downloads"
    return (downloads if downloads.is_dir() else Path.home()) / "VideoCutter"


@dataclass
class YoutubePreview:
    video_id: str
    title: str
    resource: str
    headers: dict[str, str]
    duration_ms: int
    width: int
    height: int
    format_id: str = ""
    video_codec: str = ""

    def stream_usable(self) -> bool:
        if not self.resource:
            return False
        expires = parse_qs(urlsplit(self.resource).query).get("expire", [""])[0]
        return not expires.isdecimal() or int(expires) > time.time() + 30

def preview_youtube(video_id: str, runtime: tuple[str, str, str], *, avoid_format: str = "") -> YoutubePreview:
    video_id = youtube_video_id(video_id)
    selector = "b[ext=mp4][height<=480]/b[ext=mp4]/b"
    if re.fullmatch(r"[a-zA-Z0-9_-]+", avoid_format):
        selector = f"b[format_id!={avoid_format}][height<=480]/b[format_id!={avoid_format}]/{selector}"
    result = subprocess.run(
        [*youtube_command(runtime), "--skip-download", "--dump-single-json",
         "--format", selector,
         f"https://www.youtube.com/watch?v={video_id}"],
        check=True, capture_output=True, encoding="utf-8", errors="replace",
        timeout=90, creationflags=NO_CONSOLE,
    )
    info = json.loads(result.stdout)
    resource = info.get("url", "")
    duration = round((info.get("duration") or 0) * 1000)
    if not resource.startswith(("https://", "http://")) or duration <= 0 or info.get("is_live"):
        raise ValueError("Для цього відео немає доступного потоку з відомою тривалістю.")
    return YoutubePreview(
        video_id, info.get("title") or video_id, resource, info.get("http_headers") or {},
        duration, info.get("width") or 0, info.get("height") or 0,
        info.get("format_id") or "",
        info.get("vcodec") or "",
    )


def download_youtube_section(
    video_id: str, ffmpeg: str, runtime: tuple[str, str, str],
    folder: Path, start: float, end: float, *, audio_only: bool = False,
) -> Path:
    if not 0 <= start < end:
        raise ValueError("Некоректні межі фрагмента YouTube.")
    return download_youtube_media(video_id, runtime, folder, [
        "--ffmpeg-location", str(Path(ffmpeg).parent),
        "--output", f"section-{start:.3f}-{end:.3f}.%(ext)s",
        "--format", "bestaudio" if audio_only else "bv[vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4]/bv+ba/b",
        "--downloader-args", "ffmpeg_i:-rw_timeout 15000000",
        "--download-sections", f"*{start:.3f}-{end:.3f}",
        "--force-keyframes-at-cuts",
    ] + ([] if audio_only else ["--merge-output-format", "mp4"]),
        timeout=max(90, 30 + 2 * (end - start)))


def download_youtube_audio(video_id: str, runtime: tuple[str, str, str], folder: Path) -> Path:
    return download_youtube_media(video_id, runtime, folder, [
        "--format", "worstaudio", "--output", "waveform-audio.%(ext)s",
    ])


def download_youtube_media(
    video_id: str, runtime: tuple[str, str, str], folder: Path, options: list[str],
    *, timeout: float = 300, cancel: Event | None = None,
) -> Path:
    command = [
        *youtube_command(runtime), "--print", "after_move:filepath", "--paths", str(folder),
        "--socket-timeout", "15", "--retries", "2", "--fragment-retries", "2",
        *options, f"https://www.youtube.com/watch?v={youtube_video_id(video_id)}",
    ]
    # On Windows FFmpeg may inherit yt-dlp's output handles. Files let a
    # timed-out parent return without waiting for those handles to close.
    with TemporaryFile() as output, TemporaryFile() as errors:
        try:
            process_options = dict(stdout=output, stderr=errors, stdin=subprocess.DEVNULL,
                                   creationflags=NO_CONSOLE)
            if cancel is None:
                returncode = subprocess.run(command, timeout=timeout, **process_options).returncode
            else:
                deadline = time.monotonic() + timeout
                with subprocess.Popen(command, **process_options) as process:
                    try:
                        while (returncode := process.poll()) is None:
                            if cancel.wait(0.1):
                                raise InterruptedError("Завантаження скасовано.")
                            if time.monotonic() >= deadline:
                                raise subprocess.TimeoutExpired(command, timeout)
                    finally:
                        if process.poll() is None:
                            process.kill()
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"YouTube не завершив завантаження за {timeout:.0f} с.") from error
        if returncode:
            errors.seek(0)
            raise subprocess.CalledProcessError(
                returncode, command, stderr=errors.read().decode("utf-8", "replace"),
            )
        output.seek(0)
        paths = output.read().decode("utf-8", "replace").strip().splitlines()
    if paths:
        path = Path(paths[-1]).resolve()
        if path.parent == folder.resolve() and path.is_file():
            return path
    raise ValueError("Не вдалося знайти завантажений файл.")
