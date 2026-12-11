@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Campus Numérique - Plateforme académique
chcp 65001 >nul

echo.
echo  ======================================================
echo       CAMPUS NUMÉRIQUE 1.4.0
echo  ======================================================
echo.

where py >nul 2>nul
if not errorlevel 1 (
  set "PYTHON_LAUNCHER=py -3"
) else (
  where python >nul 2>nul
  if errorlevel 1 goto no_python
  set "PYTHON_LAUNCHER=python"
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Preparation de l'environnement Python...
  %PYTHON_LAUNCHER% -m venv .venv
  if errorlevel 1 goto setup_error
) else (
  echo [1/3] Environnement Python deja present.
)

".venv\Scripts\python.exe" -c "import flask, pywebpush" >nul 2>nul
if errorlevel 1 (
  echo [2/3] Installation des dependances necessaires...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  if errorlevel 1 goto setup_error
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto setup_error
) else (
  echo [2/3] Dependances deja installees.
)

echo [3/3] Demarrage du campus...
echo.
echo Adresse locale : http://127.0.0.1:5000
echo Garde cette fenetre ouverte pendant l'utilisation.
echo Pour arreter le serveur, appuie sur Ctrl+C.
echo.
start "" /b ".venv\Scripts\python.exe" -c "import time,webbrowser; time.sleep(2); webbrowser.open('http://127.0.0.1:5000')"
".venv\Scripts\python.exe" app.py
if errorlevel 1 goto runtime_error
exit /b 0

:no_python
echo Python est introuvable. Installe Python depuis python.org puis relance ce fichier.
pause
exit /b 1

:setup_error
echo.
echo Impossible de preparer Python ou d'installer les dependances.
echo Verifie ta connexion Internet, puis relance ce fichier.
pause
exit /b 1

:runtime_error
echo.
echo Le serveur s'est arrete avec une erreur. Note le message affiche au-dessus.
pause
exit /b 1
