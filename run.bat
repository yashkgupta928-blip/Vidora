@echo off
rem Starts Vidora on Windows. Double-click it, or pass links: run.bat "https://..."
setlocal
cd /d "%~dp0"
set "PY="
set "PYW="
where py >nul 2>nul
if not errorlevel 1 (
  set "PY=py -3"
  set "PYW=pyw -3"
) else (
  where python >nul 2>nul
  if not errorlevel 1 (
    set "PY=python"
    set "PYW=pythonw"
  )
)
if not defined PY (
  echo Python 3 was not found. Install it from https://www.python.org/downloads/ and tick "tcl/tk" in the installer.
  pause
  exit /b 1
)
%PY% -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if errorlevel 1 (
  echo Vidora needs Python 3.9 or newer.
  pause
  exit /b 1
)
%PY% -c "import tkinter" >nul 2>nul
if errorlevel 1 (
  echo Tkinter is missing. Reinstall Python and make sure the "tcl/tk and IDLE" option is ticked.
  pause
  exit /b 1
)
rem pyw opens the window without a black console behind it.
start "" %PYW% vidora.py %*
