$ErrorActionPreference = "Stop"

function Call-Rpc($method, [object[]]$params = @()) {
    $body = @{ method = $method; params = $params } | ConvertTo-Json -Compress -Depth 6
    return Invoke-RestMethod "http://127.0.0.1:8766/api/call" -Method POST -Body $body -ContentType "application/json"
}

Write-Host "[1] debug_db_stats" -ForegroundColor Cyan
$r = Call-Rpc 'debug_db_stats'
"     {0}" -f ($r | ConvertTo-Json -Compress -Depth 4)

Write-Host "`n[2] debug_db_session_start" -ForegroundColor Cyan
$r = Call-Rpc 'debug_db_session_start' @('i2-live-test', '实测验证 RPC + 自动落库')
"     {0}" -f ($r | ConvertTo-Json -Compress)
$sid = $r.session_id

Write-Host "`n[3] cli_i2_drive once -- 自动落库 hook" -ForegroundColor Cyan
$out = (python -m tools.cli_i2_drive once 2>&1) -join "`n"
Write-Host "     $out"

Write-Host "`n[4] debug_db_query session_id=$sid" -ForegroundColor Cyan
$r = Call-Rpc 'debug_db_query' @(@{ session_id = $sid })
"     total={0}  stats={1}" -f $r.total, ($r.stats | ConvertTo-Json -Compress)
if ($r.items.Count -gt 0) {
    Write-Host "`n     [first row]"
    $row = $r.items[0]
    foreach ($k in 'id','session_id','distance_mm','cal_dist_raw','stage','anomaly_code','amplitude','baseline','time_ms','note') {
        "       {0,-15} = {1}" -f $k, $row.$k
    }
}

Write-Host "`n[5] debug_db_export csv" -ForegroundColor Cyan
$r = Call-Rpc 'debug_db_export' @(@{ session_id = $sid }, 'csv')
"     {0}" -f ($r | ConvertTo-Json -Compress)

Write-Host "`n[6] debug_db_session_end" -ForegroundColor Cyan
$r = Call-Rpc 'debug_db_session_end' @($sid)
"     {0}" -f ($r | ConvertTo-Json -Compress)
