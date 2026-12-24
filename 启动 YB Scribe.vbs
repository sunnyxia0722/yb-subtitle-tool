Option Explicit
Dim sh, fso, base, py, script, cmd
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
base = fso.GetParentFolderName(WScript.ScriptFullName)
py = base & "\runtime\python.exe"
script = base & "\core\internal-gui.py"
If Not fso.FileExists(py) Then
  MsgBox "ERROR: bundled Python not found. Please keep this whole folder intact.", 16, "YB Scribe"
  WScript.Quit 1
End If
cmd = """" & py & """ """ & script & """"
sh.Run cmd, 0, False
