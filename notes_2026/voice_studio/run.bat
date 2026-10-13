@echo off
setlocal enabledelayedexpansion


:: 1. Генеруємо випадковий ключ через Python
for /f "delims=" %%i in ('python -c "import secrets; print(secrets.token_urlsafe(32))"') do set OMNIVOICE_API_KEY=%%i
echo Generated OMNIVOICE_API_KEY is: %OMNIVOICE_API_KEY%


:: 2. Запуск Docker-контейнера
docker run -it --rm ^
  --name omnivoice ^
  --gpus all ^
  -p 127.0.0.1:3900:3900 ^
  -e OMNIVOICE_API_KEY=%OMNIVOICE_API_KEY% ^
  -v omnivoice_data:/app/omnivoice_data ^
  -v cache_huggingface:/root/.cache/huggingface ^
  ghcr.io/debpalash/omnivoice-studio:latest

pause
