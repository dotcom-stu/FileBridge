@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul && (py filebridge_pc.py) || (python filebridge_pc.py)
