$ErrorActionPreference = "Stop"
$root = "E:\phase1\debug_toll\unified-tool"
$internal = Join-Path $root "dist\GreenLaser_Tool\_internal"

# 1) 删除误拷的几千个临时编译 DLL (只保留主 i2_wave_replay.dll)
$buildDir = Join-Path $internal "core\algo_c\build"
if (Test-Path -LiteralPath $buildDir) {
    $junk = Get-ChildItem -LiteralPath $buildDir -Filter "i2_wave_replay_*.dll" -File -EA SilentlyContinue
    Write-Host ("removing junk DLLs: " + $junk.Count)
    foreach ($f in $junk) { Remove-Item -LiteralPath $f.FullName -Force -EA SilentlyContinue }
}

# 2) 拷 bleak + winrt 依赖
$sitePkgs = & python -c "import bleak, os; print(os.path.dirname(os.path.dirname(bleak.__file__)))"
$sitePkgs = $sitePkgs.Trim()
Write-Host ("site-packages: " + $sitePkgs)
$deps = @("bleak")
Get-ChildItem -LiteralPath $sitePkgs -Directory -EA SilentlyContinue |
    Where-Object { $_.Name -match '^winrt' -or $_.Name -eq 'winsdk' } |
    ForEach-Object { $deps += $_.Name }
$deps = $deps | Select-Object -Unique
foreach ($d in $deps) {
    $src = Join-Path $sitePkgs $d
    if (Test-Path -LiteralPath $src) {
        $dst = Join-Path $internal $d
        robocopy $src $dst /E /XD "__pycache__" /NFL /NDL /NJH /NJS /NP /NC /NS | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "robocopy $d failed ($LASTEXITCODE)" }
    }
}
$bleakOk = Test-Path -LiteralPath (Join-Path $internal "bleak\__init__.py")
Write-Host ("bleak bundled: " + $bleakOk + "  deps: " + ($deps -join ', '))
if (-not $bleakOk) { throw "bleak missing" }

# 3) 关键文件校验
$must = @(
    "core\ble_gatt.py", "core\scope_protocol.py", "web_api\debug_api.py",
    "web\pages\scope_debug.html", "python312.dll", "bleak\__init__.py"
)
foreach ($m in $must) {
    if (-not (Test-Path -LiteralPath (Join-Path $internal $m))) { throw "MISSING: $m" }
}
Write-Host "all key files present"

# 4) 包大小
$distRoot = Join-Path $root "dist\GreenLaser_Tool"
$sizeMB = [math]::Round(((Get-ChildItem -LiteralPath $distRoot -Recurse -File -EA SilentlyContinue | Measure-Object -Property Length -Sum).Sum/1MB),1)
Write-Host ("FINAL package size MB: " + $sizeMB)
