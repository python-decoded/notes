## Version 1.5.0

- Add a `Segments` field for splitting downloads from a single video into MP4 or MP3 clips. Leave the field blank to download the full file.
- Accept split points (`0:35 1:44`), explicit ranges (`0:35-0:55 1:35-2:55`), and chains of adjacent ranges (`0:10-0:20-0:30`). Include the time range in each clip's filename, for example `Title (00.10-00.20).mp3`.
- Add a standalone CLI in `media_segmenter.py` for splitting local media with FFmpeg and FFprobe. Clips are saved next to the source by default. Use `--output-dir` to choose another folder.

## Version 1.4.0

- Use `yt-dlp` for video, audio, thumbnails, descriptions, subtitles, and playlist and channel listings.
- Remove the `pytubefix` and `youtube-transcript-api` dependencies. Use `yt-dlp[default]` for YouTube JavaScript challenge support with Deno.
- Use FFmpeg to convert thumbnails to JPG.
- Centralize `YoutubeDL` initialization and add function type hints and Pydantic models for video, subtitle, and collection metadata.

## Version 1.3.0
- Supports download subtitles
- Extend url formats for channel
- Fix processing of empty indexes field

## Version 1.2.0
- Supports download of videos from playlist (all or specified by indexes).
- Supports download of all videos from chanel (all or specified by indexes).

Bugfix:
- Fix failure to create file due to spec symbols to appear in file name.


## Version 1.1.0
- Improved quality of downloaded video using 'yt_dlp'.
- Download and conversion of audio to mp3 using 'yt_dlp' by default.


## Version 1.0.0
- Download video, thumbnail, description, audio using 'pytubefix'.
