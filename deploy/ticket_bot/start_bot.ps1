$dir = $PSScriptRoot
if (-not $dir) { $dir = Split-Path -Parent $MyInvocation.MyCommand.Path }
Set-Location -LiteralPath $dir

$runAll = Join-Path $dir 'run_all.py'
$fixedPython = 'C:\Users\alex\AppData\Roaming\LarkShell\sandbox_runtime\bases\fa694f517e5995233c80a9a8db5212c2\python\python.exe'
$condaPython = Join-Path $env:USERPROFILE 'miniconda3\python.exe'
$pythonCandidates = @($fixedPython, $condaPython)

$runtimeRoot = Join-Path $env:APPDATA 'LarkShell\sandbox_runtime\bases'
if (Test-Path -LiteralPath $runtimeRoot) {
    $pythonCandidates += Get-ChildItem -LiteralPath $runtimeRoot -Directory -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        ForEach-Object { Join-Path $_.FullName 'python\python.exe' }
}

$python = $null
foreach ($candidate in ($pythonCandidates | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $candidate)) { continue }
    & $candidate -c "import lark_oapi" 2>$null
    if ($LASTEXITCODE -eq 0) {
        $python = $candidate
        break
    }
}

$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

if (-not $python) {
    Write-Host "No Python with lark_oapi found." -ForegroundColor Red
    Write-Host "Install it with: python -m pip install lark-oapi"
    exit 1
}
if (-not (Test-Path -LiteralPath $runAll)) {
    Write-Host "run_all.py not found: $runAll" -ForegroundColor Red
    exit 1
}

Write-Host "Using Python: $python"

while ($true) {
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Write-Host "[$ts] [ps] starting run_all.py (bot1 only)"
    try {
        & $python -u $runAll
    } catch {
        $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
        Write-Host "[$ts] [ps] error: $_" -ForegroundColor Red
    }
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Write-Host "[$ts] [ps] run_all.py exited, restart in 5s"
    Start-Sleep -Seconds 5
}
