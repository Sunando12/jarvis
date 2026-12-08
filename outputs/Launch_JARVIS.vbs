' Double-click this file to start J.A.R.V.I.S. with its configured Python 3.11 runtime.
Option Explicit

Dim shell, files, projectRoot, pythonw, launcher, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
' Ensure Windows Speech receives a normal interactive-session identity.
shell.Environment("PROCESS")("SESSIONNAME") = "Console"

projectRoot = files.GetParentFolderName(files.GetParentFolderName(WScript.ScriptFullName))
pythonw = "C:\Users\Sunando Acharya\AppData\Local\Programs\Python\Python311\pythonw.exe"
launcher = projectRoot & "\outputs\Start_JARVIS.pyw"

If Not files.FileExists(pythonw) Then
    MsgBox "Python 3.11 (pythonw.exe) was not found at:" & vbCrLf & pythonw, vbCritical, "J.A.R.V.I.S. launch failed"
    WScript.Quit 1
End If
If Not files.FileExists(launcher) Then
    MsgBox "J.A.R.V.I.S. launcher was not found at:" & vbCrLf & launcher, vbCritical, "J.A.R.V.I.S. launch failed"
    WScript.Quit 1
End If

command = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & launcher & Chr(34)
shell.Run command, 0, False
