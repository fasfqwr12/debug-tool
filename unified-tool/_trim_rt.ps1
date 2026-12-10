$internal = "E:\phase1\debug_toll\unified-tool\dist\GreenLaser_Tool\_internal"
# build.ps1 定义的开发期 runtime 数据 (这次因脚本中途退出未执行到)
$trim = @(
    "runtime\data\webview_storage",
    "runtime\data\i2_accuracy_workflows",
    "runtime\data\i2_algo_validation_history",
    "runtime\data\algo_iter",
    "runtime\data\algo_train",
    "runtime\data\algo_archive",
    "runtime\data\exports"
)
foreach ($rel in $trim) {
    $p = Join-Path $internal $rel
    if (Test-Path -LiteralPath $p) {
        Remove-Item -LiteralPath $p -Recurse -Force -EA SilentlyContinue
        Write-Host ("trimmed " + $rel)
    }
}
# 历史数据库备份
Get-ChildItem -LiteralPath $internal -Recurse -File -Include "*.pre_clean_*.bak","*.binbak","*.db-wal","*.db-shm" -EA SilentlyContinue |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -EA SilentlyContinue }

$distRoot = "E:\phase1\debug_toll\unified-tool\dist\GreenLaser_Tool"
$sizeMB = [math]::Round(((Get-ChildItem -LiteralPath $distRoot -Recurse -File -EA SilentlyContinue | Measure-Object -Property Length -Sum).Sum/1MB),1)
Write-Host ("FINAL package size MB: " + $sizeMB)
