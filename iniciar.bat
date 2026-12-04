@echo off
rem Abre o Consulta Referencias em http://localhost:8000
rem Se o servidor ainda nao estiver rodando (inicio automatico), inicia em segundo plano.
rem Acesso pelo celular/notebook (Tailscale): http://<nome-deste-pc>:8000
cd /d "%~dp0"
if not exist "%USERPROFILE%\.consultareferencias\venv\Scripts\pythonw.exe" (
  echo Ambiente Python nao encontrado em %USERPROFILE%\.consultareferencias\venv
  echo Crie com:  py -m venv "%USERPROFILE%\.consultareferencias\venv"  e  pip install -r requirements.txt
  pause
  exit /b 1
)
netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul
if errorlevel 1 (
  wscript.exe "%~dp0servidor_oculto.vbs"
  ping -n 4 127.0.0.1 >nul
)
start "" http://localhost:8000/ConsultaReferencias
