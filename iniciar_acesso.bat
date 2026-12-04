@echo off
rem Define o usuario e a senha de acesso do Consulta Referencias
cd /d "%~dp0"
"%USERPROFILE%\.consultareferencias\venv\Scripts\python.exe" -m app.acesso
pause
