@echo off
setlocal
cd /d "%~dp0"

set PY=python

"%PY%" -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onedir ^
  --windowed ^
  --name MOCR ^
  --hidden-import tencentcloud.common ^
  --hidden-import tencentcloud.common.credential ^
  --hidden-import tencentcloud.tmt.v20180321.tmt_client ^
  --hidden-import tencentcloud.tmt.v20180321.models ^
  --add-data "logo.png;." ^
  --icon "logo.ico" ^
  screenlingo_lite.py

if exist "dist\MOCR\MOCR.exe" (
  copy /Y "config.example.json" "dist\MOCR\config.json" >nul
  copy /Y "logo.png" "dist\MOCR\logo.png" >nul
  xcopy /E /I /Y "resources" "dist\MOCR\resources" >nul
)

echo.
echo Built: dist\MOCR\MOCR.exe
pause
