$internal = "E:\phase1\debug_toll\unified-tool\dist\GreenLaser_Tool\_internal"
# 删除算法迭代历史 DLL 缓存 (开发期产物, 运行时自动重建)
$target = Join-Path $internal "core\algo_c\build\runtime"
if (Test-Path -LiteralPath $target) {
    Remove-Item -LiteralPath $target -Recurse -Force -EA SilentlyContinue
    Write-Host "removed core\algo_c\build\runtime"
}
# 同时清理 winrt dist-info (误拷到 _internal 根, 不是必须)
Get-ChildItem -LiteralPath $internal -Directory -EA SilentlyContinue |
    Where-Object { $_.Name -match 'dist-info$' } |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -EA SilentlyContinue }

# 保留主 DLL 校验
$mainDll = Join-Path $internal "core\algo_c\build\i2_wave_replay.dll"
Write-Host ("main i2_wave_replay.dll present: " + (Test-Path -LiteralPath $mainDll))

$distRoot = "E:\phase1\debug_toll\unified-tool\dist\GreenLaser_Tool"
$sizeMB = [math]::Round(((Get-ChildItem -LiteralPath $distRoot -Recurse -File -EA SilentlyContinue | Measure-Object -Property Length -Sum).Sum/1MB),1)
Write-Host ("FINAL package size MB: " + $sizeMB)
