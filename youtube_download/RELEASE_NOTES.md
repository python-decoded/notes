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
