Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "D:\Hybrid Agent\personal-ai-os"
sh.Run "cmd /c ""D:\Hybrid Agent\personal-ai-os\run-local.cmd""", 0, True
