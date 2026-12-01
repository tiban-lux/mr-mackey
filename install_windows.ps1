# Mr. Mackey (formerly SyllaAI) - installer for Windows.   Start: double-click install_windows.cmd
# Creates %USERPROFILE%\.syllaai\{code,venv,bin}, runs the setup, schedules the hourly run + the background service
# (Task Scheduler, no windows popping up), puts "Mr. Mackey" on the Desktop. Running it again = update (settings + data kept).
$ErrorActionPreference = "Stop"
$Src = Split-Path -Parent $MyInvocation.MyCommand.Path
$App = Join-Path $env:USERPROFILE ".syllaai"

function Say($m) { Write-Host "`n$m" -ForegroundColor Cyan }
function Ok($m) { Write-Host "OK  $m" -ForegroundColor Green }
function Pause-End { if (-not $env:SYLLAAI_NOPAUSE) { Read-Host "Press Enter to close" | Out-Null } }
function Fail($m) { Write-Host "`nX  $m" -ForegroundColor Red; Pause-End; exit 1 }

Say "Mr. Mackey - installation"

# 1) Python 3.9+ ---------------------------------------------------------------------------------------------
$Py = $null
foreach ($c in @("py -3", "python", "python3")) {
    $parts = $c.Split(" "); $exe = $parts[0]; $pre = @($parts | Select-Object -Skip 1)
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    try {
        $v = & $exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2])"
        if ($LASTEXITCODE -eq 0 -and "$v".Trim() -match '^3\.(\d+)$' -and [int]$Matches[1] -ge 9) {
            $Py = ("" + (& $exe @pre -c "import sys; print(sys.executable)")).Trim(); break
        }
    } catch { }
}
if (-not $Py) {
    Write-Host "Python 3.9+ is missing."
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        if ((Read-Host "Install Python 3.12 now with winget? (y/n)") -eq "y") {
            winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements
            Write-Host "Python installed. Close this window and start install_windows.cmd again."; Pause-End; exit 0
        }
    }
    Fail "Install Python from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then start this installer again."
}
Ok "Python: $Py"

# 2) Claude Code -------------------------------------------------------------------------------------------
$Claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
if (-not $Claude) {
    foreach ($p in @("$env:USERPROFILE\.local\bin\claude.exe", "$env:APPDATA\npm\claude.cmd")) { if (Test-Path $p) { $Claude = $p; break } }
}
if ($Claude) { Ok "Claude Code: $Claude" }
else {
    Write-Host "!  Claude Code not found. Install in PowerShell:  irm https://claude.ai/install.ps1 | iex" -ForegroundColor Yellow
    Write-Host "   then run 'claude' once and log in (/login). Mr. Mackey runs without it, but understands nothing." -ForegroundColor Yellow
}

# 3) Program + own Python environment -----------------------------------------------------------------------
New-Item -ItemType Directory -Force "$App\bin" | Out-Null
# every install/update gets its own folder: a run that is busy right now finishes with the old version and
# nothing has to be deleted while Windows still uses it. Old folders are removed at the end once they are free.
$Code = "$App\code-" + (Get-Date -Format "yyyyMMdd-HHmmss")
New-Item -ItemType Directory -Force $Code | Out-Null
Copy-Item -Recurse "$Src\syllaai" "$Code\syllaai"
Copy-Item "$Src\requirements.txt" "$Code\"
Get-ChildItem -Path $Code -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
$VPy = "$App\venv\Scripts\python.exe"; $VPyw = "$App\venv\Scripts\pythonw.exe"
if (-not (Test-Path $VPy)) { & $Py -m venv "$App\venv"; if ($LASTEXITCODE) { Fail "Could not create the Python environment." } }
& $VPy -m pip install --quiet --upgrade pip
& $VPy -m pip install --quiet -r "$Code\requirements.txt"
if ($LASTEXITCODE) { Fail "Packages could not be installed (internet connection?)." }
Ok "Program installed: $App"

# command 'syllaai' in every new terminal
$cmd = "@echo off`r`nset PYTHONIOENCODING=utf-8`r`ncd /d `"$Code`"`r`n`"$VPy`" -m syllaai %*`r`n"
[IO.File]::WriteAllText("$App\bin\syllaai.cmd", $cmd)
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not ($userPath -split ";" | Where-Object { $_ -eq "$App\bin" })) {
    [Environment]::SetEnvironmentVariable("Path", ($(if ($userPath) { "$userPath;" } else { "" }) + "$App\bin"), "User")
}
$env:Path = "$env:Path;$App\bin"

# 4) Setup (interactive) -----------------------------------------------------------------------------------
$fresh = $false
if (-not (Test-Path "$App\config.json")) {
    Say "Setup - about 5 minutes"
    & "$App\bin\syllaai.cmd" setup
    $fresh = $true
} else { Ok "Already set up ($App\config.json) - setup skipped. Run again: syllaai setup" }
if (-not (Test-Path "$App\config.json")) { Fail "Setup was not finished - start this installer again." }
$conf = Get-Content "$App\config.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$role = if ($conf.extra -and $conf.extra.rolle) { $conf.extra.rolle } else { "haupt" }

# 4b) Claude Code really there AND logged in? (not on a view-only device) ----------------------------------
# Before, the installer only warned and went on: the dashboard came up, but nothing was ever understood.
if ($role -ne "zweit") {
    while ($true) {
        & "$App\bin\syllaai.cmd" doctor --claude
        if ($LASTEXITCODE -eq 0) { break }
        Write-Host ""
        Write-Host "   Without Claude Code, Mr. Mackey shows your Canvas data but understands nothing" -ForegroundColor Yellow
        Write-Host "   (no course rules, no study cards, no group projects)." -ForegroundColor Yellow
        if ($env:SYLLAAI_NOPAUSE) { Write-Host "   Fix it later and check with: syllaai doctor"; break }
        Write-Host "   Open a SECOND PowerShell window, do the step above there, then come back to this window."
        $ans = Read-Host "   Press Enter to check again - or type s and Enter to go on without Claude"
        if ($ans -eq "s") { break }
    }
}

# 5) Hourly run 7:05-22:05 + background service at login (no console windows) ------------------------------
$set = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
if ($role -ne "zweit") {
    $trig = New-ScheduledTaskTrigger -Daily -At "07:05"
    $trig.Repetition = (New-ScheduledTaskTrigger -Once -At "07:05" -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Hours 15)).Repetition
    $act = New-ScheduledTaskAction -Execute $VPyw -Argument "-m syllaai run" -WorkingDirectory $Code
    Register-ScheduledTask -TaskName "SyllaAI Lauf" -Action $act -Trigger $trig -Settings $set -Force `
        -Description "SyllaAI: hourly run (Canvas + AI), 7:05-22:05" | Out-Null
    Ok "Hourly run scheduled (7:05-22:05; a Mac runs at :35, so devices take turns; log: $App\lauf.log)"
} else {
    Unregister-ScheduledTask -TaskName "SyllaAI Lauf" -Confirm:$false -ErrorAction SilentlyContinue
    Ok "View-only device: no own run (the main device fetches Canvas + runs the AI)"
}
$set2 = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 3650) -MultipleInstances IgnoreNew
$act2 = New-ScheduledTaskAction -Execute $VPyw -Argument "-m syllaai dienst" -WorkingDirectory $Code
Register-ScheduledTask -TaskName "SyllaAI Dienst" -Action $act2 -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) `
    -Settings $set2 -Force -Description "SyllaAI: background service for the app (starts at login, restarts after updates)" | Out-Null
Stop-ScheduledTask -TaskName "SyllaAI Dienst" -ErrorAction SilentlyContinue
for ($i = 0; $i -lt 5; $i++) {     # app + service of ANY earlier version (also another Python) - never a running hourly run
    $old = @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -match "-m syllaai (app|dienst)" })
    if ($old.Count -eq 0) { break }
    $old | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
}
Start-ScheduledTask -TaskName "SyllaAI Dienst"
Ok "Background service running (starts automatically at login)"

# 6) Desktop icon --------------------------------------------------------------------------------------------
$desk = [Environment]::GetFolderPath("Desktop")
$ws = New-Object -ComObject WScript.Shell
Remove-Item "$desk\SyllaAI.lnk" -ErrorAction SilentlyContinue   # old shortcut name
$lnk = $ws.CreateShortcut("$desk\Mr. Mackey.lnk")
$lnk.TargetPath = $VPyw; $lnk.Arguments = "-m syllaai app"; $lnk.WorkingDirectory = $Code
Copy-Item "$Code\syllaai\assets\icon.ico" "$App\syllaai.ico" -Force
$lnk.IconLocation = "$App\syllaai.ico"; $lnk.Description = "Mr. Mackey"
$lnk.Save()
Ok "App: double-click Mr. Mackey on the Desktop"

# 7) First run in the background (only for a new setup / no data yet) ------------------------------------------
$lage = Join-Path $conf.data_dir "_system\lage.json"
if ($role -ne "zweit" -and ($fresh -or -not (Test-Path $lage))) {
    Start-Process -FilePath $VPyw -ArgumentList "-m syllaai run --ki-minuten 60" -WorkingDirectory $Code -WindowStyle Hidden
    Say "First run started in the background: Canvas + Claude read all your courses (20-60 min the first time)."
    Write-Host "The app shows 'preparing your data' until then and refreshes by itself. Progress: syllaai status"
}
# remove older versions that are no longer in use (a busy one stays until the next update)
Get-ChildItem -Path $App -Directory | Where-Object { $_.Name -match '^code(-\d{8}-\d{6}|\.new)?$' -and $_.FullName -ne $Code } |
    ForEach-Object { try { Remove-Item -Recurse -Force $_.FullName -ErrorAction Stop } catch { } }
Start-Sleep -Seconds 4
Start-Process -FilePath $VPyw -ArgumentList "-m syllaai app" -WorkingDirectory $Code
Say "Done. Mr. Mackey opens now - later: double-click Mr. Mackey on the Desktop. You can close this window."
Pause-End
