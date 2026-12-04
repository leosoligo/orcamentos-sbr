' Inicia o Consulta Referencias em segundo plano (sem janela).
' Usado pelo inicio automatico do Windows; para abrir no navegador use iniciar.bat.
' A tarefa agendada roda este arquivo a cada 5 min: se a porta 8000 ja estiver ouvindo, nao faz nada.
Set sh = CreateObject("WScript.Shell")
If sh.Run("cmd /c netstat -ano -p TCP | findstr /R /C:"":8000 .*LISTENING"" >nul", 0, True) = 0 Then WScript.Quit
pasta = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
py = sh.ExpandEnvironmentStrings("%USERPROFILE%") & "\.consultareferencias\venv\Scripts\pythonw.exe"
sh.CurrentDirectory = pasta
sh.Run """" & py & """ -m app.servidor", 0, False
