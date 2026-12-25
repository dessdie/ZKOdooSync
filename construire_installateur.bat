@echo off
rem Fabrique dist\ZKOdooSync.exe puis l'installateur dist\ZKOdooSync-Setup-1.6.0.exe
cd /d "%~dp0"
.venv\Scripts\python -m pip install -q pyinstaller pillow tzdata pystray || goto :err
.venv\Scripts\python assets\make_logo.py || goto :err
.venv\Scripts\pyinstaller --noconfirm --clean --onefile --windowed --name ZKOdooSync ^
  --icon assets\logo.ico --version-file packaging\version_info.txt ^
  --add-data "assets\logo.ico;assets" --add-data "assets\logo_256.png;assets" --add-data "assets\logo_64.png;assets" ^
  --collect-data tzdata --hidden-import pystray._win32 main.py || goto :err

set ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" (echo Inno Setup 6 introuvable : https://jrsoftware.org/isdl.php & goto :err)
"%ISCC%" packaging\installer.iss || goto :err
echo.
echo Installateur pret : dist\ZKOdooSync-Setup-1.6.0.exe
exit /b 0
:err
echo ECHEC de la construction.
exit /b 1
