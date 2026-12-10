param(
    [ValidateSet("range", "stage")]
    [string]$Instance = "range",
    [switch]$NoBrowser,
    [switch]$Stop
)

$ErrorActionPreference = "Stop"

$Root = $PSScriptRoot

$Configs = @{
    range = @{
        Name = "measure"
        HttpPort = 8766
        WsPort = 8767
        DataDir = Join-Path $Root "data_instances\measure"
        WebViewDir = Join-Path $Root "data_instances\measure_webview"
        TcpTarget = "tcp://127.0.0.1:18766"
        Baudrate = 115200
    }
    stage = @{
        Name = "stage"
        HttpPort = 8776
        WsPort = 8777
        DataDir = Join-Path $Root "data_instances\stage"
        WebViewDir = Join-Path $Root "data_instances\stage_webview"
        TcpTarget = "tcp://192.168.2.56:7000"
        Baudrate = 115200
    }
}
$cfg = $Configs[$Instance]

function Stop-InstanceByPort([int[]]$Ports) {
    foreach ($port in $Ports) {
        $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        foreach ($conn in $conns) {
            if ($conn.OwningProcess -and $conn.OwningProcess -ne $PID) {
                try {
                    $p = Get-Process -Id $conn.OwningProcess -ErrorAction Stop
                    Write-Host "  - stop PID $($p.Id) listening on $port ($($p.ProcessName))"
                    Stop-Process -Id $p.Id -Force -ErrorAction Stop
                } catch {}
            }
        }
    }
}

function Wait-Port([int]$Port, [int]$TimeoutSec = 12) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $hit = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($hit) { return $true }
        Start-Sleep -Milliseconds 250
    }
    return $false
}

function Invoke-JsonPost($Url, $BodyObj) {
    $body = $BodyObj | ConvertTo-Json -Depth 8
    return Invoke-RestMethod -Uri $Url -Method Post -ContentType "application/json" -Body $body
}

if ($Stop) {
    Write-Host "[stop] unified-tool $($cfg.Name) ports $($cfg.HttpPort)/$($cfg.WsPort)"
    Stop-InstanceByPort @($cfg.HttpPort, $cfg.WsPort)
    return
}

New-Item -ItemType Directory -Force -Path $cfg.DataDir, $cfg.WebViewDir | Out-Null

Write-Host "[start] unified-tool $($cfg.Name)"
Write-Host "        HTTP : http://127.0.0.1:$($cfg.HttpPort)"
Write-Host "        WS   : ws://127.0.0.1:$($cfg.WsPort)"
Write-Host "        DB   : $($cfg.DataDir)\i2_debug.db"
Write-Host "        Cache: $($cfg.WebViewDir)"

Stop-InstanceByPort @($cfg.HttpPort, $cfg.WsPort)

$envBlock = @{
    GL_ALLOW_MULTI_INSTANCE = "1"
    GL_INSTANCE_NAME = $cfg.Name
    GL_HTTP_PORT = [string]$cfg.HttpPort
    GL_WS_PORT = [string]$cfg.WsPort
    GL_DATA_DIR = $cfg.DataDir
    GL_BLE_UART_BAUDRATE = [string]$cfg.Baudrate
    GL_BLE_BRIDGE_UART_BAUD = [string]$cfg.Baudrate
    GL_BLE_WRITE_PACING_BAUDRATE = [string]$cfg.Baudrate
    WEBVIEW2_USER_DATA_FOLDER = $cfg.WebViewDir
}
if ($NoBrowser) {
    $envBlock.GL_NO_WEBVIEW = "1"
}

$envScript = ($envBlock.GetEnumerator() | ForEach-Object {
    "`$env:$($_.Key) = '$($_.Value.Replace("'", "''"))'"
}) -join "; "

$cmd = "$envScript; Set-Location '$($Root.Replace("'", "''"))'; python main_web.py"
Start-Process -FilePath "powershell" -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $cmd) -WindowStyle Minimized

if (Wait-Port $cfg.HttpPort 15) {
    Write-Host "        OK: HTTP port is up"
} else {
    Write-Host "        WARN: HTTP port did not open in time"
}

Write-Host ""
Write-Host "Manual connect target:"
Write-Host "  $($cfg.TcpTarget)"
Write-Host ""
Write-Host "Stop this instance:"
Write-Host "  pwsh `"$PSCommandPath`" -Instance $Instance -Stop"
