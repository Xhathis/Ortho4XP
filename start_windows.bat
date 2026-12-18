@echo off
rem Run from this folder, whatever the shortcut's "Start in" (#228).
cd /d "%~dp0"
call venv\Scripts\activate.bat

python Ortho4XP.py
