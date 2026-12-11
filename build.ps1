# Build BeamingLYT.exe (PyInstaller, one folder, no console), self-check it, install it per-user,
# add a Start Menu shortcut and start it with Windows (tray). Re-run after code changes.
# Usage: .\build.ps1            (quit a running BeamingLYT first: its files are locked while it runs)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".\.venv\Scripts\python"
$dest = "$env:LOCALAPPDATA\Programs\BeamingLYT"
$exe = "$dest\BeamingLYT.exe"

& $py -m pip install -q pyinstaller
New-Item -ItemType Directory -Force build | Out-Null
& $py -c "import app; app.tray_image().save('build/icon.ico', sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])"
& $py -m PyInstaller --noconfirm --clean --windowed --name BeamingLYT --icon build/icon.ico `
    --collect-data soundcard --collect-submodules winrt app.py
if ($LASTEXITCODE) { throw "pyinstaller failed" }

$check = Start-Process dist\BeamingLYT\BeamingLYT.exe --check -Wait -PassThru
if ($check.ExitCode) { throw "self-check failed: see $env:APPDATA\beaminglyt.log" }

if (Get-Process BeamingLYT -ErrorAction SilentlyContinue) { throw "BeamingLYT is running: Quit it from the tray, then re-run" }
if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
Copy-Item -Recurse dist\BeamingLYT $dest

$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut("$env:APPDATA\Microsoft\Windows\Start Menu\Programs\BeamingLYT.lnk")
$lnk.TargetPath = $exe
$lnk.WorkingDirectory = $dest
$lnk.Save()
Set-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Run BeamingLYT "`"$exe`" --tray"
"installed $exe (Start Menu: BeamingLYT, starts with Windows)"
