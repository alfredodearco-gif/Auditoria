@echo off
setlocal
set "AQUI=%~dp0"
if exist "%AQUI%.venv\listo" goto abrir
py -3 -m venv "%AQUI%.venv" || goto error
"%AQUI%.venv\Scripts\python.exe" -m pip install -r "%AQUI%requirements.txt" || goto error
type nul > "%AQUI%.venv\listo"
:abrir
"%AQUI%.venv\Scripts\python.exe" "%AQUI%app.py" %*
if errorlevel 1 pause
exit /b
:error
echo.
echo No se pudo instalar. Compruebe que Python 3.10 o superior este instalado y que haya conexion a internet.
pause
