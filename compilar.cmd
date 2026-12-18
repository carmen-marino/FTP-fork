@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHON=python"
if not "%~1"=="" set "PYTHON=%~1"
set "PYINSTALLER_CONFIG_DIR=%CD%\.build\pyinstaller-cache"
rem Comprueba Tcl/Tk antes de empaquetar la interfaz.
"%PYTHON%" -c "import tkinter; tkinter.Tcl()"
if not errorlevel 1 "%PYTHON%" -m PyInstaller --clean --noconfirm --onefile --windowed --name EnvioFTP --workpath .build\pyinstaller --distpath dist --specpath .build envio_ftp.py
set "RESULTADO=%errorlevel%"
popd
exit /b %RESULTADO%
