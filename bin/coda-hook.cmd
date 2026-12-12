@echo off
rem Coda Stop-hook launcher for Windows (Command Prompt / PowerShell hosts).
rem Finds Python 3.9+ via the `py` launcher or `python`. Always exits 0: Coda
rem must never break a session because of its own bug.
rem
rem NOT EXERCISED: written but never run on Windows. See docs/ADAPTERS.md.

where py >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    py -3 -I -S "%~dp0coda_hook_main.py"
    goto :done
)
where python >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    python -I -S "%~dp0coda_hook_main.py"
)
:done
rem Python exits 42 to mean "block via exit code 2"; anything else is swallowed.
if %ERRORLEVEL% EQU 42 exit /b 2
exit /b 0
