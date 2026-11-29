@echo off
REM ============================================================================
REM  BRAINPONG - start the station with the brain.   Wokwi must be running
REM  INSIDE VS Code (F1 > Wokwi: Start Simulator): the browser Wokwi has no
REM  serial port for the station.  Type shell commands (stats, quiet, loud,
REM  health) in the station's input box, not in Wokwi's terminal.
REM
REM  ubrain: looks for the wheel next to this repository, in
REM    ..\ubrain\wheels\   (C:\work\ubrain if this repo is C:\work\soc3050code)
REM  or takes the path from UBRAIN_WHEEL.  Without it: the table learner.
REM ============================================================================
setlocal
cd /d "%~dp0..\.."
set "WITH="
if defined UBRAIN_WHEEL set WITH=--with "%UBRAIN_WHEEL%"
if not defined WITH for %%W in ("%~dp0..\..\..\ubrain\wheels\ubrain-*-cp312-cp312-win_amd64.whl") do set WITH=--with "%%~fW"
if defined WITH (echo ubrain: %WITH%) else (echo ubrain wheel not found - using the table learner. See README_BRAINPONG.md)
REM --scale 7: the OLED copy is 896 x 448.  Too big for your screen?
REM   brainpong_station.bat --scale 5
echo Starting the station window (it may take a few seconds the first time)...
uv run %WITH% tools\station\station.py --view brainpong --scale 7 %*
set RC=%errorlevel%
if not "%RC%"=="0" (
  echo.
  echo The station stopped with error code %RC%. Send the text above to the team / Claude.
  exit /b %RC%
)
echo Station window closed.
