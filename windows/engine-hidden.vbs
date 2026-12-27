' colourMatik - the engine's keeper until 2.0.1; now it only starts the new one,
' keeper.py. Still here because the updaters of 2.0.1 and older end by starting
' this file, and so do the shortcuts they left (keeper.py then renews those).
Dim sh, fso, root, py
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
sh.CurrentDirectory = root
py = root & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(py) Then py = root & "\.venv\Scripts\python.exe"      ' (antivirus programs sometimes take pythonw away)
sh.Run """" & py & """ -I """ & root & "\windows\keeper.py""", 0, False
