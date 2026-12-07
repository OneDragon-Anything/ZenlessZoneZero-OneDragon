# new-config.ps1
# ZenlessZoneZero-OneDragon 新建配置构建脚本
# 运行 build_utils.py 构建合并 YAML

param(
    [switch]$DryRun
)

$ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$SrcPath = Join-Path $ProjectRoot "src"

if (-not (Test-Path $SrcPath)) {
    Write-Error "src 目录不存在: $SrcPath"
    exit 1
}

$BuildScript = Join-Path $ProjectRoot "src\zzz_od\auto_battle\build_utils.py"
if (-not (Test-Path $BuildScript)) {
    Write-Error "build_utils.py 不存在: $BuildScript"
    exit 1
}

Write-Host "项目根目录: $ProjectRoot"
Write-Host "构建脚本:     $BuildScript"

if ($DryRun) {
    Write-Host ""
    Write-Host "DryRun 模式 - 跳过执行"
    exit 0
}

Write-Host ""
Write-Host "开始构建 merged.yml..."
# --project：用本脚本所属项目的虚拟环境。不带它时 uv 按当前目录找项目，从别的目录运行会用错环境或直接报错
uv run --project "$ProjectRoot" python $BuildScript

if ($LASTEXITCODE -ne 0) {
    Write-Error "构建失败，退出码: $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "构建完成！merged.yml 文件已更新。"