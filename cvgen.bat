@echo off
setlocal enabledelayedexpansion
title cvgen - generateur de CV cible
cd /d "%~dp0"

echo.
echo   cvgen
echo   -----
echo.

rem --- Python present ? -----------------------------------------------------
where python >nul 2>nul
if errorlevel 1 (
  echo   [X] Python introuvable dans le PATH.
  echo       Installe Python 3.10 ou plus recent depuis python.org,
  echo       en cochant "Add python.exe to PATH" pendant l'installation.
  echo.
  pause
  exit /b 1
)

rem --- Dependances installees ? --------------------------------------------
python -c "import fpdf, pypdf, docx, dotenv" >nul 2>nul
if errorlevel 1 (
  echo   Premiere execution, installation des dependances...
  python -m pip install --quiet --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo   [X] L'installation a echoue. Lance a la main :
    echo       python -m pip install -r requirements.txt
    echo.
    pause
    exit /b 1
  )
  echo   Dependances installees.
  echo.
)

rem --- Corpus construit ? ---------------------------------------------------
if not exist "profile\corpus.txt" (
  echo   Corpus absent, extraction des CV sources...
  python -m cvgen ingest
  echo.
)

rem --- Configuration --------------------------------------------------------
python -m cvgen doctor
if errorlevel 1 (
  echo.
  echo   Des points sont a corriger ci-dessus, dans le fichier .env
  echo   Le tableau de bord s'ouvre quand meme, onglet Configuration.
  echo.
)

rem --- Ouverture du tableau de bord une fois le serveur pret ---------------
for /f "delims=" %%t in ('python -m cvgen token') do set CVGEN_TK=%%t
for /f "delims=" %%p in ('python -c "from cvgen.settings import load_config; print(load_config().port)"') do set CVGEN_PT=%%p

echo.
echo   Tableau de bord : http://127.0.0.1:!CVGEN_PT!/?token=!CVGEN_TK!
echo   Ferme cette fenetre pour arreter le serveur.
echo.

start "" /b cmd /c "timeout /t 3 /nobreak >nul & start "" "http://127.0.0.1:!CVGEN_PT!/?token=!CVGEN_TK!""

python -m cvgen serve

echo.
echo   Serveur arrete.
pause
