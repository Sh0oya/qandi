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

rem --- Ouverture du tableau de bord une fois le serveur pret ---------------
rem
rem  PLUS DE JETON DANS L'URL, ET PLUS DE `cvgen token`. Il n'y a plus un secret
rem  unique affiche au demarrage : il y a des comptes. Le navigateur s'ouvre sur
rem  l'ecran de connexion, et c'est la session qui decide de la suite.
rem
rem  `doctor` et `ingest` ne sont plus lances ici : ils demandent maintenant un
rem  compte et un mot de passe, ce qu'un lanceur ne doit pas reclamer avant meme
rem  d'avoir ouvert la fenetre.
for /f "delims=" %%p in ('python -c "from cvgen.settings import load_config; print(load_config().port)"') do set CVGEN_PT=%%p

echo.
echo   Qandi : http://127.0.0.1:!CVGEN_PT!/entrer
echo   Ferme cette fenetre pour arreter le serveur.
echo.

start "" /b cmd /c "timeout /t 3 /nobreak >nul & start "" "http://127.0.0.1:!CVGEN_PT!/entrer""

python -m cvgen serve

echo.
echo   Serveur arrete.
pause
