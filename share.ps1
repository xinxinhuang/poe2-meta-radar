param(
    [string]$Password = "",
    [int]$Port = 8811
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Find-Cloudflared {
    $cmd = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links\cloudflared.exe",
        "C:\Program Files (x86)\cloudflared\cloudflared.exe",
        "C:\Program Files\cloudflared\cloudflared.exe"
    )
    foreach ($path in $candidates) {
        if (Test-Path $path) { return $path }
    }
    return $null
}

function Test-PortOpen([int]$CheckPort) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $client.Connect("127.0.0.1", $CheckPort)
        $client.Close()
        return $true
    } catch {
        return $false
    }
}

$cloudflared = Find-Cloudflared
if (-not $cloudflared) {
    Write-Host "cloudflared not found. Install it with:" -ForegroundColor Yellow
    Write-Host "  winget install --id Cloudflare.cloudflared -e" -ForegroundColor Cyan
    exit 1
}

if (Test-PortOpen $Port) {
    Write-Error "Port $Port is already in use. Stop that process or pass -Port <other> so the tunnel never exposes an unprotected server."
    exit 1
}

if (-not $Password) {
    $Password = $env:POE2_RADAR_PASSWORD
}
if (-not $Password) {
    $chars = "abcdefghjkmnpqrstuvwxyz23456789"
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = New-Object byte[] 12
    $rng.GetBytes($bytes)
    $raw = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
    $Password = "$($raw.Substring(0,4))-$($raw.Substring(4,4))-$($raw.Substring(8,4))"
}

$python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Error "Virtual environment not found at $python"
    exit 1
}

$env:POE2_RADAR_PASSWORD = $Password

Write-Host ""
Write-Host "Starting POE2 Meta Radar on http://127.0.0.1:$Port (password protected)..." -ForegroundColor Cyan
$server = Start-Process -FilePath $python -ArgumentList "-m", "radar", "web", "--port", "$Port", "--no-open" -WorkingDirectory $Root -NoNewWindow -PassThru

try {
    $ready = $false
    for ($i = 0; $i -lt 40; $i++) {
        if ($server.HasExited) {
            throw "Web server exited unexpectedly with code $($server.ExitCode)."
        }
        if (Test-PortOpen $Port) {
            $ready = $true
            break
        }
        Start-Sleep -Milliseconds 250
    }
    if (-not $ready) {
        throw "Timed out waiting for web server on port $Port."
    }

    # Verify password protection is actually active before exposing the tunnel
    $authStatus = 0
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/items" -UseBasicParsing -TimeoutSec 5
        $authStatus = [int]$resp.StatusCode
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) {
            $authStatus = [int]$_.Exception.Response.StatusCode
        }
    }
    if ($authStatus -ne 401) {
        throw "Refusing to open tunnel: expected 401 from /api/items, got $authStatus."
    }

    Write-Host ""
    Write-Host "==============================================" -ForegroundColor Green
    Write-Host "  Owner password (keep private): $Password" -ForegroundColor Green
    Write-Host "  Friends: open the link below, choose 'Create an account', and register their own profile." -ForegroundColor Green
    Write-Host "==============================================" -ForegroundColor Green
    Write-Host "Verified password gate (HTTP 401). Opening Cloudflare Quick Tunnel (Ctrl+C to stop)..." -ForegroundColor Cyan
    Write-Host ""

    & $cloudflared tunnel --url "http://127.0.0.1:$Port" --no-autoupdate
}
finally {
    if ($server -and -not $server.HasExited) {
        Write-Host "`nStopping web server..." -ForegroundColor Yellow
        Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
    }
}
