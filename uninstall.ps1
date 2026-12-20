<#
.SYNOPSIS
    Cleanly uninstalls 论文伴读台 (Paper Companion) from Antigravity without touching your PDF library.
#>
[CmdletBinding()]
param(
    [string]$PluginDir = "",
    [switch]$KeepData,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

if (-not $PluginDir) {
    $PluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\paper-companion"
}
$PluginDir = [System.IO.Path]::GetFullPath($PluginDir).TrimEnd('\', '/')

if (-not (Test-Path -LiteralPath $PluginDir)) {
    Write-Host "[Paper Companion] Plugin directory not found: $PluginDir (already uninstalled)." -ForegroundColor Yellow
    exit 0
}

# Safety guards: refuse filesystem roots, user home, symlinks/junctions, or non-plugin directories
$rootPath = [System.IO.Path]::GetPathRoot($PluginDir).TrimEnd('\', '/')
$homePath = [System.IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\', '/')
if ($PluginDir -ieq $rootPath -or $PluginDir -ieq $homePath) {
    throw "Refusing to uninstall unsafe directory: $PluginDir"
}

$dirItem = Get-Item -LiteralPath $PluginDir -Force
if ($dirItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
    throw "Refusing to recursively remove symlink/junction directory: $PluginDir"
}

$manifestPath = Join-Path $PluginDir "plugin.json"
$isPaperCompanion = $false
if (Test-Path -LiteralPath $manifestPath) {
    try {
        $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($manifest.name -eq "paper-companion") {
            $isPaperCompanion = $true
        }
    } catch {
        $isPaperCompanion = $false
    }
}
if (-not $isPaperCompanion) {
    throw "Refusing to remove '$PluginDir': missing valid paper-companion plugin.json manifest."
}

if (-not $Force) {
    Write-Host "即将卸载 Antigravity 插件目录：$PluginDir" -ForegroundColor Yellow
    Write-Host "注意：你的 PDF 文献库目录不会被删除。" -ForegroundColor DarkGray
    $ans = Read-Host "确认卸载？(y/N)"
    if ($ans -notin @("y", "Y", "yes", "YES")) {
        Write-Host "已取消卸载。"
        exit 0
    }
}

if ($KeepData) {
    Get-ChildItem -LiteralPath $PluginDir -Force | Where-Object { $_.Name -ne "data" } | Remove-Item -Recurse -Force
    Write-Host "[OK] 已卸载插件程序文件，保留了 $PluginDir\data 中的阅读数据。" -ForegroundColor Green
} else {
    Remove-Item -LiteralPath $PluginDir -Recurse -Force
    Write-Host "[OK] 已完全卸载插件目录：$PluginDir（你的 PDF 文献库完好无损）。" -ForegroundColor Green
}
