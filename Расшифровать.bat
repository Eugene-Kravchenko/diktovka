@echo off
chcp 65001 >nul
title Расшифровка аудио

if "%~1"=="" (
    echo.
    echo   Перетащи аудио- или видеофайл мышкой на этот значок.
    echo.
    pause
    exit /b 1
)

echo.
python "%~dp0transcribe.py" %*
echo.
pause
