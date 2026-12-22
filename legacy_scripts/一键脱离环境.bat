@echo off
chcp 65001 >nul
cd /d "%~dp0.."
start "" pythonw -m focus_switch --trigger-now

