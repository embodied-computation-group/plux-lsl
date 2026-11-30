@echo off
rem VAS ratings: the participant rates body sensations on visual analogue scales (full screen, mouse).
rem   vas_ratings.bat --participant 0007 --session 1 --set rest-body
rem   vas_ratings.bat                 a small dialog asks for participant, session and item set
rem Uses the same Python as the Physio Recorder (.venv, pythonw: no console window).
cd /d "%~dp0.."
if not exist ".venv\Scripts\pythonw.exe" (
  echo Python environment not found: %CD%\.venv\Scripts\pythonw.exe
  echo See README, "Setting up a new PC". Tell the researcher.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" vas_ratings.py %*
