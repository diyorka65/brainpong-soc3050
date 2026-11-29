@echo off
REM ============================================================================
REM  BRAINPONG - every test on the PC, no Wokwi:
REM    1. host\run.bat            app.c alone: 31 checks
REM    2. test_brainpong.py       real app.c vs. the real brain, and the view
REM  Needs gcc on PATH (WinLibs / MinGW) and uv.  Exit code 0 = all passed.
REM ============================================================================
setlocal
call "%~dp0host\run.bat"
if errorlevel 1 (echo. & echo HOST TESTS FAILED & exit /b 1)
cd /d "%~dp0..\.."
set "WITH="
if defined UBRAIN_WHEEL set WITH=--with "%UBRAIN_WHEEL%"
if not defined WITH for %%W in ("%~dp0..\..\..\ubrain\wheels\ubrain-*-cp312-cp312-win_amd64.whl") do set WITH=--with "%%~fW"
uv run %WITH% tools\station\test_brainpong.py %*
exit /b %errorlevel%
