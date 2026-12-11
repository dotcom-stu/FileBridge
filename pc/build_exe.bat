@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ===== FileBridge 电脑端打包 =====
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% -m pip install --upgrade pyinstaller
%PY% -m PyInstaller --noconfirm --onefile --windowed --name FileBridge filebridge_pc.py
echo.
echo 打包完成：%~dp0dist\FileBridge.exe
pause
