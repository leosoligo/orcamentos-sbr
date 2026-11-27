@echo off
rem Encerra o servidor do Consulta Referencias que roda em segundo plano.
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*app.servidor*' }; if ($p) { $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; 'Servidor encerrado.' } else { 'Servidor nao estava rodando.' }; Start-Sleep -Seconds 2"
