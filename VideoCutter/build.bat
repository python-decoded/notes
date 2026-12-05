@echo off
setlocal
set "BUILD_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%BUILD_PYTHON%" set "BUILD_PYTHON=python"

"%BUILD_PYTHON%" "%~dp0build_desktop.py" %*
exit /b %errorlevel%
