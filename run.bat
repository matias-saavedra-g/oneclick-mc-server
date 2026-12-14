@echo off
:: One-Click Minecraft Server launcher (Windows)
:: Creates a private Python environment (.venv) on first run, installs the
:: TUI dependency and opens the launcher. Extra arguments are passed through,
:: e.g.  run.bat doctor   run.bat backup   run.bat update
setlocal EnableExtensions
cd /d "%~dp0"
title MT Server
chcp 65001 >nul

set "VENV=.venv"
set "VPY=%VENV%\Scripts\python.exe"

if exist "%VPY%" goto :deps

:: ---- find Python 3.9+ ------------------------------------------------------
set "PY="
where py >nul 2>&1 && py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY (
    where python >nul 2>&1 && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo Python 3.9 or newer was not found.
    where winget >nul 2>&1 || goto :nopython
    choice /C YN /M "Install Python 3.13 now with winget"
    if errorlevel 2 goto :nopython
    winget install -e --id Python.Python.3.13 --scope user --accept-package-agreements --accept-source-agreements
    echo.
    echo Python was installed. Close this window and run run.bat again.
    pause
    exit /b 0
)

echo Creating Python environment...
%PY% -m venv "%VENV%"
if errorlevel 1 (
    echo Could not create the Python environment.
    pause
    exit /b 1
)

:deps
:: Reinstall dependencies when requirements.txt changes.
set "REQHASH="
for /f "skip=1 delims=" %%H in ('certutil -hashfile requirements.txt SHA256 2^>nul') do if not defined REQHASH set "REQHASH=%%H"
set "OLDHASH="
if exist "%VENV%\.requirements.sha" set /p OLDHASH=<"%VENV%\.requirements.sha"
if not "%REQHASH%"=="%OLDHASH%" (
    echo Installing launcher dependencies...
    "%VPY%" -m pip install --disable-pip-version-check -q --upgrade pip
    "%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt
    if errorlevel 1 (
        echo Dependency installation failed. Check your internet connection.
        pause
        exit /b 1
    )
    >"%VENV%\.requirements.sha" echo %REQHASH%
)

"%VPY%" -m mc_launcher %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%

:nopython
echo Install Python from https://www.python.org/downloads/ (tick "Add python.exe to PATH")
echo or from the Microsoft Store, then run run.bat again.
pause
exit /b 1
