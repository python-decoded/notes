import json
from subprocess import CalledProcessError
import time
from tempfile import TemporaryDirectory
from argparse import Namespace
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import yt_dlp
from gooey import Gooey, GooeyParser
from pydantic import BaseModel

from media_segmenter import MediaSegmenter, SegmentRanges


class SubtitleTrack(BaseModel):
    ext: str | None = None
    url: str | None = None
    http_headers: dict[str, str] | None = None


class VideoInfo(BaseModel):
    title: str
    description: str | None = None
    subtitles: dict[str, list[SubtitleTrack]] | None = None
    automatic_captions: dict[str, list[SubtitleTrack]] | None = None


class CollectionEntry(BaseModel):
    id: str
    url: str


class CollectionInfo(BaseModel):
    title: str
    channel: str | None = None
    entries: list[CollectionEntry]


def create_ydl(options: Mapping[str, Any] | None = None) -> yt_dlp.YoutubeDL:
    return yt_dlp.YoutubeDL(dict(options) if options is not None else {})


def is_playlist(url: str) -> bool:
    return "/playlist?list=" in url


def is_channel(url: str) -> bool:
    return "/videos" in url or "@" in url


@lru_cache
def get_ranges(indexes: str | None) -> list[range]:

    if not indexes or not indexes.strip():
        return []

    groups = indexes.replace(" ", "").split(",")
    ranges = []

    for g in groups:
        if "-" in g:
            start, end = g.split("-")
            ranges.append(range(int(start), int(end) + 1))
        else:
            ranges.append(range(int(g), int(g) + 1))
    return ranges


def in_indexes(idx: int, indexes: str | None) -> bool:

    ranges = get_ranges(indexes)
    if not ranges:
        return True

    for r in ranges:
        if idx in r:
            return True
    return False


@lru_cache
def get_video_info(url: str) -> VideoInfo:
    with create_ydl({'noplaylist': True, 'ignore_no_formats_error': True}) as ydl:
        return VideoInfo.model_validate(ydl.extract_info(url, download=False))


def get_collection_info(url: str) -> CollectionInfo:
    with create_ydl({'extract_flat': True}) as ydl:
        return CollectionInfo.model_validate(ydl.extract_info(url, download=False, process=False))


def get_title(url: str) -> str:
    title = get_video_info(url).title
    for char in '<>:"/\\|?*':
        title = title.replace(char, " ")
    return title


def download_options(url: str, path: str | Path) -> dict[str, str | bool]:
    title = get_title(url).replace('%', '%%')
    directory = str(path).replace('%', '%%')
    return {
        'outtmpl': str(Path(directory) / f'{title}.%(ext)s'),
        'noplaylist': True,
    }


def download_video(url: str, path: str | Path) -> None:
    options = {
        **download_options(url, path),
        'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best',
        'merge_output_format': 'mp4',
    }
    try:
        with create_ydl(options) as ydl:
            ydl.download([url])
    except yt_dlp.utils.DownloadError as error:
        if 'http error 403' in str(error).lower():
            print("YouTube повернув 403. Пробую завантажити MP4 із готовою аудіодоріжкою.")
            with create_ydl({**options, 'format': 'best[ext=mp4]'}) as ydl:
                ydl.download([url])
            return
        if 'ffmpeg' not in str(error).lower():
            raise
        print("FFmpeg недоступний. Завантажую відео з готовою аудіодоріжкою.")
        with create_ydl({**options, 'format': 'best'}) as ydl:
            ydl.download([url])


def download_audio(url: str, path: str | Path) -> str:
    options = download_options(url, path)
    try:
        with create_ydl({
            **options,
            'format': 'bestaudio/best',
            'postprocessors': [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': '192',
            }],
        }) as ydl:
            ydl.download([url])
        return str(Path(path) / f'{get_title(url)}.mp3')
    except yt_dlp.utils.DownloadError as error:
        if 'ffmpeg' not in str(error).lower() and 'ffprobe' not in str(error).lower():
            raise
        print("Конвертація в MP3 не вдалася. Завантажую аудіо у форматі M4A.")
        with create_ydl({**options, 'format': 'bestaudio[ext=m4a]'}) as ydl:
            info = ydl.extract_info(url, download=True)
            return ydl.prepare_filename(info)


def download_info(url: str, path: str | Path) -> None:
    info = get_video_info(url)
    filename = Path(path) / f'{get_title(url)}.txt'
    filename.write_bytes(f"{get_title(url)}\n\n{info.description or ''}".encode('utf-8'))


def get_transcript(url: str, path: str | Path, language: str = 'uk') -> None:
    info = get_video_info(url)
    filename = Path(path) / f'{get_title(url)}__transcript.txt'
    try:
        captions = info.subtitles or {}
        automatic = info.automatic_captions or {}
        tracks = [
            *captions.get(language, ()),
            *automatic.get(f'{language}-orig', ()),
            *automatic.get(language, ()),
        ]
        track = next((
            item for item in tracks
            if item.ext == 'json3' and item.url and 'tlang' not in parse_qs(urlsplit(item.url).query)
        ), None)
        if track is None or track.url is None:
            raise ValueError(f'Субтитри мовою {language} недоступні')
        with create_ydl() as ydl:
            with ydl.urlopen(yt_dlp.networking.Request(
                track.url, headers=track.http_headers,
            )) as response:
                events = json.load(response)['events']
        lines = [''.join(segment['utf8'] for segment in event.get('segs', ())) for event in events]
        text = ''.join(f'{line}\n' for line in lines if line.strip())
    except (yt_dlp.networking.exceptions.RequestError, ValueError, KeyError) as error:
        print(f'Не зміг вивантажити субтитри для: {get_title(url)}')
        print(f"Error {type(error).__name__}: {error}")
        text = ''
    filename.write_text(text, encoding='utf-8')


def download_thumbnail(url: str, path: str | Path) -> None:
    options = download_options(url, path)
    with create_ydl({
        **options,
        'skip_download': True,
        'writethumbnail': True,
        'postprocessors': [{
            'key': 'FFmpegThumbnailsConvertor',
            'format': 'jpg',
            'when': 'before_dl',
        }],
    }) as ydl:
        ydl.download([url])

    try:
        with (Path(path) / f'{get_title(url)}.txt').open('x', encoding='utf-8') as file:
            file.write(url)
    except FileExistsError:
        pass


def process_list(url: str, args: Namespace) -> None:

    info = get_collection_info(url)
    urls = [entry.url for entry in info.entries]

    print(f"Розраховані індекси: '{args.indexes}' {get_ranges(args.indexes)}")
    print(f"Завантаження {len(urls)} відео з плейліста: '{info.title}' \nдо папки: {args.download_dir}")

    for idx, url in enumerate(urls, start=1):
        time.sleep(5)
        if in_indexes(idx, args.indexes):
            print(f"{idx}: {url}")
            process_video(url, args)


def process_all_channel_videos(url: str, args: Namespace) -> None:

    info = get_collection_info(url)

    urls = [
        f"https://www.youtube.com/watch?v={entry.id}"
        for entry in info.entries
    ]

    print(f"Розраховані індекси: '{args.indexes}' {get_ranges(args.indexes)}")
    print(f"Завантаження {len(urls)} відео з Каналу: '{info.channel or info.title}' \nдо папки: {args.download_dir}")

    for idx, url in enumerate(urls, start=1):
        if in_indexes(idx, args.indexes):
            print(f"{idx}: {url}")
            process_video(url, args)


def download_segmented_media(url: str, path: str | Path, is_video: bool,
                             segments: SegmentRanges) -> None:
    directory = Path(path)
    title = get_title(url)
    with TemporaryDirectory(prefix=".segments-", dir=directory) as scratch:
        work = Path(scratch)
        if is_video:
            download_video(url, work)
            source = next((item for item in work.iterdir() if item.is_file()
                           and item.stem == title and item.suffix != ".part"), None)
            if source is None:
                raise ValueError("Could not locate the downloaded video.")
        else:
            source = Path(download_audio(url, work))

        MediaSegmenter.split(source, directory, title, is_video, segments)


def process_video(url: str, args: Namespace,
                  segments: SegmentRanges | None = None) -> None:
    actions = (
        (args.video, "відео",
         download_segmented_media if segments else download_video,
         (True, segments) if segments else ()),
        (args.audio, "аудіо",
         download_segmented_media if segments else download_audio,
         (False, segments) if segments else ()),
        (args.thumbnail, "обкладинку", download_thumbnail, ()),
        (args.description, "опис", download_info, ()),
        (args.transcript and args.transcript != "None", "транскрипт",
         get_transcript, (args.transcript,)),
    )
    for enabled, label, download, extra_args in actions:
        if not enabled:
            continue
        try:
            download(url, args.download_dir, *extra_args)
        except (yt_dlp.utils.DownloadError, ValueError, OSError, CalledProcessError) as error:
            print(f"Не вдалося завантажити {label} для {url}: {error}")


@Gooey(program_name="Youtube Downloader v1.4.0",
       default_size=(500, 600),
       clear_before_run=True)
def main() -> None:
    parser = GooeyParser()
    parser.add_argument("url", action="store", help="Url of video, playlist or channel.", metavar="Url")
    parser.add_argument("download_dir", widget="DirChooser",
                        action="store", help="Where to save video",
                        metavar="Select Path")
    # Radio Buttons
    group = parser.add_argument_group("Format")
    group.add_argument("--video", action="store_true", help="Save as Video")
    group.add_argument("--audio", action="store_true", help="Save as Audio")
    group.add_argument("--thumbnail", action="store_true", help="Save Thumbnail")
    group.add_argument("--description", action="store_true", help="Save Description")
    group.add_argument("--transcript", default="None", widget="Dropdown",
                       choices=["None", "uk", "en", "pl", "de", "es", "fr", "it"],
                       help="Save Transcript")
    group.add_argument("--segments", default="", metavar="Segments", help=MediaSegmenter.HELP)
    group.add_argument("--indexes",
                       action="store",
                       help="Specify items indexes (for list and chanel download): 1,2,5-12")

    args = parser.parse_args()

    try:
        if is_playlist(args.url):
            process_list(args.url, args)
        elif is_channel(args.url):
            url = args.url.removesuffix("/videos") + "/videos"
            process_all_channel_videos(url, args)
        else:
            try:
                segments = MediaSegmenter.parse(args.segments) if args.video or args.audio else []
            except ValueError as error:
                print(f"Segments: {error}")
                return
            process_video(args.url, args, segments)
    except yt_dlp.utils.DownloadError as error:
        print(f"Не вдалося отримати список відео для {args.url}: {error}")
        return

    print("Обробку завершено")



main()
