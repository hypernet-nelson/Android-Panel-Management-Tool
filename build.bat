@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo ====================================================
echo   Android Panel Management --- 打包成 exe
echo ====================================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 找不到 Python
    pause & exit /b 1
)
python -c "import PySide6" >nul 2>&1
if errorlevel 1 (
    echo [安裝] PySide6...
    python -m pip install PySide6
)
python -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo [安裝] PyInstaller...
    python -m pip install pyinstaller
)

tasklist /FI "IMAGENAME eq AndroidPanelManagement.exe" | find /I "AndroidPanelManagement.exe" >nul
if not errorlevel 1 (
    echo [ERROR] AndroidPanelManagement.exe 正在執行，請先關閉再打包（否則 dist 會被刪一半）
    pause & exit /b 1
)
rem 打包版的設備清單 config.json 在 exe 旁，重新打包前先備份
if exist dist\AndroidPanelManagement\config.json copy /y dist\AndroidPanelManagement\config.json config.dist-backup.json >nul
if exist build rmdir /s /q build
if exist dist\AndroidPanelManagement rmdir /s /q dist\AndroidPanelManagement
if not exist release mkdir release

echo [打包] 開始打包...
python -m PyInstaller --noconfirm --clean ^
    --onedir --windowed ^
    --name "AndroidPanelManagement" ^
    --distpath dist --workpath build --specpath build ^
    --paths src ^
    --add-data "%~dp0resources\adb;adb" ^
    --add-data "%~dp0resources\scrcpy;scrcpy" ^
    --add-data "%~dp0resources\web;web" ^
    --add-data "%~dp0resources\guide;guide" ^
    --add-data "%~dp0resources\icon;icon" ^
    --icon "%~dp0resources\icon\app.ico" ^
    --exclude-module tkinter ^
    --exclude-module numpy ^
    --exclude-module PIL ^
    --exclude-module PySide6.QtWebEngineCore ^
    --exclude-module PySide6.QtWebEngineWidgets ^
    --exclude-module PySide6.QtQml ^
    --exclude-module PySide6.QtQuick ^
    --exclude-module PySide6.Qt3DCore ^
    --exclude-module PySide6.QtMultimedia ^
    --exclude-module PySide6.QtPdf ^
    --exclude-module PySide6.QtCharts ^
    --exclude-module PySide6.QtDataVisualization ^
    src\panel_app.py
if errorlevel 1 (
    echo [ERROR] 打包失敗
    pause & exit /b 1
)

copy /y THIRD_PARTY_NOTICES.md dist\AndroidPanelManagement\ >nul
echo [ZIP] 壓縮...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\AndroidPanelManagement' -DestinationPath 'release\AndroidPanelManagement.zip' -Force"
python tools\make_version_json.py
if exist config.dist-backup.json (
    move /y config.dist-backup.json dist\AndroidPanelManagement\config.json >nul
    echo [還原] dist 的 config.json
)

echo.
echo ====================================================
echo   完成！
echo   輸出: dist\AndroidPanelManagement\AndroidPanelManagement.exe
echo   ZIP : release\AndroidPanelManagement.zip
echo   發佈：把 release 裡的 zip 與 version.json 複製到更新來源資料夾
echo ====================================================
pause
