' Inicia o Consulta Referencias em segundo plano (sem janela).
' Usado pelo inicio automatico do Windows; para abrir no navegador use iniciar.bat.
Set sh = CreateObject("WScript.Shell")
pasta = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
py = sh.ExpandEnvironmentStrings("%USERPROFILE%") & "\.consultareferencias\venv\Scripts\pythonw.exe"
sh.CurrentDirectory = pasta
sh.Run """" & py & """ -m app.servidor", 0, False
