Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus"
WshShell.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""scripts\start_wizard.ps1"" -BridgeOnly", 0, False
