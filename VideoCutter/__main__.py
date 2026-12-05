"""Desktop media cutter entry point."""
import asyncio
from contextlib import nullcontext
import ctypes
import logging
import os
from pathlib import Path
import platform
import subprocess
import sys
from threading import Event
from tempfile import TemporaryDirectory
import webbrowser

if __name__ == "__main__" and sys.argv[1:2] == ["--run-yt-dlp"]:
    if sys.platform == "win32" and (sys.stdout is None or sys.stderr is None):
        import msvcrt

        # A windowed executable can still inherit redirected handles from its parent.
        get_handle = ctypes.windll.kernel32.GetStdHandle
        get_handle.argtypes = [ctypes.c_ulong]
        get_handle.restype = ctypes.c_void_p
        for stream, handle_id in (("stdout", -11), ("stderr", -12)):
            if getattr(sys, stream) is not None:
                continue
            handle = get_handle(handle_id)
            if handle and handle != ctypes.c_void_p(-1).value:
                fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
                output = os.fdopen(fd, "w", encoding="utf-8", errors="replace", line_buffering=True)
            else:
                output = open(os.devnull, "w", encoding="utf-8")
            setattr(sys, stream, output)
    from yt_dlp import main as yt_dlp_main

    raise SystemExit(yt_dlp_main(sys.argv[2:]))

try:
    import flet as ft
    import flet.canvas as cv
    import flet_video as ftv
except ModuleNotFoundError as error:
    if error.name not in {"flet", "flet_video"}:
        raise
    if getattr(sys, "frozen", False):
        raise SystemExit("VideoCutter is missing bundled components. Reinstall the application.") from error
    raise SystemExit(
        "Install dependencies with: python -m pip install -r VideoCutter/requirements.txt"
    ) from error

if not __package__:
    # Support running __main__.py directly from a copied project folder.
    package_dir = Path(__file__).resolve().parent
    sys.path.insert(0, str(package_dir.parent))
    __package__ = "VideoCutter" if getattr(sys, "frozen", False) else package_dir.name

from .media_segmenter import AUDIO_FORMATS, VIDEO_FORMATS, MediaSegmenter
from .workspace import (
    TOOLS, Clip, find_tools, parse_timecode, timecode, waveform_peaks, waveform_samples, youtube_waveform_samples,
)
from .diagnostics import configure_logging, logger, safe_detail
from .session_state import SessionState, data_folder
from .youtube_source import (
    download_youtube_section, find_youtube_runtime, preview_youtube, youtube_folder,
    youtube_packages_installed, youtube_video_id,
)

APP_NAME = "VideoCutter"
APP_VERSION = "v1.00"

BG = "#15191F"
PANEL = "#1B2028"
SURFACE = "#222933"
LINE = "#303842"
INK = "#EDF0F4"
MUTED = "#A1ACBB"
ACCENT = "#FFB875"
SELECTED = "#443327"
TEAL = "#28414B"
TRACK_LEFT_PADDING = 8
SCROLLBAR_DRAG_STEP_PX = 5
SCROLLBAR_FAR_DRAG_DISTANCE_PX = 32
SCROLLBAR_FAR_DRAG_STEP_PX = 24
TRACK_TOP = 36
TRACK_HEIGHT = 54
TRACK_BOTTOM = TRACK_TOP + TRACK_HEIGHT
TIMELINE_HEIGHT = TRACK_BOTTOM + 12
MAX_ZOOM = 16
PLAYBACK_RATES = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)
BASE_WAVEFORM_BINS = 1200
DOWNLOAD = "https://ffmpeg.org/download.html"


def label(value, *, size=13, color=INK, bold=False, **kwargs):
    return ft.Text(value, size=size, color=color, weight=ft.FontWeight.W_600 if bold else None, **kwargs)


def row(*controls, **kwargs):
    return ft.Row(list(controls), **kwargs)


def column(*controls, **kwargs):
    return ft.Column(list(controls), **kwargs)


def icon_button(icon, tooltip, handler, **kwargs):
    return ft.IconButton(icon=icon, icon_size=17, tooltip=tooltip, on_click=handler, **kwargs)


def cli_error(error):
    detail = getattr(error, "stderr", None)
    if isinstance(detail, bytes):
        detail = detail.decode("utf-8", "replace")
    return (detail.strip() if detail else str(error))[-1200:]


class Editor:
    def __init__(self, page, *, native_drop=False):
        self.page = page
        self.native_drop = native_drop
        self.packaged = native_drop or getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS")
        self.session = SessionState(data_folder())
        self.clips = self.session.load()
        self.clip = None
        self.opening_clip = None
        self.player = None
        self.player_ready = False
        self.checking_stream_error = None
        self.switching_player = False
        self.seeking = False
        self.seek_revision = 0
        self.cut_drag_anchor = None
        self.dragging_cut = False
        self.cut_drag_snapshot = None
        self.playhead_drag_range = None
        self.dragging_playhead = False
        self.playhead_preview_task = None
        self.tools = {}
        self.busy = True
        self.destination = None
        self.zoom = 1
        self.width = 0
        self.timeline_start = 0
        self.timeline_span = 1
        self.timeline_double_tap_event = None

        self.dependency_indicator = ft.Container(
            width=5, height=5, border_radius=3, bgcolor=MUTED, top=6, right=6,
        )
        self.source_list = ft.ListView(expand=True, spacing=4)
        self.project_actions = row(spacing=4, alignment=ft.MainAxisAlignment.END, visible=False)
        self.project_name_dialog = None
        self.missing_file_dialog = None
        self.reported_error_player = None
        self.add_files = ft.TextButton(content="Файл", tooltip="Відкрити локальні файли",
                                      on_click=self.import_files)
        self.add_url = ft.TextButton(content="Юрл", tooltip="Відкрити відео з YouTube",
                                    on_click=self.open_url_dialog)
        self.youtube_runtime = None
        self.youtube_packages_ready = False
        self.source_name = label("Файл не вибрано", bold=True, expand=True, max_lines=1)
        self.video_info = label("", size=11, color=MUTED)
        self.empty_preview = ft.TextButton(content="Вибрати медіафайли", on_click=self.import_files)
        self.preview = ft.Container(expand=True, bgcolor="#0E1116", alignment=ft.Alignment.CENTER,
                                    content=self.empty_preview)
        self.position = label("00:00.000", color=MUTED, size=12, selectable=True)
        self.position_display = ft.GestureDetector(content=self.position, on_double_tap=self.edit_position)
        self.position_input = ft.TextField(
            visible=False, width=106, height=32, text_size=12, content_padding=6,
            on_submit=self.submit_position, on_blur=self.close_position_input,
        )
        self.position_edit_clip = None
        self.duration = label("/ 00:00.000", color=MUTED, size=12)
        self.add = ft.TextButton(
            content="Додати розріз", icon=ft.Icons.CONTENT_CUT, on_click=self.add_cut,
            tooltip="Додати розріз у позиції курсора (C)",
            height=32,
        )
        self.remove = ft.TextButton(
            content="Прибрати розріз", on_click=self.remove_cut,
            tooltip="Видалити вибраний розріз (Delete або Backspace)",
            height=32,
        )
        self.zoom_label = ft.TextButton(
            content="100%", on_click=self.reset_zoom, width=78, height=32,
        )
        self.playback_speed = ft.Dropdown(
            value="1", label="Швидкість", width=118, dense=True, text_size=12,
            options=[
                ft.DropdownOption(key=f"{rate:g}", text=f"{rate:g}".replace(".", ",") + "×")
                for rate in PLAYBACK_RATES
            ],
            on_select=self.change_playback_speed,
        )
        self.scroll_grab_offset = None
        self.timeline_scroll = cv.Canvas(width=float("inf"), height=12)
        self.timeline_scroll_bar = ft.GestureDetector(
            content=self.timeline_scroll, visible=False, drag_interval=16,
            on_tap_up=self.scrollbar_tap,
            on_horizontal_drag_down=self.scrollbar_drag_down,
            on_horizontal_drag_update=self.scrollbar_drag_update,
            on_horizontal_drag_end=self.scrollbar_drag_end,
        )
        self.canvas = cv.Canvas(width=float("inf"), height=TIMELINE_HEIGHT, on_resize=self.resize_timeline)
        self.selection = label("Виберіть файл для нарізання", color=MUTED, size=11)
        self.cut_position = label("", color=MUTED, size=11, selectable=True)
        self.cut_position_display = ft.GestureDetector(
            content=self.cut_position, on_double_tap=self.edit_cut_position, visible=False,
        )
        self.cut_position_input = ft.TextField(
            visible=False, width=106, height=32, text_size=12, content_padding=6,
            on_submit=self.submit_cut_position, on_blur=self.blur_cut_position,
        )
        self.cut_position_edit = None
        self.waveform_status = label("", color=MUTED, size=11)
        self.waveform_progress = row(
            ft.ProgressRing(width=13, height=13, stroke_width=2, color=ACCENT),
            self.waveform_status, spacing=6, tight=True, visible=False,
        )
        self.folder_label = label("Поряд із медіафайлом", max_lines=2, size=12, expand=True)
        self.reveal_export_folder = icon_button(
            ft.Icons.FOLDER_OPEN, "Відкрити папку експорту", self.open_export_folder,
            width=28, height=26, visible=False,
        )
        self.all_segments = ft.FilledButton(content="Усі", on_click=self.use_all, expand=True)
        self.one_segment = ft.FilledButton(content="Вибрані", on_click=self.use_one, expand=True)
        self.selected_only = False
        self.cuts_dirty = False
        self.displayed_cuts = ()
        self.editing_cuts = False
        self.cut_times = ft.TextField(
            hint_text="Приклад: 00:45 00:54 12:23", multiline=True, min_lines=2, max_lines=4,
            text_size=13, on_change=self.cut_times_changed,
            on_focus=self.focus_cut_times, on_blur=self.blur_cut_times,
        )
        self.apply_cuts = ft.OutlinedButton(content="Застосувати розрізи", on_click=self.apply_cut_times)
        self.modifier_keys = set()
        self.timeline_click_modifiers = (False, False)
        self.video_enabled = ft.Checkbox(label="Відео", value=True, on_change=self.refresh_export)
        self.audio_enabled = ft.Checkbox(label="Аудіо", value=False, on_change=self.refresh_export)
        self.video_format = self.format_dropdown(VIDEO_FORMATS, "mp4")
        self.audio_format = self.format_dropdown(AUDIO_FORMATS, "mp3")
        self.audio_info = label("", size=11, color=MUTED)
        self.summary = label("", size=12, bold=True)
        self.export = ft.FilledButton(
            content="Експортувати", icon=ft.Icons.ARROW_FORWARD, on_click=self.process,
            style=ft.ButtonStyle(
                bgcolor={ft.ControlState.DEFAULT: ACCENT, ft.ControlState.DISABLED: SURFACE},
                color={ft.ControlState.DEFAULT: "#25180F", ft.ControlState.DISABLED: MUTED},
            ),
            height=44, width=float("inf"),
        )
        self.export_area = ft.Container(content=self.export)
        self.choose_destination = ft.OutlinedButton(
            content="Вибрати папку…", on_click=self.choose_folder, width=float("inf"),
        )

    def format_dropdown(self, formats, default):
        names = {"mp4": "MP4 (H.264)", "mkv": "MKV (H.264)", "webm": "WebM (VP9)", "wav": "WAV (PCM)"}
        return ft.Dropdown(
            value=default, options=[ft.DropdownOption(key=key, text=names.get(key, key.upper())) for key in formats],
            width=168, menu_width=168, dense=True, bgcolor=SURFACE, text_size=12,
        )

    async def initialize(self):
        configure_logging(self.session.root)
        p = self.page
        p.title = APP_NAME
        p.theme_mode = ft.ThemeMode.DARK
        p.theme = ft.Theme(color_scheme_seed=ACCENT)
        p.bgcolor = BG
        p.padding = 0
        p.window.width, p.window.height = 1330, 820
        p.window.min_width, p.window.min_height = 1100, 690
        p.on_keyboard_event = self.keyboard
        p.on_resize = self.resize_workspace
        p.window.on_event = self.window_event
        p.add(ft.Container(expand=True, content=ft.KeyboardListener(
            content=self.layout(), autofocus=True,
            on_key_down=self.modifier_down, on_key_up=self.modifier_up,
        )))
        self.refresh()
        await self.verify_tools()

    def layout(self):
        header = ft.Container(
            padding=ft.Padding(18, 8, 16, 8), border=ft.Border.only(bottom=ft.BorderSide(1, LINE)),
            content=row(
                ft.Container(ft.Icon(ft.Icons.CONTENT_CUT, size=17, color="#25180F"),
                             bgcolor=ACCENT, padding=8, border_radius=8),
                label(APP_NAME, size=19, bold=True),
                ft.Container(expand=True),
                ft.Stack([
                    icon_button(ft.Icons.BUILD_OUTLINED, "Налаштування залежностей", self.dependency_dialog),
                    self.dependency_indicator,
                ]),
            ),
        )
        self.files_panel = ft.Container(
            width=225, bgcolor=PANEL, padding=14,
            content=column(
                row(self.add_files, self.add_url, spacing=2),
                ft.Divider(height=6, color=LINE),
                label("Проєкти", size=11, color=MUTED), self.source_list,
                self.project_actions,
                expand=True,
            ),
        )
        timeline = ft.Container(
            bgcolor=PANEL, padding=14,
            content=column(
                row(
                    label("Таймлайн", bold=True), ft.Container(width=1, height=18, bgcolor=LINE),
                    self.add, self.remove,
                    ft.Container(expand=True),
                    self.playback_speed,
                    icon_button(ft.Icons.REMOVE, "Зменшити масштаб", self.zoom_out, width=28, height=32),
                    self.zoom_label,
                    icon_button(ft.Icons.ADD, "Збільшити масштаб", self.zoom_in, width=28, height=32),
                    spacing=4,
                ),
                ft.Container(
                    bgcolor=BG, border=ft.Border.all(1, LINE), border_radius=7,
                    content=ft.GestureDetector(
                        content=self.canvas, on_tap_up=self.timeline_tap, drag_interval=32,
                        on_double_tap_down=self.timeline_double_tap_down,
                        on_double_tap=self.timeline_double_tap,
                        on_horizontal_drag_down=self.timeline_drag_down,
                        on_horizontal_drag_start=self.timeline_drag_start,
                        on_horizontal_drag_update=self.timeline_drag_update,
                        on_horizontal_drag_end=self.timeline_drag_end,
                        on_horizontal_drag_cancel=self.timeline_drag_end,
                    ),
                ),
                self.timeline_scroll_bar,
                row(row(self.selection, self.cut_position_display, self.cut_position_input, spacing=6, tight=True),
                    ft.Container(expand=True), self.waveform_progress,
                    row(self.position_display, self.position_input, self.duration, spacing=4, tight=True)),
            ),
        )
        editor = column(
            ft.Container(
                padding=ft.Padding(14, 9, 14, 9),
                content=row(self.source_name, self.video_info),
            ),
            self.preview,
            ft.GestureDetector(content=timeline, on_scroll=self.timeline_wheel),
            spacing=0, expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        if self.native_drop:
            editor = ft.Container(expand=True, content=self.with_file_drop(editor))
            sidebar = self.files_panel
            sidebar.width = None
            self.files_panel = ft.Container(width=225, content=self.with_file_drop(sidebar))
        export_options = column(
            label("Експорт", bold=True, size=15), ft.Divider(height=10, color=LINE),
            label("Зберегти в", bold=True),
            ft.Container(
                row(self.folder_label,
                    ft.Container(width=28, height=26, content=self.reveal_export_folder), spacing=4),
                bgcolor=SURFACE, border_radius=7, padding=10, on_hover=self.hover_export_folder,
            ),
            self.choose_destination, ft.Divider(height=14, color=LINE),
            label("Сегменти", bold=True), row(self.all_segments, self.one_segment, spacing=5),
            label("Розрізи", bold=True),
            self.cut_times,
            self.apply_cuts,
            ft.Divider(height=14, color=LINE), label("Формати", bold=True),
            self.format_card(self.video_enabled, self.video_format),
            self.format_card(self.audio_enabled, self.audio_format, self.audio_info),
            spacing=8, scroll=ft.ScrollMode.AUTO, expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        export_panel = ft.Container(
            width=278, bgcolor=PANEL, padding=14,
            content=column(export_options, self.summary, self.export_area, expand=True),
        )
        files_border = ft.GestureDetector(
            content=ft.Container(width=6, bgcolor=BG,
                                 border=ft.Border.only(left=ft.BorderSide(1, LINE))),
            mouse_cursor=ft.MouseCursor.RESIZE_LEFT_RIGHT,
            drag_interval=16,
            on_horizontal_drag_start=self.start_files_resize,
            on_horizontal_drag_update=self.resize_files,
        )
        return column(header, row(self.files_panel, files_border, editor, export_panel, expand=True, spacing=1,
                                   vertical_alignment=ft.CrossAxisAlignment.STRETCH),
                      expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    async def start_files_resize(self, event):
        self.files_resize_origin = event.global_position.x, self.files_panel.width

    async def resize_files(self, event):
        origin_x, origin_width = self.files_resize_origin
        self.set_files_width(origin_width + event.global_position.x - origin_x)

    async def resize_workspace(self, _):
        self.set_files_width(self.files_panel.width)

    def set_files_width(self, requested_width):
        window_width = self.page.width or self.page.window.width or 1100
        max_width = max(155, window_width - 830)
        width = max(155, min(requested_width, max_width))
        if width != self.files_panel.width:
            self.files_panel.width = width
            self.files_panel.update()

    def format_card(self, checkbox, dropdown, info=None):
        controls = [checkbox, dropdown]
        if info is not None:
            controls.append(info)
        return ft.Container(column(*controls, spacing=4), bgcolor=BG,
                            padding=9, border=ft.Border.all(1, LINE), border_radius=7)

    async def verify_tools(self, _=None):
        self.busy = True
        self.refresh()
        media_tools, self.youtube_runtime = await asyncio.gather(
            asyncio.to_thread(find_tools),
            asyncio.to_thread(find_youtube_runtime),
        )
        self.tools, missing = media_tools
        self.youtube_packages_ready = youtube_packages_installed()
        self.busy = False
        dependencies_ready = not missing and self.youtube_runtime and self.youtube_packages_ready
        self.dependency_indicator.bgcolor = "#4ADE80" if dependencies_ready else "#F87171"
        self.refresh()
        if missing:
            await self.dependency_dialog()
        elif self.clip is None and self.session.active_clip is not None:
            await self.open_clip(self.session.active_clip)

    async def dependency_dialog(self, _=None):
        if self.busy:
            return
        missing = [name for name in TOOLS if name not in self.tools]
        system = platform.system()
        command = {
            "Windows": "winget install --id Gyan.FFmpeg -e",
            "Darwin": "brew install ffmpeg",
            "Linux": "sudo apt install ffmpeg  # Debian / Ubuntu",
        }.get(system, "")
        def info(message):
            return icon_button(
                ft.Icons.INFO_OUTLINE, "Інструкція зі встановлення",
                lambda _: self.show_message("Інструкція зі встановлення", message),
                width=32, height=32, icon_color=MUTED,
            )

        ffmpeg_help = (
            "FFmpeg нарізає й експортує відео та аудіо, а також готує дані для аудіохвилі. "
            "FFprobe визначає тривалість, формати й характеристики медіафайлів.\n\n"
            "Обидві утиліти входять до одного пакета. "
            f"Завантажте його з офіційного сайту\n{DOWNLOAD}"
        )
        if command:
            ffmpeg_help += f"\nАбо встановіть через термінал\n{command}"
        ffmpeg_help += "\nПісля встановлення перезапустіть термінал і застосунок."
        ffmpeg_status = f"бракує {', '.join(missing)}" if missing else "готово"
        controls = [
            row(
                label(f"FFmpeg і FFprobe — {ffmpeg_status}", expand=True),
                info(ffmpeg_help),
            ),
        ]
        runtime_command = {
            "Windows": "winget install --id DenoLand.Deno -e",
            "Darwin": "brew install deno",
            "Linux": "npm install -g deno",
        }.get(system)
        runtime_help = (
            "Deno або Node.js виконує JavaScript, потрібний yt-dlp для отримання потоків YouTube.\n\n"
            "Потрібен Deno 2.3+ або Node.js 22+ у PATH."
        )
        if runtime_command:
            runtime_help += f"\nДля встановлення Deno виконайте\n{runtime_command}"
        runtime_help += "\nПерезапустіть термінал і застосунок."
        if self.youtube_runtime:
            name, _, version = self.youtube_runtime
            runtime_status = f"{name} {version} — готово"
        else:
            runtime_status = "Deno або Node.js — потрібно встановити"
        runtime_actions = [] if self.youtube_runtime else [
            ft.TextButton(content="Інструкція", on_click=self.open_deno_download),
        ]
        controls.append(row(label(runtime_status, expand=True), *runtime_actions, info(runtime_help)))
        if self.packaged:
            if not self.youtube_packages_ready:
                controls.append(label("Компоненти імпорту YouTube недоступні. Перевстановіть VideoCutter."))
        else:
            packages_status = "готово" if self.youtube_packages_ready else "потрібно встановити"
            packages_command = "python -m pip install -r VideoCutter/requirements.txt"
            controls.append(row(
                label(f"yt-dlp і yt-dlp-ejs — {packages_status}", expand=True),
                info(
                    "yt-dlp знаходить і завантажує медіапотоки YouTube. "
                    "yt-dlp-ejs містить JavaScript для перевірок YouTube.\n\n"
                    f"Активуйте віртуальне середовище й виконайте з кореня проєкту\n{packages_command}"
                ),
            ))
            if not self.youtube_packages_ready:
                controls.append(label(packages_command, selectable=True, color=ACCENT, size=12))
        if missing and command:
            controls.append(label(command, selectable=True, color=ACCENT, size=12))
        if not self.youtube_runtime and runtime_command:
            controls.append(label(runtime_command, selectable=True, color=ACCENT, size=12))
        self.page.show_dialog(ft.AlertDialog(
            title=label("Залежності", size=18, bold=True),
            content=ft.Container(column(*controls, tight=True), width=445),
            scrollable=True,
            actions=[
                row(
                    column(
                        label(f"{APP_NAME} {APP_VERSION}", size=11, color=MUTED),
                        ft.Text(size=11, color=ACCENT, spans=[
                            ft.TextSpan(
                                text="@python_decoded",
                                url="https://www.youtube.com/@python_decoded",
                                style=ft.TextStyle(decoration=ft.TextDecoration.UNDERLINE),
                            ),
                        ]),
                        spacing=2, tight=True, expand=True,
                    ),
                    ft.TextButton(content="Перевірити знову", on_click=self.recheck),
                    ft.TextButton(content="Закрити", on_click=lambda _: self.page.pop_dialog()),
                    width=445, spacing=4,
                ),
            ],
        ))

    async def open_deno_download(self, _):
        await asyncio.to_thread(
            webbrowser.open, "https://docs.deno.com/runtime/getting_started/installation/",
        )

    async def recheck(self, _):
        self.page.pop_dialog()
        await self.verify_tools()

    async def choose_folder(self, _):
        initial = self.output_folder(self.clip)
        folder = await ft.FilePicker().get_directory_path(
            dialog_title="Зберегти сегменти в",
            initial_directory=str(initial if initial.is_dir() else initial.parent),
        )
        if folder:
            self.destination = Path(folder)
            self.refresh()

    async def open_url_dialog(self, _):
        if self.busy:
            return
        if len(self.tools) != 2 or not self.youtube_runtime or not self.youtube_packages_ready:
            await self.dependency_dialog()
            return
        source = ft.TextField(hint_text="Посилання або ID відео YouTube", autofocus=True, width=320)

        async def submit(_):
            if self.busy:
                return
            try:
                video_id = youtube_video_id(source.value or "")
            except ValueError as error:
                source.error = str(error)
                source.update()
                return
            self.page.pop_dialog()
            await self.import_youtube(video_id)

        source.on_submit = submit
        self.page.show_dialog(ft.AlertDialog(
            title=label("Відкрити з YouTube", bold=True, size=17),
            content=source,
            actions=[
                ft.TextButton(content="Скасувати", on_click=lambda _: self.page.pop_dialog()),
                ft.FilledButton(content="Відкрити", on_click=submit),
            ],
        ))

    async def import_youtube(self, video_id, *, stream_retry=False):
        existing = self.clips.get(video_id)
        if existing is not None and existing.path is not None:
            await self.open_clip(existing)
            return
        self.opening_clip = existing
        self.busy = True
        self.refresh()
        avoid_format = existing.youtube.format_id if stream_retry and existing is not None else ""
        preview_task = asyncio.create_task(asyncio.to_thread(
            preview_youtube, video_id, self.youtube_runtime, avoid_format=avoid_format,
        ))

        async def cancel(_):
            preview_task.cancel()

        processing = ft.AlertDialog(
            modal=True, barrier_color="#99000000",
            content=row(ft.ProgressRing(width=26, height=26, color=ACCENT),
                        label("Відкриваю потік YouTube…"), tight=True),
            actions=[ft.TextButton(content="Скасувати", on_click=cancel)],
        )
        self.page.show_dialog(processing)
        clip = None
        detail = None
        try:
            preview = await preview_task
            if existing is not None:
                clip = existing
                clip.youtube = preview
            else:
                dimensions = f"{preview.width} × {preview.height}" if preview.width and preview.height else "Відео"
                clip = Clip(None, preview.duration_ms, f"YouTube · {dimensions}", "YouTube", youtube=preview)
            self.clips[video_id] = clip
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            detail = ("Не вдалося отримати нову адресу потоку YouTube."
                      if stream_retry else cli_error(error))
            logger.warning("YouTube resolve id=%s retry=%s error=%s: %s",
                           video_id, stream_retry, type(error).__name__, safe_detail(cli_error(error)))
        finally:
            processing.open = False
            processing.update()
            self.busy = False
            self.opening_clip = None
            self.refresh()
        if clip is not None and clip is self.clip:
            await self.replace_player(clip, stream_retry=stream_retry)
        elif clip is not None:
            await self.open_clip(clip)
        elif detail:
            if stream_retry and existing is not None:
                await self.open_youtube_fallback(existing)
            else:
                self.show_message("Не вдалося відкрити відео з YouTube", detail)

    def with_file_drop(self, content):
        from flet_dropzone import Dropzone

        border = cv.Canvas(on_resize=self.resize_drop_border, expand=True)
        highlight = ft.TransparentPointer(
            content=ft.Container(bgcolor="#99000000", content=border),
            visible=False,
        )

        async def entered(_):
            if not self.busy:
                highlight.visible = True
                highlight.update()

        async def exited(_):
            if highlight.visible:
                highlight.visible = False
                highlight.update()

        async def dropped(event):
            await exited(event)
            await self.import_paths(file.path for file in event.files if file.path)

        return Dropzone(
            content=ft.Stack([content, highlight], fit=ft.StackFit.EXPAND),
            on_entered=entered, on_exited=exited, on_dropped=dropped,
        )

    async def resize_drop_border(self, event):
        left, top = 2, 2
        right, bottom = max(left, event.width - 2), max(top, event.height - 2)
        paint = ft.Paint(color=ACCENT, stroke_width=2)
        border = event.control
        border.shapes = [
            cv.Line(x, y, min(x + 9, right), y, paint=paint)
            for y in (top, bottom) for x in range(left, int(right), 15)
        ] + [
            cv.Line(x, y, x, min(y + 9, bottom), paint=paint)
            for x in (left, right) for y in range(top, int(bottom), 15)
        ]
        border.update()

    async def import_files(self, _):
        await self.import_paths()

    async def import_paths(self, paths=None):
        if self.busy:
            return
        if len(self.tools) != 2:
            await self.dependency_dialog()
            return
        self.busy = True
        self.refresh()
        first = None
        first_new = None
        dropped = paths is not None
        errors = []
        try:
            if paths is None:
                files = await ft.FilePicker().pick_files(allow_multiple=True, dialog_title="Додати медіафайли")
                paths = (file.path for file in files if file.path)
            for filename in paths:
                path = Path(filename).resolve()
                try:
                    if not path.is_file():
                        raise ValueError("Виберіть медіафайл.")
                    if path not in self.clips:
                        self.clips[path] = await asyncio.to_thread(Clip.load, path, self.tools["ffprobe"])
                        first_new = first_new or self.clips[path]
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    errors.append(f"{path.name} — {cli_error(error)}")
                else:
                    first = first or self.clips[path]
        finally:
            self.busy = False
            self.refresh()
        target = (first_new or first) if dropped else first
        if target:
            await self.open_clip(target)
        if errors:
            self.show_message("Не вдалося відкрити деякі файли", "\n\n".join(errors))

    async def open_clip(self, clip):
        if self.busy or self.switching_player:
            return
        if clip.youtube and not clip.youtube.stream_usable() and not self.session.cached_media(clip.youtube.video_id):
            if not self.youtube_runtime or not self.youtube_packages_ready:
                await self.dependency_dialog()
            else:
                await self.import_youtube(clip.youtube.video_id)
            return
        if self.clip is clip:
            if clip.source_missing:
                if self.player is None:
                    self.show_missing_file(clip)
                else:
                    await self.replace_player(clip)
                return
            if self.player is not None:
                return
        outgoing_clip = self.clip if (
            self.player_ready and not self.seeking and self.playhead_preview_task is None
        ) else None
        self.clip = clip
        self.session.active_clip = clip
        self.cuts_dirty = False
        self.seeking = False
        self.cut_drag_anchor = None
        self.dragging_cut = False
        self.playhead_drag_range = None
        self.dragging_playhead = False
        self.zoom = 1
        self.timeline_start = 0
        self.video_enabled.value = bool(clip.video_info)
        self.audio_enabled.value = not clip.video_info and bool(clip.audio_info)
        self.refresh_projects()
        self.page.update(self.source_list, self.project_actions)
        await self.replace_player(clip, outgoing_clip=outgoing_clip)
        if not clip.source_missing and clip.audio_info and clip.peaks is None:
            clip.peaks = []
            self.page.run_task(self.load_waveform, clip, self.tools["ffmpeg"])

    async def replace_player(self, clip, *, software=False, outgoing_clip=None, stream_retry=False):
        self.switching_player = True
        self.reported_error_player = None
        self.player_ready = False
        if self.playhead_preview_task is not None:
            self.playhead_preview_task.cancel()
            self.playhead_preview_task = None
        previous_player, self.player = self.player, None
        self.seek_revision += 1
        self.seeking = False
        try:
            if previous_player is not None:
                try:
                    if outgoing_clip is not None:
                        position = await asyncio.wait_for(previous_player.get_current_position(), timeout=0.3)
                        milliseconds = self.player_milliseconds(position)
                        if milliseconds is not None:
                            outgoing_clip.position = max(0, min(milliseconds, outgoing_clip.duration))
                except (TimeoutError, RuntimeError):
                    pass
                try:
                    await asyncio.wait_for(previous_player.stop(), timeout=1)
                except (TimeoutError, RuntimeError):
                    pass
            if clip is None:
                self.preview.content = self.empty_preview
                self.refresh()
                return
            if clip.source_missing:
                self.preview.content = self.empty_preview
                self.refresh()
                self.show_missing_file(clip)
                return
            cached_video = self.session.cached_media(clip.youtube.video_id) if clip.youtube else None
            local_video = cached_video or clip.path
            if local_video is None:
                media = ftv.VideoMedia(clip.youtube.resource, http_headers=clip.youtube.headers)
            else:
                media = ftv.VideoMedia(str(local_video))
            if platform.system() == "Windows" and not software:
                codec = clip.youtube.video_codec if local_video is None else clip.video_codec
                if local_video is not None and not codec and clip.video_info and "ffprobe" in self.tools:
                    try:
                        metadata = await asyncio.to_thread(Clip.load, local_video, self.tools["ffprobe"])
                        clip.video_codec = codec = metadata.video_codec
                    except (OSError, ValueError, subprocess.SubprocessError):
                        logger.info("Could not probe codec before opening local media")
                software = codec.lower().startswith(("av1", "av01"))
            self.playing_youtube_stream = clip.youtube is not None and cached_video is None and clip.path is None
            self.stream_retry = stream_retry
            player = ftv.Video(
                key=f"preview-{self.seek_revision}",
                expand=True, autoplay=False, playlist=[media],
                playback_rate=float(self.playback_speed.value or "1"),
                configuration=ftv.VideoConfiguration(
                    hardware_decoding_api="no" if software else None,
                    enable_hardware_acceleration=not software,
                ),
                on_error=self.playback_error,
            )
            self.player = player
            self.preview.content = player
            self.refresh()
            self.page.run_task(self.track_playback, player, clip)
        finally:
            self.switching_player = False

    async def load_waveform(self, clip, ffmpeg):
        detail_bins = BASE_WAVEFORM_BINS * MAX_ZOOM
        try:
            if clip.youtube:
                levels = await asyncio.to_thread(
                    self.session.load_waveform, clip.youtube.video_id, clip.duration,
                )
                if levels is not None:
                    clip.peaks, clip.detailed_peaks = levels
                    if len(clip.detailed_peaks) >= min(detail_bins, max(1, clip.duration)):
                        return
            cached = self.session.cached_media(clip.youtube.video_id, audio_only=True) if clip.youtube else None
            clip.waveform_status = "Будую аудіохвилю…"
            if self.clip is clip:
                self.redraw_timeline()
            if cached:
                samples = await asyncio.to_thread(waveform_samples, cached, ffmpeg)
            elif clip.youtube:
                samples = await asyncio.to_thread(youtube_waveform_samples, clip, ffmpeg, self.youtube_runtime)
            else:
                samples = await asyncio.to_thread(waveform_samples, clip.path, ffmpeg)
            if not clip.peaks:
                clip.peaks = await asyncio.to_thread(waveform_peaks, samples, clip.duration, BASE_WAVEFORM_BINS)
            clip.waveform_status = "Уточнюю аудіохвилю…"
            if self.clip is clip:
                self.redraw_timeline()
            clip.detailed_peaks = await asyncio.to_thread(
                waveform_peaks, samples, clip.duration, detail_bins,
            )
            if clip.youtube and self.clips.get(clip.youtube.video_id) is clip:
                try:
                    self.session.save_waveform(clip)
                except OSError:
                    logger.warning("Could not save waveform id=%s", clip.youtube.video_id)
        except (OSError, ValueError, subprocess.SubprocessError):
            if not clip.peaks:
                clip.peaks = None
        finally:
            clip.waveform_status = ""
            if self.clip is clip:
                self.redraw_timeline()

    async def track_playback(self, player, clip):
        # Read the same native player state that drives its built-in controls.
        while player is self.player:
            await asyncio.sleep(0.2)
            if player is not self.player or self.seeking or self.playhead_preview_task is not None:
                continue
            revision = self.seek_revision
            try:
                if not self.player_ready:
                    duration = await asyncio.wait_for(player.get_duration(), timeout=1)
                    if player is self.player and (self.player_milliseconds(duration) or 0) > 0:
                        self.player_ready = True
                        if clip.position:
                            await self.seek_to(clip.position, select=False)
                    continue
                position = await asyncio.wait_for(player.get_current_position(), timeout=1)
            except (TimeoutError, RuntimeError):
                continue
            if player is self.player and revision == self.seek_revision and not self.seeking:
                milliseconds = self.player_milliseconds(position)
                if milliseconds is not None and milliseconds != clip.position:
                    self.move_playhead(milliseconds)

    @staticmethod
    def player_milliseconds(position):
        if isinstance(position, ft.Duration):
            return position.in_milliseconds
        if isinstance(position, (int, float)):
            return round(position)
        return None

    def move_playhead(self, position, *, select=False):
        clip = self.clip
        if select:
            clip.select_at(position)
        else:
            clip.position = max(0, min(position, clip.duration))
        self.update_position()

    async def seek_to(self, position, *, select=True, resume=False):
        player = self.player
        if player is None or self.seeking:
            return
        if not self.player_ready:
            self.move_playhead(position, select=select)
            return
        self.seeking = True
        self.seek_revision += 1
        self.move_playhead(position, select=select)
        target = ft.Duration(milliseconds=self.clip.position)
        try:
            await player.pause()
            if player is self.player:
                await player.seek(target)
            if resume:
                await asyncio.sleep(0.1)
                if player is self.player:
                    await player.play()
        finally:
            if player is self.player:
                self.seeking = False

    async def playback_error(self, event):
        if event.control is not self.player or self.switching_player:
            return
        if self.clip.source_missing:
            await self.replace_player(self.clip)
            return
        message = str(event.data)
        logger.warning("Player event source=%s retry=%s position_ms=%s details=%s",
                       self.clip.youtube.video_id if self.clip.youtube else "local",
                       self.stream_retry, self.clip.position, safe_detail(message))
        if self.playing_youtube_stream and self.player_ready:
            logger.info("YouTube kept an already opened stream id=%s", self.clip.youtube.video_id)
            return
        if self.playing_youtube_stream and (
            "failed to open" in message.lower() or "http error" in message.lower()
        ):
            player, clip = self.player, self.clip
            if self.checking_stream_error is player:
                return
            self.checking_stream_error = player
            try:
                await asyncio.sleep(4)
                if player is not self.player or self.busy:
                    return
                if self.player_ready:
                    logger.info("YouTube stream opened during recovery delay id=%s", clip.youtube.video_id)
                    return
                try:
                    duration = await asyncio.wait_for(player.get_duration(), timeout=1)
                except (TimeoutError, RuntimeError):
                    duration = None
                if player is not self.player or self.busy:
                    return
                if self.player_ready or (self.player_milliseconds(duration) or 0) > 0:
                    logger.info("YouTube retained an opened stream id=%s", clip.youtube.video_id)
                    return
            finally:
                if self.checking_stream_error is player:
                    self.checking_stream_error = None
            self.clip.youtube.resource = ""
            logger.warning("YouTube stream recovery id=%s retry_already_used=%s",
                           clip.youtube.video_id, self.stream_retry)
            if not self.stream_retry and not self.busy and self.youtube_runtime and self.youtube_packages_ready:
                await self.import_youtube(self.clip.youtube.video_id, stream_retry=True)
            else:
                await self.open_youtube_fallback(self.clip)
            return
        if ("codec" in message.lower() or "decoder" in message.lower()) and (
            self.player.configuration.enable_hardware_acceleration
        ):
            await self.replace_player(self.clip, software=True, stream_retry=self.stream_retry)
        elif self.reported_error_player is not event.control:
            self.reported_error_player = event.control
            self.show_message("Не вдалося відтворити файл", f"{self.clip.name}\n\n{message}")

    async def open_youtube_fallback(self, clip):
        if self.busy or self.clip is not clip:
            return
        if not self.youtube_runtime or not self.youtube_packages_ready or len(self.tools) != 2:
            await self.dependency_dialog()
            return
        self.busy = True
        logger.info("YouTube cache fallback started id=%s", clip.youtube.video_id)
        self.refresh()
        status = label("Потік недоступний. Завантажую відео в кеш…")
        cancelled = Event()

        async def cancel(_):
            cancelled.set()

        cancel_button = ft.TextButton(content="Скасувати", on_click=cancel)
        processing = ft.AlertDialog(
            modal=True, barrier_color="#99000000",
            content=row(ft.ProgressRing(width=26, height=26, color=ACCENT), status, tight=True),
            actions=[cancel_button],
        )
        self.page.show_dialog(processing)
        error_detail = None
        try:
            self.session.save(self.clips)
            await asyncio.to_thread(
                self.session.cache_source, clip, self.youtube_runtime, self.tools["ffmpeg"],
                audio_only=False, cancel=cancelled,
            )
            if cancelled.is_set():
                return
            cancel_button.disabled = True
            cancel_button.update()
            status.value = "Відкриваю відео з кешу…"
            status.update()
            await self.replace_player(clip)
            logger.info("YouTube cached source passed to player id=%s", clip.youtube.video_id)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            if cancelled.is_set():
                return
            error_detail = cli_error(error)
            logger.warning("YouTube cache fallback failed id=%s error=%s: %s",
                           clip.youtube.video_id, type(error).__name__, safe_detail(error_detail))
        finally:
            processing.open = False
            processing.update()
            self.busy = False
            self.refresh()
        if error_detail:
            self.show_message("Не вдалося завантажити відео", error_detail)

    def refresh(self):
        self.save_session()
        clip = self.clip
        self.add_files.disabled = self.busy
        self.add_url.disabled = self.busy
        self.playback_speed.disabled = self.busy or self.player is None
        self.choose_destination.disabled = self.busy or clip is None
        self.source_name.value = clip.project_name if clip else "Файл не вибрано"
        self.video_info.value = clip.video_info if clip else ""
        self.audio_info.value = clip.audio_info if clip else ""
        self.folder_label.value = str(self.output_folder(clip)) if clip else "Поряд із медіафайлом"
        if clip is None:
            self.reveal_export_folder.visible = False
        self.refresh_projects()
        self.refresh_export()
        self.update_position()

    def save_session(self):
        try:
            self.session.save(self.clips)
        except OSError:
            logging.exception("Could not save the media list")

    def refresh_projects(self):
        self.source_list.controls = [self.source_button(key, source) for key, source in self.clips.items()]
        buttons = []
        active = self.opening_clip or self.clip
        for key, clip in self.clips.items():
            if clip is active:
                buttons = [
                    icon_button(ft.Icons.EDIT_OUTLINED, "Перейменувати проєкт",
                                lambda _: self.rename_project(active), disabled=self.busy),
                    *self.source_actions(key, clip, visible=True),
                ]
                break
        self.project_actions.controls = buttons
        self.project_actions.visible = bool(buttons)

    def source_actions(self, key, clip, *, visible):
        path = self.session.cached_media(clip.youtube.video_id, audio_only=True) if clip.youtube else clip.path
        buttons = []
        missing = clip.source_missing
        if missing or (path is not None and path.is_file()):
            async def show_file(_):
                if clip.source_missing:
                    await self.relink_file(clip)
                elif path is not None:
                    await self.reveal_media_file(path)

            buttons.append(icon_button(
                ft.Icons.FOLDER_OPEN, "Обрати файл" if missing else "Показати файл", show_file,
                visible=visible, disabled=visible and self.busy, width=30, height=30,
            ))

        async def remove(_):
            await self.remove_source(key)

        buttons.append(icon_button(
            ft.Icons.DELETE_OUTLINE, "Прибрати зі списку", remove,
            visible=visible, disabled=self.busy, width=30, height=30,
        ))
        return buttons

    def source_button(self, key, clip):
        buttons = self.source_actions(key, clip, visible=False)

        async def activate(_):
            await self.open_clip(clip)

        async def rename(_):
            self.rename_project(clip)

        async def hover(event):
            visible = event.data in (True, "true")
            for button in buttons:
                if button.visible != visible:
                    button.visible = visible
                    button.update()

        selected = clip is (self.opening_clip or self.clip)
        title_color = "#F87171" if clip.source_missing else (ACCENT if selected else INK)
        return ft.Container(
            bgcolor=SELECTED if selected else PANEL, border_radius=6, padding=ft.Padding(8, 2, 2, 2),
            on_hover=hover,
            content=row(
                ft.GestureDetector(
                    expand=True, on_tap=activate, on_double_tap=rename,
                    content=ft.Container(
                        height=34, tooltip=str(clip.path) if clip.path else clip.name,
                        content=row(
                            ft.Icon(ft.Icons.VIDEOCAM_OUTLINED if clip.video_info else ft.Icons.AUDIOTRACK,
                                    size=15, color=ACCENT if selected else MUTED),
                            label(clip.project_name, size=12, color=title_color, max_lines=1,
                                  overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                        ),
                    ),
                ),
                *(ft.Container(width=30, height=34, alignment=ft.Alignment.CENTER, content=button)
                  for button in buttons),
                spacing=2,
            ),
        )

    def rename_project(self, clip):
        if self.busy:
            return
        name = ft.TextField(value=clip.project_name, autofocus=True, width=320)

        async def submit(_):
            value = (name.value or "").strip()
            if not value:
                name.error = "Введіть назву проєкту."
                name.update()
                return
            clip.custom_project_name = value
            self.page.pop_dialog()
            self.refresh()

        name.on_submit = submit
        self.project_name_dialog = ft.AlertDialog(
            modal=True, title=label("Назва проєкту", size=17, bold=True), content=name,
            actions=[
                ft.TextButton(content="Скасувати", on_click=lambda _: self.page.pop_dialog()),
                ft.FilledButton(content="Зберегти", on_click=submit),
            ],
        )
        self.page.show_dialog(self.project_name_dialog)

    def show_missing_file(self, clip):
        if self.missing_file_dialog is not None and self.missing_file_dialog.open:
            return

        async def choose(_):
            self.page.pop_dialog()
            await self.relink_file(clip)

        self.missing_file_dialog = ft.AlertDialog(
            modal=True, title=label("Не вдалося знайти файл", size=17, bold=True),
            content=ft.Container(label(str(clip.path), selectable=True), width=340),
            actions=[
                ft.TextButton(content="Закрити", on_click=lambda _: self.page.pop_dialog()),
                ft.FilledButton(content="Обрати файл", on_click=choose),
            ],
        )
        self.page.show_dialog(self.missing_file_dialog)

    async def relink_file(self, clip):
        if self.busy or self.switching_player or self.clips.get(clip.path) is not clip:
            return
        if len(self.tools) != 2:
            await self.dependency_dialog()
            return
        self.busy = True
        try:
            files = await ft.FilePicker().pick_files(dialog_title="Обрати файл для проєкту")
            if not files or not files[0].path:
                return
            path = Path(files[0].path).resolve()
            if path in self.clips and self.clips[path] is not clip:
                raise ValueError("Цей файл уже відкрито в іншому проєкті.")
            replacement = await asyncio.to_thread(Clip.load, path, self.tools["ffprobe"])
            replacement.custom_project_name = clip.project_name
            replacement.cuts = clip.cuts.copy()
            replacement.select_at(clip.position)
            self.clips = {
                (path if source is clip else key): (replacement if source is clip else source)
                for key, source in self.clips.items()
            }
            if self.session.active_clip is clip:
                self.session.active_clip = replacement
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.show_message("Не вдалося прив’язати файл", cli_error(error))
            return
        finally:
            self.busy = False
            self.refresh()
        await self.open_clip(replacement)

    async def reveal_media_file(self, path: Path):
        if not path.is_file():
            self.show_message("Файл недоступний", str(path))
            self.refresh()
            return
        system = platform.system()
        try:
            if system == "Windows":
                await asyncio.to_thread(
                    os.startfile, "explorer.exe", "open", f'/select,"{path}"', show_cmd=1,
                )
            else:
                command = ["open", "-R", str(path)] if system == "Darwin" else ["xdg-open", str(path.parent)]
                await asyncio.to_thread(subprocess.Popen, command)
        except OSError as error:
            self.show_message("Не вдалося показати файл", cli_error(error))

    async def remove_source(self, key):
        if self.busy or self.switching_player or key not in self.clips:
            return
        removed = self.clips[key]
        was_active = removed is self.clip
        if was_active:
            self.clip = None
            self.cuts_dirty = False
            self.zoom = 1
            self.timeline_start = 0
            self.dragging_playhead = self.dragging_cut = False
            self.video_enabled.value = self.audio_enabled.value = False
            await self.replace_player(None)
        if removed.youtube:
            try:
                self.session.remove_cached_media(removed.youtube.video_id)
            except OSError as error:
                self.show_message("Не вдалося видалити кеш", cli_error(error))
                return
        self.clips.pop(key)
        if self.session.active_clip is removed:
            self.session.active_clip = None
        self.refresh()
        if was_active and self.clips:
            await self.open_clip(next(iter(self.clips.values())))

    def refresh_export(self, _=None):
        clip = self.clip
        self.video_enabled.disabled = self.busy or not (clip and clip.video_info)
        self.audio_enabled.disabled = self.busy or not (clip and clip.audio_info)
        self.video_format.disabled = self.video_enabled.disabled or not self.video_enabled.value
        self.audio_format.disabled = self.audio_enabled.disabled or not self.audio_enabled.value
        self.video_format.visible = bool(clip and clip.video_info and self.video_enabled.value)
        self.audio_format.visible = bool(clip and clip.audio_info and self.audio_enabled.value)
        self.all_segments.disabled = self.busy
        selected_count = len(clip.selected_segments) if clip and clip.selected_cut is None else 0
        self.one_segment.disabled = self.busy or not selected_count
        for button, active in ((self.all_segments, not self.selected_only),
                               (self.one_segment, self.selected_only)):
            background = ACCENT if active else BG
            foreground = "#25180F" if active else INK
            button.style = ft.ButtonStyle(
                bgcolor={ft.ControlState.DEFAULT: background, ft.ControlState.DISABLED: background},
                color={ft.ControlState.DEFAULT: foreground, ft.ControlState.DISABLED: foreground},
                side=ft.BorderSide(1, ACCENT if active else LINE),
            )
        count = 0
        if clip:
            count = selected_count if self.selected_only else len(clip.segments)
        total = count * len(self.output_formats())
        self.summary.value = f"Сегментів: {count}  ·  Файлів: {total}"
        self.export.disabled = (
            self.busy or not selected_count or not total or len(self.tools) != 2 or bool(clip and clip.source_missing)
        )
        self.export_area.tooltip = "Сегменти не вибрані" if not selected_count else None
        self.page.update()

    def output_formats(self):
        return [
            dropdown.value for checkbox, dropdown in (
                (self.video_enabled, self.video_format), (self.audio_enabled, self.audio_format)
            ) if checkbox.value and dropdown.value
        ]

    async def use_all(self, _):
        self.selected_only = False
        self.refresh_export()

    async def use_one(self, _):
        self.selected_only = True
        self.refresh_export()

    def update_position(self):
        clip = self.clip
        actual_cuts = tuple(clip.active_cuts) if clip else ()
        if actual_cuts != self.displayed_cuts:
            self.displayed_cuts = actual_cuts
            self.cuts_dirty = False
        self.cut_times.disabled = self.busy or clip is None
        self.apply_cuts.disabled = self.cut_times.disabled or not self.cuts_dirty
        if not self.cuts_dirty:
            cut_text = " ".join(
                timecode(cut, show_hours=True).removesuffix(".000") for cut in actual_cuts
            )
            if self.cut_times.value != cut_text:
                self.cut_times.value = cut_text
        self.add.disabled = self.busy or clip is None or clip.selected_cut is not None
        self.remove.disabled = self.busy or self.dragging_cut or clip is None or clip.selected_cut is None
        cut = clip.selected_cut if clip else None
        if self.cut_position_edit is not None:
            edited_clip, edited_cut = self.cut_position_edit
            if clip is not edited_clip or cut != edited_cut or self.busy:
                self.cut_position_edit = None
        self.cut_position_input.visible = self.cut_position_edit is not None
        self.cut_position_display.visible = cut is not None and not self.cut_position_input.visible
        if clip:
            self.position.value = timecode(clip.position)
            self.duration.value = f"/ {timecode(clip.duration)}"
            if cut is not None:
                self.selection.value = "Розріз  ·"
                self.cut_position.value = timecode(cut)
            elif len(clip.selected_segments) == 1:
                index = next(iter(clip.selected_segments))
                start, end = clip.segments[index]
                self.selection.value = f"Сегмент {index + 1:02d}  ·  {timecode(start)} – {timecode(end)}"
            else:
                self.selection.value = f"Вибрано сегментів: {len(clip.selected_segments)}"
        else:
            self.position.value = "00:00.000"
            self.duration.value = "/ 00:00.000"
            self.selection.value = "Виберіть файл для нарізання"
        self.redraw_timeline()

    async def focus_cut_times(self, _):
        self.editing_cuts = True

    async def edit_position(self, _):
        if not self.player_ready or self.busy or self.seeking or self.playhead_preview_task is not None:
            return
        self.position_edit_clip = self.clip
        self.position_input.value = self.position.value
        self.position_display.visible = False
        self.position_input.visible = True
        self.page.update(self.position_display, self.position_input)
        await self.position_input.focus()

    async def close_position_input(self, _):
        if self.position_edit_clip is None:
            return
        self.position_edit_clip = None
        self.position_input.visible = False
        self.position_display.visible = True
        self.page.update(self.position_display, self.position_input)

    async def submit_position(self, _):
        clip = self.position_edit_clip
        position = parse_timecode(self.position_input.value or "")
        await self.close_position_input(None)
        if (clip is not None and clip is self.clip and self.player_ready and not self.busy
                and position is not None and 0 <= position <= clip.duration):
            await self.seek_to(position, select=False)

    async def blur_cut_times(self, _):
        self.editing_cuts = False

    async def edit_cut_position(self, _):
        clip = self.clip
        if self.busy or self.dragging_cut or clip is None or clip.selected_cut is None:
            return
        self.cut_position_edit = (clip, clip.selected_cut)
        self.cut_position_input.value = timecode(clip.selected_cut)
        self.update_position()
        await self.cut_position_input.focus()

    async def blur_cut_position(self, _):
        if self.cut_position_edit is not None:
            self.cut_position_edit = None
            self.update_position()

    async def submit_cut_position(self, _):
        if self.cut_position_edit is None:
            return
        clip, cut = self.cut_position_edit
        self.cut_position_edit = None
        position = parse_timecode(self.cut_position_input.value or "")
        if (clip is self.clip and clip.selected_cut == cut and not self.busy and not self.dragging_cut
                and position is not None and 0 < position < clip.duration
                and clip.move_selected_cut(position)):
            self.refresh()
        else:
            self.update_position()

    async def cut_times_changed(self, _):
        self.cuts_dirty = True
        self.apply_cuts.disabled = self.busy or self.clip is None
        self.apply_cuts.update()

    async def apply_cut_times(self, _):
        if self.busy or not self.cuts_dirty or self.clip is None:
            return
        self.clip.replace_cuts(self.cut_times.value or "")
        self.cuts_dirty = False
        self.refresh()

    async def resize_timeline(self, event):
        self.width = event.width
        self.redraw_timeline()

    def redraw_timeline(self, *, scroll_only=False):
        self.zoom_label.content = f"{self.zoom * 100}%"
        clip = self.clip
        if not scroll_only:
            self.waveform_status.value = clip.waveform_status if clip else ""
            self.waveform_progress.visible = bool(self.waveform_status.value)
        width = self.width - TRACK_LEFT_PADDING - 8
        shapes = []
        self.timeline_scroll_bar.visible = clip is not None and self.zoom > 1 and width > 0
        if clip and width > 0:
            span = clip.duration / self.zoom
            scroll_limit = clip.duration - span
            start = max(0, min(self.timeline_start, scroll_limit))
            self.timeline_start, self.timeline_span = start, span
            if self.timeline_scroll_bar.visible:
                thumb_width = width * span / clip.duration
                thumb_left = TRACK_LEFT_PADDING + width * start / clip.duration
                self.timeline_scroll.shapes = [
                    cv.Rect(TRACK_LEFT_PADDING, 4, width, 4, paint=ft.Paint(color=LINE)),
                    cv.Rect(thumb_left, 3, thumb_width, 6, paint=ft.Paint(color=MUTED)),
                ]

            def x_at(ms):
                return TRACK_LEFT_PADDING + width * (ms - start) / span

            def text(x, y, value, color=MUTED):
                return cv.Text(x=x, y=y, value=value, style=ft.TextStyle(size=11, color=color))

            def rect(x, y, w, h, color):
                return cv.Rect(x, y, w, h, paint=ft.Paint(color=color))

            def line(x, y1, y2, color):
                return cv.Line(x, y1, x, y2, paint=ft.Paint(color=color, stroke_width=1))

            divisions = max(2, int(width / 84))
            for mark in range(divisions + 1):
                ms = start + span * mark / divisions
                x = x_at(ms)
                shapes.append(line(x, 31, TRACK_BOTTOM, LINE))
                if mark != divisions:
                    shapes.append(text(x + 3, 9, timecode(round(ms)).split(".")[0]))
            for index, (left, right) in enumerate(clip.segments):
                x1, x2 = x_at(max(left, start)), x_at(min(right, start + span))
                if x2 <= x1:
                    continue
                selected = clip.selected_cut is None and index in clip.selected_segments
                color = ACCENT if selected else TEAL
                shapes.append(rect(x1, TRACK_TOP, x2 - x1, TRACK_HEIGHT, color))
                shapes.append(rect(x1 + 1, TRACK_TOP + 1, max(0, x2 - x1 - 2), TRACK_HEIGHT - 2,
                                   SELECTED if selected else "#1C3038"))
            peaks = (clip.detailed_peaks or clip.peaks) if self.zoom > 1 else clip.peaks
            if peaks:
                count = len(peaks)
                left = max(0, int(start * count / clip.duration))
                right = min(count, int((start + span) * count / clip.duration) + 1)
                step = max(1, round((right - left) / max(1, width / 3)))
                for index in range(left, right, step):
                    x = x_at((index + .5) * clip.duration / count)
                    if TRACK_LEFT_PADDING <= x <= TRACK_LEFT_PADDING + width:
                        baseline = TRACK_BOTTOM - 2
                        peak = (TRACK_HEIGHT - 14) * max(peaks[index:min(right, index + step)])
                        shapes.append(line(x, baseline - peak, baseline, "#76A4AC"))
            for index, (left, right) in enumerate(clip.segments):
                x1, x2 = x_at(max(left, start)), x_at(min(right, start + span))
                if x2 - x1 > 25:
                    selected = clip.selected_cut is None and index in clip.selected_segments
                    shapes.append(text(x1 + 8, TRACK_TOP + 3, f"{index + 1:02d}", ACCENT if selected else INK))
            if start <= clip.position <= start + span:
                playhead = x_at(clip.position)
                playhead_color = "#FFFFFF" if clip.selected_cut is not None else ACCENT
                shapes.extend([
                    line(playhead, TRACK_TOP, TRACK_BOTTOM + 6, playhead_color),
                    rect(playhead - 2, TRACK_TOP, 5, 5, playhead_color),
                ])
            for cut in clip.active_cuts:
                if start <= cut <= start + span:
                    x = x_at(cut)
                    selected = cut == clip.selected_cut
                    color = ACCENT if selected else MUTED
                    shapes.extend([
                        line(x, 31, TRACK_BOTTOM, color),
                        rect(x - 6, 24, 12, 8, color),
                        rect(x - 3, 32, 6, 3, color),
                    ])
                    if selected:
                        shapes.append(rect(x - 1, TRACK_TOP - 1, 2, TRACK_HEIGHT + 1, ACCENT))
            drag_time = clip.position if self.dragging_playhead else (
                clip.selected_cut if self.dragging_cut else None
            )
            if drag_time is not None:
                x = x_at(drag_time)
                tooltip_width = 82
                left = max(0, min(x - tooltip_width / 2, self.width - tooltip_width))
                shapes.extend([
                    rect(left, 2, tooltip_width, 20, ACCENT),
                    text(left + 8, 5, timecode(drag_time), BG),
                ])
        self.canvas.shapes = shapes
        if scroll_only:
            self.page.update(self.canvas, self.timeline_scroll)
        else:
            self.page.update()

    def cut_at_pointer(self, offset):
        width = self.width - TRACK_LEFT_PADDING - 8
        if self.busy or not self.clip or offset is None or width <= 0 or not 22 <= offset.y <= TRACK_BOTTOM:
            return None
        fraction = (offset.x - TRACK_LEFT_PADDING) / width
        position = self.timeline_start + fraction * self.timeline_span
        radius = 9 if offset.y < TRACK_TOP else 4
        visible_cuts = (cut for cut in self.clip.active_cuts
                        if self.timeline_start <= cut <= self.timeline_start + self.timeline_span)
        cut = min(visible_cuts, key=lambda cut: abs(cut - position), default=None)
        if cut is not None and abs(cut - position) <= radius * self.timeline_span / width:
            return cut
        return None

    async def timeline_tap(self, event):
        if (self.busy or self.seeking or self.playhead_preview_task is not None
                or not self.clip or not event.local_position
                or self.width <= TRACK_LEFT_PADDING + 8):
            return
        offset = event.local_position
        cut = self.cut_at_pointer(offset)
        if cut is not None:
            self.clip.select_cut(cut)
            self.refresh_export()
            self.update_position()
            return
        width = self.width - TRACK_LEFT_PADDING - 8
        fraction = (offset.x - TRACK_LEFT_PADDING) / width
        if 0 <= fraction <= 1 and TRACK_TOP <= offset.y <= TRACK_BOTTOM:
            position = round(self.timeline_start + fraction * self.timeline_span)
            extend, toggle = self.timeline_click_modifiers
            self.clip.select_at(position, toggle=toggle, extend=extend)
            await self.seek_to(position, select=False)
            self.refresh_export()
        elif self.clip.selected_cut is not None:
            self.clip.selected_cut = None
            self.refresh_export()
            self.update_position()
        elif 0 <= fraction <= 1 and 0 <= offset.y < TRACK_TOP:
            position = round(self.timeline_start + fraction * self.timeline_span)
            await self.seek_to(position, select=False)

    async def timeline_double_tap_down(self, event):
        self.timeline_double_tap_event = event

    async def timeline_double_tap(self, _):
        event = self.timeline_double_tap_event
        self.timeline_double_tap_event = None
        if event is None or self.busy or self.seeking or self.playhead_preview_task is not None:
            return
        cut = self.cut_at_pointer(event.local_position)
        if cut is None:
            await self.timeline_tap(event)
            return
        self.clip.select_cut(cut)
        await self.seek_to(cut, select=False)
        self.refresh_export()

    async def timeline_drag_down(self, event):
        if sys.platform == "win32":
            key_state = ctypes.windll.user32.GetAsyncKeyState
            self.timeline_click_modifiers = (bool(key_state(0x10) & 0x8000), bool(key_state(0x11) & 0x8000))
        else:
            self.timeline_click_modifiers = (
                any(key.startswith("shift") for key in self.modifier_keys),
                any(key.startswith(("ctrl", "control")) for key in self.modifier_keys),
            )
        offset = event.local_position
        self.cut_drag_anchor = None
        self.playhead_drag_range = None
        width = self.width - TRACK_LEFT_PADDING - 8
        if self.busy or self.seeking or not self.clip or offset is None or width <= 0:
            return
        cut = self.cut_at_pointer(offset)
        if cut is not None:
            self.cut_drag_anchor = cut, offset.x, self.timeline_span / width
        elif (TRACK_LEFT_PADDING <= offset.x <= TRACK_LEFT_PADDING + width
              and 0 <= offset.y <= TRACK_BOTTOM):
            self.playhead_drag_range = self.timeline_start, self.timeline_span, width

    async def timeline_drag_start(self, event):
        if self.busy or self.seeking or self.playhead_preview_task is not None:
            return
        if self.cut_drag_anchor is not None:
            cut, _, _ = self.cut_drag_anchor
            self.dragging_cut = self.clip.select_cut(cut)
        if self.playhead_drag_range is not None and self.player_ready:
            self.dragging_playhead = True
            self.seek_revision += 1
            self.clip.selected_cut = None
            self.refresh_export()
            await self.timeline_drag_update(event)
            self.playhead_preview_task = asyncio.create_task(
                self.preview_playhead(self.player, self.clip)
            )
        if self.dragging_cut:
            self.cut_drag_snapshot = self.clip.cut_snapshot()
            self.refresh_export()
            self.update_position()

    async def timeline_drag_update(self, event):
        if self.dragging_playhead:
            start, span, width = self.playhead_drag_range
            fraction = (event.local_position.x - TRACK_LEFT_PADDING) / width
            self.move_playhead(round(start + span * max(0, min(fraction, 1))))
        elif self.dragging_cut:
            cut, origin_x, milliseconds_per_pixel = self.cut_drag_anchor
            target = round(cut + (event.local_position.x - origin_x) * milliseconds_per_pixel)
            if self.clip.move_selected_cut(target, record=False):
                self.update_position()

    async def preview_playhead(self, player, clip):
        was_playing = False
        try:
            was_playing = await asyncio.wait_for(player.is_playing(), timeout=1)
            await asyncio.wait_for(player.pause(), timeout=1)
            last_position = None
            while self.dragging_playhead and player is self.player:
                position = clip.position
                if position != last_position:
                    await asyncio.wait_for(
                        player.seek(ft.Duration(milliseconds=position)), timeout=1
                    )
                    last_position = position
                await asyncio.sleep(0.05)
        except (TimeoutError, RuntimeError):
            # The final seek still runs when the user releases the mouse.
            pass
        return was_playing

    async def timeline_drag_end(self, _):
        self.cut_drag_anchor = None
        self.playhead_drag_range = None
        if self.dragging_playhead:
            self.dragging_playhead = False
            self.redraw_timeline()
            player, clip = self.player, self.clip
            task = self.playhead_preview_task
            was_playing = False
            if task is not None:
                try:
                    was_playing = await task
                except asyncio.CancelledError:
                    return
                finally:
                    if self.playhead_preview_task is task:
                        self.playhead_preview_task = None
            if player is self.player and clip is self.clip:
                await self.seek_to(clip.position, select=False, resume=was_playing)
        if self.dragging_cut:
            self.dragging_cut = False
            if self.cut_drag_snapshot is not None:
                self.clip.record_cut_change(self.cut_drag_snapshot)
                self.cut_drag_snapshot = None
            self.save_session()
            self.update_position()

    async def add_cut(self, _):
        clip, player = self.clip, self.player
        if (self.busy or self.seeking or self.dragging_cut or self.playhead_preview_task is not None
                or clip is None or clip.selected_cut is not None or player is None):
            return
        revision = self.seek_revision
        try:
            position = await asyncio.wait_for(player.get_current_position(), timeout=1)
        except (TimeoutError, RuntimeError):
            position = None
        if (clip is self.clip and revision == self.seek_revision
                and not self.busy and not self.seeking and not self.dragging_cut
                and clip.selected_cut is None):
            milliseconds = self.player_milliseconds(position)
            if milliseconds is not None:
                clip.position = max(0, min(milliseconds, clip.duration))
            if clip.add_cut():
                self.refresh()
            else:
                self.update_position()
                self.show_message("Розріз не додано",
                                  "Виберіть позицію між початком і кінцем відео, де ще немає розрізу.")

    async def remove_cut(self, _):
        if not self.busy and not self.dragging_cut and self.clip and self.clip.remove_cut():
            self.refresh()

    def can_scroll_timeline(self):
        return self.timeline_scroll_bar.visible and not (
            self.busy or self.dragging_cut or self.dragging_playhead
        )

    def scrollbar_click_offset(self, x):
        width = self.width - TRACK_LEFT_PADDING - 8
        left = TRACK_LEFT_PADDING + width * self.timeline_start / self.clip.duration
        thumb_width = width * self.timeline_span / self.clip.duration
        return x - left if left <= x <= left + thumb_width else thumb_width / 2

    async def scrollbar_tap(self, event):
        if self.can_scroll_timeline() and event.local_position is not None:
            x = event.local_position.x
            self.scrollbar_move(x, self.scrollbar_click_offset(x))

    async def scrollbar_drag_down(self, event):
        self.scroll_grab_offset = None
        if self.can_scroll_timeline() and event.local_position is not None:
            self.scroll_grab_offset = self.scrollbar_click_offset(event.local_position.x)

    async def scrollbar_drag_update(self, event):
        if self.scroll_grab_offset is not None and self.can_scroll_timeline():
            pointer = event.local_position
            distance = max(0, -pointer.y, pointer.y - self.timeline_scroll.height)
            min_step_px = SCROLLBAR_DRAG_STEP_PX
            if distance >= SCROLLBAR_FAR_DRAG_DISTANCE_PX:
                min_step_px = SCROLLBAR_FAR_DRAG_STEP_PX
            self.scrollbar_move(pointer.x, self.scroll_grab_offset, min_step_px=min_step_px)

    async def scrollbar_drag_end(self, event):
        grab_offset = self.scroll_grab_offset
        self.scroll_grab_offset = None
        if grab_offset is not None and self.can_scroll_timeline():
            self.scrollbar_move(event.local_position.x, grab_offset)

    def scrollbar_move(self, x, grab_offset, *, min_step_px=0):
        width = self.width - TRACK_LEFT_PADDING - 8
        ms_per_pixel = self.clip.duration / width
        position = (x - TRACK_LEFT_PADDING - grab_offset) * ms_per_pixel
        limit = self.clip.duration - self.timeline_span
        if 0 < position < limit and abs(position - self.timeline_start) < min_step_px * ms_per_pixel:
            return
        self.scroll_timeline_to(position)

    def scroll_timeline_to(self, position):
        limit = self.clip.duration - self.timeline_span
        start = max(0, min(position, limit))
        if start == self.timeline_start:
            return
        self.timeline_start = start
        self.redraw_timeline(scroll_only=True)

    async def timeline_wheel(self, event):
        delta = event.scroll_delta.x or event.scroll_delta.y
        if any(key.startswith("shift") for key in self.modifier_keys):
            if self.clip and not self.busy and not (self.dragging_cut or self.dragging_playhead) and delta:
                self.set_zoom(self.zoom * 2 if delta < 0 else self.zoom // 2)
            return
        if self.can_scroll_timeline():
            width = self.width - TRACK_LEFT_PADDING - 8
            self.scroll_timeline_to(self.timeline_start + delta * self.timeline_span / width)

    def set_zoom(self, zoom):
        zoom = max(1, min(MAX_ZOOM, zoom))
        if zoom == self.zoom:
            return
        self.zoom = zoom
        if self.clip:
            center = self.clip.position
            if not self.timeline_start <= center <= self.timeline_start + self.timeline_span:
                center = self.timeline_start + self.timeline_span / 2
            self.timeline_start = center - self.clip.duration / (2 * self.zoom)
        self.redraw_timeline()

    async def zoom_out(self, _):
        self.set_zoom(self.zoom // 2)

    async def change_playback_speed(self, _):
        if self.player is not None and self.playback_speed.value is not None:
            self.player.playback_rate = float(self.playback_speed.value)
            self.player.update()

    async def zoom_in(self, _):
        self.set_zoom(self.zoom * 2)

    async def reset_zoom(self, _):
        self.set_zoom(1)

    async def modifier_down(self, event):
        key = event.key.lower().replace(" ", "")
        if key.startswith(("control", "ctrl", "shift")):
            self.modifier_keys.add(key)

    async def modifier_up(self, event):
        self.modifier_keys.discard(event.key.lower().replace(" ", ""))

    async def window_event(self, event):
        if event.type == ft.WindowEventType.BLUR:
            self.modifier_keys.clear()
            self.save_session()

    async def keyboard(self, event):
        if (self.editing_cuts or self.position_edit_clip is not None
                or self.cut_position_edit is not None or event.alt
                or (self.missing_file_dialog is not None and self.missing_file_dialog.open)
                or (self.project_name_dialog is not None and self.project_name_dialog.open)):
            return
        key = event.key.upper()
        if event.ctrl or event.meta:
            if (key in {"Z", "Я"} and not event.shift and self.clip is not None
                    and not (self.busy or self.seeking or self.switching_player or self.dragging_cut
                             or self.dragging_playhead or self.playhead_preview_task is not None)
                    and self.clip.undo_cut_change()):
                self.refresh()
            return
        if key in {" ", "SPACE", "SPACEBAR"}:
            if self.player_ready and self.player is not None and not (
                self.busy or self.seeking or self.switching_player or self.dragging_playhead
            ):
                await self.player.play_or_pause()
        elif key in {"ARROW LEFT", "ARROWLEFT", "ARROW RIGHT", "ARROWRIGHT"}:
            if self.clip is not None and not (
                self.busy or self.seeking or self.switching_player or self.dragging_cut
                or self.dragging_playhead or self.playhead_preview_task is not None
            ):
                step = 1000 if event.shift else 100
                direction = -1 if key.endswith("LEFT") else 1
                cut = self.clip.selected_cut
                if cut is not None:
                    if self.clip.move_selected_cut(cut + direction * step):
                        self.refresh()
                elif self.player_ready:
                    await self.seek_to(self.clip.position + direction * step, select=False)
        elif key in {"C", "С"}:
            await self.add_cut(event)
        elif key in {"DELETE", "BACKSPACE"}:
            await self.remove_cut(event)

    def output_folder(self, clip):
        return self.destination or (youtube_folder() if clip.youtube else clip.path.parent)

    async def hover_export_folder(self, event):
        visible = (self.clip is not None and event.data in (True, "true")
                   and self.output_folder(self.clip).is_dir())
        if self.reveal_export_folder.visible != visible:
            self.reveal_export_folder.visible = visible
            self.reveal_export_folder.update()

    async def open_export_folder(self, _):
        if self.clip is not None:
            await self.open_folder(self.output_folder(self.clip))

    async def open_folder(self, folder):
        try:
            if platform.system() == "Windows":
                await asyncio.to_thread(
                    os.startfile, "explorer.exe", "open", f'"{folder}"', show_cmd=1,
                )
            else:
                command = "open" if platform.system() == "Darwin" else "xdg-open"
                await asyncio.to_thread(subprocess.run, [command, str(folder)], check=True, capture_output=True)
        except (OSError, subprocess.SubprocessError) as error:
            self.show_message("Не вдалося відкрити папку", cli_error(error))

    async def process(self, _):
        if self.export.disabled:
            return
        clip = self.clip
        folder = self.output_folder(clip)
        ranges = clip.ranges(self.selected_only)
        formats = self.output_formats()
        binaries = (self.tools["ffmpeg"], self.tools["ffprobe"])
        total = len(ranges) * len(formats)
        progress = label(f"Оброблено: 0 / {total}", size=12, color=MUTED)
        processing = ft.AlertDialog(
            modal=True, barrier_color="#99000000",
            content=ft.Container(
                width=200,
                content=column(
                    ft.ProgressRing(width=32, height=32, stroke_width=3, color=ACCENT),
                    label("Експорт файлів…", bold=True),
                    progress,
                    tight=True, spacing=12,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ),
        )
        self.busy = True
        self.refresh()
        self.page.show_dialog(processing)
        saved = []
        finished = 0
        failures = []
        try:
            if clip.youtube:
                folder.mkdir(parents=True, exist_ok=True)
            scratch_dir = (TemporaryDirectory(prefix="video-section-", ignore_cleanup_errors=True)
                           if clip.youtube else nullcontext())
            for_export_errors = (OSError, ValueError, subprocess.SubprocessError)
            with scratch_dir as scratch:
                audio_only = all(output_format in AUDIO_FORMATS for output_format in formats)
                cached = self.session.cached_media(clip.youtube.video_id, audio_only=audio_only) if clip.youtube else None
                if clip.youtube and cached is None and ranges == clip.ranges(False):
                    if not self.youtube_runtime or not self.youtube_packages_ready:
                        raise ValueError("Перевірте залежності для завантаження з YouTube.")
                    progress.value = "Завантажую джерело YouTube у кеш…"
                    progress.update()
                    self.session.save(self.clips)
                    cached = await asyncio.to_thread(
                        self.session.cache_source, clip, self.youtube_runtime, binaries[0],
                        audio_only=audio_only,
                    )
                for start, end in ranges:
                    source = cached or clip.path
                    source_range = (start, end)
                    offset = 0
                    encode_timeout = None
                    segment_label = ""
                    if clip.youtube and cached is None:
                        if not self.youtube_runtime or not self.youtube_packages_ready:
                            raise ValueError("Перевірте залежності для завантаження з YouTube.")
                        end = end if end is not None else clip.duration / 1000
                        segment_label = f"{timecode(round(start * 1000))}–{timecode(round(end * 1000))}"
                        progress.value = f"YouTube · {segment_label}"
                        progress.update()
                        try:
                            source = await asyncio.to_thread(
                                download_youtube_section, clip.youtube.video_id, binaries[0],
                                self.youtube_runtime, Path(scratch), start, end, audio_only=audio_only,
                            )
                        except for_export_errors as error:
                            failures.append(f"{segment_label}: {cli_error(error)}")
                            finished += len(formats)
                            continue
                        source_range = (0.0, end - start)
                        offset = start
                        encode_timeout = max(90, 30 + 3 * (end - start))
                    for output_format in formats:
                        try:
                            paths = await asyncio.to_thread(
                                MediaSegmenter.split, source, folder, clip.export_prefix, None, [source_range],
                                output_format=output_format, binaries=binaries, timeline_offset=offset,
                                encode_timeout=encode_timeout,
                            )
                        except for_export_errors as error:
                            if not clip.youtube:
                                raise
                            failures.append(f"{segment_label} ({output_format.upper()}): {cli_error(error)}")
                        else:
                            saved.extend(paths)
                        finished += 1
                        progress.value = f"Оброблено: {finished} / {total}"
                        progress.update()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            title = "Експорт перервано"
            failures.append(cli_error(error))
        else:
            title = "Експорт завершено з помилками" if failures else "Експорт завершено"
        finally:
            processing.open = False
            processing.update()
            self.busy = False
            self.refresh()
        details = [path.name for path in saved]
        if failures:
            for failure in failures:
                logger.warning("Export failed source=%s details=%s",
                               clip.youtube.video_id if clip.youtube else "local", safe_detail(failure))
            if details:
                details.append("")
            details.extend(failures)
        elif not details:
            details.append("Усі файли вже є в папці.")
        self.show_message(title, "\n".join(details), folder=folder)

    def show_message(self, title, value, *, folder=None):
        actions = [ft.TextButton(content="Закрити", on_click=lambda _: self.page.pop_dialog())]
        if folder is not None:
            async def open_folder(_):
                await self.open_folder(folder)

            actions.insert(0, ft.TextButton(content="Відкрити папку", on_click=open_folder))
        self.page.show_dialog(ft.AlertDialog(
            title=label(title, size=17, bold=True),
            content=ft.Container(label(value, selectable=True), width=340),
            scrollable=True,
            actions=actions,
        ))


async def main(page: ft.Page, *, native_drop=False):
    await Editor(page, native_drop=native_drop).initialize()


if __name__ == "__main__":
    ft.run(main)
