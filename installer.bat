@echo off
rem Installe l'environnement Python du logiciel (a faire une seule fois).
cd /d "%~dp0"
python -m venv .venv || (echo Python 3.10+ est requis : https://www.python.org/downloads/ & pause & exit /b 1)
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
echo.
echo Installation terminee. Lancez le logiciel avec lancer.bat
pause
