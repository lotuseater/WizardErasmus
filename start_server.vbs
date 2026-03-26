Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus"
WshShell.Run "build\wizard_erasmus.exe --server-only --port 19750", 0, False
