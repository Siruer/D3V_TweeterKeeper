' D3V 20KHZ 白噪音开机自启脚本

Set WshShell = CreateObject("WScript.Shell")
strPath = WScript.ScriptFullName
strDir = Left(strPath, InStrRev(strPath, "\"))
audioFile = strDir & "20khz.wav"

' 使用完整路径创建WMP对象
Set wmp = CreateObject("WMPlayer.OCX")
wmp.URL = audioFile
wmp.settings.volume = 100
wmp.settings.autoStart = True
wmp.settings.setMode "loop", True
wmp.Controls.play

' 保持运行
Do While True
    WScript.Sleep 5000
Loop
