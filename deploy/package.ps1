<#
.SYNOPSIS
    一键打包部署包：ruff → pytest → build_deploy_zip.py → 产物自检。

.DESCRIPTION
    必须在项目根目录可用的普通终端运行，不要放在 Trae 沙箱内：
    沙箱内 pytest 的 SQLite DDL 会失败，删除 staging 也会被重定向。

.PARAMETER KbRoot
    knowledge_base 仓库根目录，默认 D:\pyproject\knowledge_base。

.PARAMETER Version
    覆盖版本号；默认由 build_deploy_zip.py 读取 feature_assistant/__init__.py。

.PARAMETER Output
    产物目录，默认 dist。

.EXAMPLE
    .\deploy\package.ps1

.EXAMPLE
    .\deploy\package.ps1 -KbRoot E:\knowledge_base
#>
[CmdletBinding()]
param(
    [string]$KbRoot = "D:\pyproject\knowledge_base",
    [string]$Version = "",
    [string]$Output = "dist"
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "未找到项目虚拟环境：$python"
}

Push-Location $projectRoot
try {
    Write-Host "[1/4] ruff 检查" -ForegroundColor Cyan
    & $python -m ruff check feature_assistant ai_service tests deploy/build_deploy_zip.py deploy/build_package.py
    if ($LASTEXITCODE -ne 0) {
        throw "ruff 检查失败"
    }

    Write-Host "[2/4] pytest" -ForegroundColor Cyan
    & $python -m pytest -q --tb=short
    if ($LASTEXITCODE -ne 0) {
        throw "pytest 失败"
    }

    Write-Host "[3/4] 打包" -ForegroundColor Cyan
    $buildArgs = @("deploy\build_deploy_zip.py", "--kb-root", $KbRoot, "--output", $Output)
    if ($Version) {
        $buildArgs += @("--version", $Version)
    }
    & $python @buildArgs
    if ($LASTEXITCODE -ne 0) {
        throw "打包失败"
    }

    Write-Host "[4/4] 产物自检" -ForegroundColor Cyan
    $outputPath = Join-Path $projectRoot $Output
    $archive = Get-ChildItem -Path $outputPath -Filter "feature-assistant-deploy-*.zip" |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if (-not $archive) {
        throw "未找到部署包"
    }

    $shaFile = "$($archive.FullName).sha256"
    if (-not (Test-Path $shaFile)) {
        throw "缺少 SHA256 文件：$shaFile"
    }
    $sha = (Get-Content -Path $shaFile -Raw).Trim().Split(" ")[0]

    $tempDir = Join-Path ([System.IO.Path]::GetTempPath()) ("deploy-verify-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $tempDir | Out-Null
    try {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($archive.FullName, $tempDir)

        $packageDir = Get-ChildItem -Path $tempDir -Directory | Select-Object -First 1
        $compose = Get-Content -Path (Join-Path $packageDir.FullName "docker-compose.yml") -Raw
        $deploy = Get-Content -Path (Join-Path $packageDir.FullName "deploy.sh") -Raw
        $realEnv = @(Get-ChildItem -Path $tempDir -Recurse -Filter ".env.production" -File -ErrorAction SilentlyContinue)

        $portOk = $compose.Contains("127.0.0.1:8000:8000")
        $chownOk = $deploy.Contains("chown -R 70:70")
        $envOk = ($realEnv.Count -eq 0)
        $stagingLeft = @(Get-ChildItem -Path $outputPath -Directory -Filter ".build-deploy-*").Count
        $kbEntry = Join-Path $packageDir.FullName "knowledge_base\kb_src\com\shizhuang\kb\config\config.py"
        $kbOk = Test-Path $kbEntry
        $kbLogs = @(
            Get-ChildItem -Path (Join-Path $packageDir.FullName "knowledge_base\kb_src\logs") `
                -Recurse -File -ErrorAction SilentlyContinue
        ).Count

        Write-Host ("  端口 127.0.0.1:8000:8000 = {0}" -f $portOk)
        Write-Host ("  chown 70:70 = {0}" -f $chownOk)
        Write-Host ("  无真实 .env.production = {0}" -f $envOk)
        Write-Host ("  vendored kb_src = {0}" -f $kbOk)
        Write-Host ("  kb_src/logs 文件数 = {0}" -f $kbLogs)
        Write-Host ("  staging 残留 = {0}" -f $stagingLeft)

        if (-not ($portOk -and $chownOk -and $envOk -and $kbOk) -or $stagingLeft -ne 0 -or $kbLogs -ne 0) {
            throw "产物自检失败"
        }
    }
    finally {
        Remove-Item -Path $tempDir -Recurse -Force -ErrorAction SilentlyContinue
    }

    Write-Host ""
    Write-Host "打包完成：$($archive.FullName)" -ForegroundColor Green
    Write-Host "SHA256：$sha"
    Write-Host "部署：unzip -o $($archive.Name); cd $($packageDir.Name); bash deploy.sh"
}
finally {
    Pop-Location
}
