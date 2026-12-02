import json
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yt_dlp
from gooey import Gooey, GooeyParser


def is_playlist(url):
    return "/playlist?list=" in url


def is_channel(url):
    return "/videos" in url or "@" in url


@lru_cache
def get_ranges(indexes):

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


def in_indexes(idx, indexes):

    ranges = get_ranges(indexes)
    if not ranges:
        return True

    for r in ranges:
        if idx in r:
            return True
    return False


@lru_cache
def get_video_info(url):
    with yt_dlp.YoutubeDL({'noplaylist': True, 'ignore_no_formats_error': True}) as ydl:
        return ydl.extract_info(url, download=False)


def get_collection_info(url):
    with yt_dlp.YoutubeDL({'extract_flat': True}) as ydl:
        return ydl.extract_info(url, download=False, process=False)


def get_title(url):
    title = get_video_info(url)['title']
    for char in '<>:"/\\|?*':
        title = title.replace(char, " ")
    return title


def download_options(url, path):
    title = get_title(url).replace('%', '%%')
    directory = str(path).replace('%', '%%')
    return {
        'outtmpl': str(Path(directory) / f'{title}.%(ext)s'),
        'noplaylist': True,
    }


def download_video(url, path):
    options = {
        **download_options(url, path),
        'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best',
        'merge_output_format': 'mp4',
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([url])
    except yt_dlp.utils.DownloadError as error:
        if 'ffmpeg' not in str(error).lower():
            raise
        print("FFmpeg недоступний. Завантажую відео з готовою аудіодоріжкою.")
        with yt_dlp.YoutubeDL({**options, 'format': 'best'}) as ydl:
            ydl.download([url])


def download_audio(url, path):
    options = download_options(url, path)
    try:
        with yt_dlp.YoutubeDL({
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
        with yt_dlp.YoutubeDL({**options, 'format': 'bestaudio[ext=m4a]'}) as ydl:
            info = ydl.extract_info(url, download=True)
            return ydl.prepare_filename(info)


def download_info(url, path):
    info = get_video_info(url)
    filename = Path(path) / f'{get_title(url)}.txt'
    filename.write_bytes(f"{get_title(url)}\n\n{info.get('description') or ''}".encode('utf-8'))


def get_transcript(url, path, language='uk'):
    info = get_video_info(url)
    filename = Path(path) / f'{get_title(url)}__transcript.txt'
    try:
        captions = info.get('subtitles') or {}
        automatic = info.get('automatic_captions') or {}
        tracks = [
            *captions.get(language, ()),
            *automatic.get(f'{language}-orig', ()),
            *automatic.get(language, ()),
        ]
        track = next((
            item for item in tracks
            if item.get('ext') == 'json3' and item.get('url') and 'tlang' not in parse_qs(urlsplit(item.get('url')).query)
        ), None)
        if track is None or track.get('url') is None:
            raise ValueError(f'Субтитри мовою {language} недоступні')
        with yt_dlp.YoutubeDL() as ydl:
            with ydl.urlopen(yt_dlp.networking.Request(
                track.get('url'), headers=track.get('http_headers'),
            )) as response:
                events = json.load(response)['events']
        lines = [''.join(segment['utf8'] for segment in event.get('segs', ())) for event in events]
        text = ''.join(f'{line}\n' for line in lines if line.strip())
    except (yt_dlp.networking.exceptions.RequestError, ValueError, KeyError) as error:
        print(f'Не зміг вивантажити субтитри для: {get_title(url)}')
        print(f"Error {type(error).__name__}: {error}")
        text = ''
    filename.write_text(text, encoding='utf-8')


def download_thumbnail(url, path):
    options = download_options(url, path)
    with yt_dlp.YoutubeDL({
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


def process_list(url, args):

    info = get_collection_info(url)
    urls = [entry['url'] for entry in info['entries']]

    print(f"Розраховані індекси: '{args.indexes}' {get_ranges(args.indexes)}")
    print(f"Завантаження {len(urls)} відео з плейліста: '{info['title']}' \nдо папки: {args.download_dir}")

    for idx, url in enumerate(urls, start=1):
        time.sleep(5)
        if in_indexes(idx, args.indexes):
            print(f"{idx}: '{get_title(url)}")
            process_video(url, args)


def process_all_channel_videos(url, args):

    info = get_collection_info(url)

    urls = [
        f'https://www.youtube.com/watch?v={entry["id"]}'
        for entry in info['entries']
    ]

    print(f"Розраховані індекси: '{args.indexes}' {get_ranges(args.indexes)}")
    print(f"Завантаження {len(urls)} відео з Каналу: '{info.get('channel') or info['title']}' \nдо папки: {args.download_dir}")

    for idx, url in enumerate(urls, start=1):
        if in_indexes(idx, args.indexes):
            print(f"{idx}: '{get_title(url)}")
            process_video(url, args)


def process_video(url, args):

    if args.video:
        download_video(url, args.download_dir)
    if args.audio:
        download_audio(url, args.download_dir)
    if args.thumbnail:
        download_thumbnail(url, args.download_dir)
    if args.description:
        download_info(url, args.download_dir)
    if args.transcript:
        get_transcript(url, args.download_dir, args.transcript)


@Gooey(program_name="Youtube Downloader v1.4.0",
       default_size=(500, 600),
       clear_before_run=True)
def main():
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
    group.add_argument("--transcript", type=str, default=None,  widget="Dropdown",
                       choices=[None, "uk", "en", "pl", "de", "es", "fr", "it"],
                       help="Save Transcript")
    group.add_argument("--indexes",
                       action="store",
                       help="Specify items indexes (for list and chanel download): 1,2,5-12")

    args = parser.parse_args()

    if is_playlist(args.url):
        process_list(args.url, args)
    elif is_channel(args.url):
        url = args.url.removesuffix("/videos") + "/videos"
        process_all_channel_videos(url, args)
    else:
        print(f"Завантаження: '{get_title(args.url)}' \nдо папки: {args.download_dir}")
        process_video(args.url, args)

    print("Завантаження завершено")


main()
