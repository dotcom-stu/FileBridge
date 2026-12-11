@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ===== FileBridge 安卓端打包（需已安装 Android Studio 或 JDK17 + Android SDK + Gradle）=====
call gradle assembleDebug
if exist app\build\outputs\apk\debug\app-debug.apk (
  copy /y app\build\outputs\apk\debug\app-debug.apk FileBridge.apk >nul
  echo 打包完成：%~dp0FileBridge.apk
) else (
  echo 打包失败，请查看上面的错误信息
)
pause
