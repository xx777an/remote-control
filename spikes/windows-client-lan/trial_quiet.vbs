Option Explicit
If WScript.Arguments.Count <> 1 Then WScript.Quit 2
Dim shell, rc
Set shell = CreateObject("WScript.Shell")
rc = shell.Run("powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand " & WScript.Arguments(0), 0, True)
WScript.Quit rc
