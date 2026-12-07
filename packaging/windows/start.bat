@echo off
chcp 65001 > nul
setlocal
set "CONFLUXIUS_CONFIG_DIR=%~dp0config"
set "CONFLUXIUS_DATA_DIR=%~dp0data"
if not exist "%CONFLUXIUS_CONFIG_DIR%" mkdir "%CONFLUXIUS_CONFIG_DIR%"
if not exist "%CONFLUXIUS_DATA_DIR%" mkdir "%CONFLUXIUS_DATA_DIR%"
echo confluxius startet. Beenden Sie es mit Strg+C oder durch Schließen dieses Fensters.
echo Den Einmalcode für die Ersteinrichtung finden Sie in "%CONFLUXIUS_DATA_DIR%\setup-code.txt".
start "" cmd /c "timeout /t 6 /nobreak > nul && start http://127.0.0.1:8470/"
"%~dp0python\python.exe" -m confluxius
echo.
echo confluxius wurde beendet.
pause
