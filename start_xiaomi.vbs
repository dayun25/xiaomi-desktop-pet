Option Explicit

Dim fso, shell, scriptDir, venvPythonW, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = scriptDir

venvPythonW = scriptDir & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(venvPythonW) Then
    cmd = """" & venvPythonW & """ -m app.main"
Else
    cmd = "uv run pythonw -m app.main"
End If

' Use window style 0 to suppress any console window
shell.Run cmd, 0, False
