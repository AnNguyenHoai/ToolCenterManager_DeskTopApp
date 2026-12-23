@echo off
chcp 65001 >nul
cd /d "%~dp0.."
py -3 trial\trial.py start
if errorlevel 1 pause
