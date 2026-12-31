@echo off
rem Runs Mirror from this folder, with the Python that came inside the EXE.
cd /d "%~dp0"
start "" "python\pythonw.exe" -m bssmacro
