@echo off
rem Opens Coconut. The first start installs its only requirement, Qt, into
rem build\qt-deps. The emulator itself has to be built before, see README.md
setlocal
cd /d "%~dp0"
where python >nul 2>nul || (
    echo Python 3.10 or newer is needed: https://www.python.org/downloads/
    pause
    exit /b 1
)
set "PYTHONPATH=%~dp0frontend;%~dp0build\qt-deps"
python -c "import PySide6.QtSvg" >nul 2>nul || (
    echo Installing Qt. This is needed only once.
    python -m pip install --upgrade --target build\qt-deps -r frontend\requirements.txt || (
        pause
        exit /b 1
    )
)
start "" pythonw -m coconut
