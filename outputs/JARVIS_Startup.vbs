' Installed into the current user's Windows Startup folder by setup.
Option Explicit

Dim shell, files, pythonw, launcher, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
' Ensure the hidden Python child inherits an interactive audio session.
shell.Environment("PROCESS")("SESSIONNAME") = "Console"

pythonw = "C:\Users\Sunando Acharya\AppData\Local\Programs\Python\Python311\pythonw.exe"
launcher = "C:\Users\Sunando Acharya\Documents\Codex\2026-11-24\act-as-an-mit-level-systems\outputs\Start_JARVIS.pyw"

If files.FileExists(pythonw) And files.FileExists(launcher) Then
    ' Give the Windows audio stack and local Ollama service time to initialize.
    WScript.Sleep 10000
    command = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & launcher & Chr(34)
    shell.Run command, 0, False
End If
