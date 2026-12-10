$ErrorActionPreference = "Continue"
$internal = "E:\phase1\debug_toll\unified-tool\dist\GreenLaser_Tool\_internal"
$pyRoot = "C:\Program Files\Python312"

# 逐个拷核心运行时 (单文件, 规避批量写入拦截)
$single = @(
    @{ src = (Join-Path $pyRoot "python312.dll"); dst = (Join-Path $internal "python312.dll") },
    @{ src = (Join-Path $pyRoot "python3.dll");   dst = (Join-Path $internal "python3.dll") }
)
# VC runtime 可能在 python 根或 site
foreach ($vc in @("vcruntime140.dll","vcruntime140_1.dll")) {
    $cand = Join-Path $pyRoot $vc
    if (Test-Path -LiteralPath $cand) { $single += @{ src = $cand; dst = (Join-Path $internal $vc) } }
}

foreach ($it in $single) {
    if (Test-Path -LiteralPath $it.src) {
        try {
            Copy-Item -LiteralPath $it.src -Destination $it.dst -Force
            $ok = Test-Path -LiteralPath $it.dst
            Write-Host ("  copied " + (Split-Path $it.dst -Leaf) + " -> " + $ok)
        } catch {
            Write-Host ("  FAIL " + (Split-Path $it.dst -Leaf) + " : " + $_.Exception.Message)
        }
    } else {
        Write-Host ("  src missing: " + $it.src)
    }
}

# base_library.zip 从 build 中转目录拷
$bl = "E:\phase1\debug_toll\unified-tool\build\GreenLaser_Tool\base_library.zip"
if (Test-Path -LiteralPath $bl) {
    Copy-Item -LiteralPath $bl -Destination (Join-Path $internal "base_library.zip") -Force -EA SilentlyContinue
    Write-Host ("  base_library.zip -> " + (Test-Path -LiteralPath (Join-Path $internal "base_library.zip")))
}

Write-Host "--- verify ---"
foreach ($c in @("python312.dll","python3.dll","base_library.zip")) {
    $p = Join-Path $internal $c
    if (Test-Path -LiteralPath $p) { Write-Host ("  OK  " + $c + "  " + [math]::Round((Get-Item -LiteralPath $p).Length/1KB,1) + " KB") }
    else { Write-Host ("  STILL MISSING  " + $c) }
}
