# Keeps buildrival.com up from this PC: the web app on 8810 and the Cloudflare Tunnel "buildrival".
#   site.ps1            run the keeper (the logon task does this, hidden)
#   site.ps1 -Install   register the Windows task "BuildRival site" to run the keeper at logon
#   site.ps1 -Remove    delete that task (the app and tunnel keep running until stopped or logoff)
# Every minute it starts the app if nothing listens on 8810, then checks that a visitor from
# outside gets 401 from /api/items before the tunnel may run. If that check fails it stops the tunnel.
# The tunnel settings are in %USERPROFILE%\.cloudflared\config.yml. Log: data\site.log.
param([switch]$Install, [switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'BuildRival site'
$Root = $PSScriptRoot
$Port = 8810

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    "Removed '$name'."
    return
}

if ($Install) {
    $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $action = New-ScheduledTaskAction -Execute $ps `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Root\site.ps1`"" -WorkingDirectory $Root
    $atLogon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $atLogon -Settings $settings -Force `
        -Description 'Keeps the BuildRival web app (8810) and its Cloudflare Tunnel running.' | Out-Null
    "Scheduled '$name' to start at logon. Start it now with: Start-ScheduledTask -TaskName '$name'"
    return
}

$log = Join-Path $Root 'data\site.log'
function Write-Log([string]$text) {
    Add-Content -Path $log -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $text) -Encoding utf8
}

function Test-PortOpen {
    try { $c = New-Object System.Net.Sockets.TcpClient; $c.Connect('127.0.0.1', $Port); $c.Close(); return $true }
    catch { return $false }
}

function Get-OutsideStatus {
    # What a visitor through the tunnel gets: Cloudflare always adds cf-connecting-ip.
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/items" -Headers @{ 'cf-connecting-ip' = '203.0.113.1' } `
            -UseBasicParsing -TimeoutSec 10
        return [int]$r.StatusCode
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode }
        return 0
    }
}

function Find-Cloudflared {
    foreach ($p in @("C:\Program Files (x86)\cloudflared\cloudflared.exe", "C:\Program Files\cloudflared\cloudflared.exe",
                     "$env:LOCALAPPDATA\Microsoft\WinGet\Links\cloudflared.exe")) {
        if (Test-Path $p) { return $p }
    }
    $cmd = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    throw 'cloudflared not found'
}

$python = Join-Path $Root '.venv\Scripts\pythonw.exe'
$cloudflared = Find-Cloudflared
$tunnel = $null
Write-Log 'keeper started'

while ($true) {
    try {
        if (-not (Test-PortOpen)) {
            Write-Log "nothing on $Port, starting the web app"
            Start-Process -FilePath $python -ArgumentList '-m', 'radar', 'web', '--port', "$Port", '--no-open' `
                -WorkingDirectory $Root -WindowStyle Hidden `
                -RedirectStandardOutput (Join-Path $Root 'data\web-server.out.log') `
                -RedirectStandardError (Join-Path $Root 'data\web-server.err.log') | Out-Null
            for ($i = 0; $i -lt 60 -and -not (Test-PortOpen); $i++) { Start-Sleep -Milliseconds 500 }
        }

        $status = if (Test-PortOpen) { Get-OutsideStatus } else { 0 }
        if ($status -ne 401) {
            if ($tunnel -and -not $tunnel.HasExited) {
                Write-Log "outside visitor got $status, not 401: stopping the tunnel"
                Stop-Process -Id $tunnel.Id -Force -ErrorAction SilentlyContinue
            } else {
                Write-Log "outside visitor got $status, not 401: tunnel stays off"
            }
            $tunnel = $null
        } elseif (-not $tunnel -or $tunnel.HasExited) {
            Write-Log 'starting the tunnel'
            $tunnel = Start-Process -FilePath $cloudflared -ArgumentList 'tunnel', 'run', 'buildrival' -WindowStyle Hidden `
                -RedirectStandardError (Join-Path $Root 'data\tunnel.log') -PassThru
        }
    } catch {
        Write-Log "error: $($_.Exception.Message)"
    }
    Start-Sleep -Seconds 60
}
