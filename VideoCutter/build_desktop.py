"""Build the desktop client with native file drops enabled."""
from importlib.util import find_spec
import platform
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory


def build(*, onefile: bool = False) -> None:
    target = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}.get(platform.system())
    if target is None:
        raise SystemExit("This operating system does not support the desktop build.")
    if find_spec("flet_cli") is None:
        raise SystemExit('Install the build tools with: python -m pip install "flet[cli]==0.85.0"')
    package = Path(__file__).resolve().parent
    output = package / "dist" / target
    if onefile:
        if target != "windows":
            raise SystemExit("The single-file executable build is supported on Windows.")
        output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="pack-", dir=output.parent) as directory:
            subprocess.run(
                [sys.executable, "-m", "flet.cli", "pack", str(package / "__main__.py"),
                 "--name", "VideoCutter",
                 f"--pyinstaller-build-args=--paths={package.parent}",
                 "--pyinstaller-build-args=--hidden-import=VideoCutter.__main__",
                 "--pyinstaller-build-args=--collect-all=yt_dlp",
                 "--pyinstaller-build-args=--collect-all=yt_dlp_ejs"],
                cwd=directory, check=True,
            )
            executable = Path(directory) / "dist" / "VideoCutter.exe"
            try:
                executable.replace(output / executable.name)
            except PermissionError:
                with NamedTemporaryFile(
                    prefix="VideoCutter-", suffix=".exe", dir=output, delete=False,
                ) as destination:
                    alternate = Path(destination.name)
                shutil.copy2(executable, alternate)
                print(f"Saved updated build to {alternate}")
        return
    with TemporaryDirectory(prefix="video-cutter-build-") as directory:
        source = Path(directory)
        (source / "VideoCutter").mkdir()
        for file in ("__init__.py", "__main__.py", "workspace.py", "youtube_source.py",
                     "session_state.py", "diagnostics.py", "media_segmenter.py"):
            shutil.copy2(package / file, source / "VideoCutter" / file)
        requirements = (package / "requirements.txt").read_text(encoding="utf-8")
        (source / "requirements.txt").write_text(
            requirements.replace("flet[desktop]", "flet").strip()
            + "\nflet-dropzone==0.4.0\n", encoding="utf-8",
        )
        (source / "__main__.py").write_text(
            "import flet as ft\n"
            "from VideoCutter.__main__ import main\n\n"
            "async def desktop(page):\n"
            "    await main(page, native_drop=True)\n\n"
            "ft.run(desktop)\n",
            encoding="utf-8",
        )
        subprocess.run(
            [sys.executable, "-m", "flet.cli", "build", target, str(source),
             "--project", "videocutter", "--artifact", "VideoCutter", "--product", "VideoCutter",
             "--output", str(output)],
            check=True,
        )


if __name__ == "__main__":
    from argparse import ArgumentParser

    parser = ArgumentParser()
    parser.add_argument("--onefile", action="store_true", help="Build a single Windows executable.")
    build(onefile=parser.parse_args().onefile)
