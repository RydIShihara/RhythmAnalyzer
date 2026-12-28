@echo off
cd /d "%~dp0"
python start_web.py
if errorlevel 1 pause
