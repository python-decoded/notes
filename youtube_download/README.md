## Збірка для Windows

Виконайте команди в PowerShell із папки `youtube_download`.

```powershell
python -m pip install -r requirements.txt
python -m PyInstaller --onedir --noconsole --python-option "X utf8=1" --collect-data yt_dlp_ejs --name youtube_download-v1.4.0-portable .\youtube_download.py
```

PyInstaller створює папку `dist\youtube_download-v1.4.0-portable`. Щоб поширити збірку, запакуйте всю папку:

```powershell
Compress-Archive -Path .\dist\youtube_download-v1.4.0-portable -DestinationPath .\dist\youtube_download-v1.4.0-portable.zip -Force
```

Розпакуйте весь ZIP і запустіть `youtube_download-v1.4.0-portable.exe`. Папка `_internal` має бути поруч із `.exe`.

У збірці використовується перевірена версія `yt-dlp 2026.11.23` зі скриптами `yt-dlp-ejs`. Для роботи встановіть Deno та FFmpeg і перевірте, що обидві програми доступні в `PATH`.

## Завантаження відео
Відео, аудіо, обкладинки, метадані та субтитри завантажуються через `yt-dlp`.
Для об’єднання відео й аудіо, конвертації у MP3 та конвертації обкладинок у JPG потрібен FFmpeg.
Для JavaScript-перевірок YouTube встановіть Deno і додайте його до PATH.

## Встановлення кодеку 'ffmpeg'
- Для Windows достатньо відкрити термінал з правами адміністратора і виконати комаду
```shell
choco install ffmpeg
```


## Встановлення Deno

`yt-dlp` використовує Deno для виконання JavaScript-перевірок YouTube.
У Windows встановіть Deno через CMD або PowerShell.

```powershell
winget install --id DenoLand.Deno --exact
```

Відкрийте нове вікно термінала та перевірте, що Deno доступний у `PATH`.

```powershell
deno --version
```

Якщо команда показує версію, перезапустіть YouTube Downloader. Перезбирати `.exe` не потрібно.

## Типи підтримуваних урл
Застосунок підтримує завантаження одного відео, плейліста, усіх відео з каналу.

Приклади очікуваного формату урл:

Відео:
https://www.youtube.com/watch?v=tge4ojz5w1w
Плейліст:
https://www.youtube.com/playlist?list=PLAMUEkIlR-Va7SZL-DeGRWYepYZa6rehF
Канал:
https://www.youtube.com/@python_decoded/videos
https://www.youtube.com/@python_decoded
