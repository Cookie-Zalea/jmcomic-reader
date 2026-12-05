$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath('Desktop')
$target = Join-Path $root '.venv\Scripts\pythonw.exe'
$icon = Join-Path $root 'assets\icon.ico'
$lnkPath = Join-Path $desktop 'JMComic 阅读器.lnk'

if (-not (Test-Path $target)) {
    Write-Host '还没有 .venv，请先运行 install.bat。'
    exit 1
}

$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($lnkPath)
$lnk.TargetPath = $target
$lnk.Arguments = '"app.py"'
$lnk.WorkingDirectory = $root
$lnk.IconLocation = $icon
$lnk.Description = 'JMComic 双页阅读器'
$lnk.WindowStyle = 1
$lnk.Save()
Write-Host "已创建快捷方式：$lnkPath"
