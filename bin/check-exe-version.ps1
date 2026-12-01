#Requires -Version 5.1
<#
.SYNOPSIS
    Windows exeのファイルバージョンとパッケージバージョンの一致を検証する。

.DESCRIPTION
    PyInstallerで生成したdist/markup-diff-review-windows-x64.exeのFileVersionと
    ProductVersionを取得し、markup_diff_review.__version__と比較する。
#>

$ErrorActionPreference = "Stop"

$SCRIPT_DIR = Split-Path -Parent $MyInvocation.MyCommand.Path
$REPOSITORY_ROOT = (Resolve-Path (Join-Path $SCRIPT_DIR "..")).Path
$EXE_PATH = Join-Path $REPOSITORY_ROOT "dist\markup-diff-review-windows-x64.exe"

if (-not (Test-Path -LiteralPath $EXE_PATH -PathType Leaf)) {
    throw "Windows exeが存在しない: $EXE_PATH"
}

# ログ、Web UI、Version Resourceが参照する同じパッケージ値を期待値にする。
$EXPECTED_VERSION = (& uv run python -c "from markup_diff_review import __version__; print(__version__)").Trim()
$VERSION_INFO = (Get-Item -LiteralPath $EXE_PATH).VersionInfo

if ($VERSION_INFO.FileVersion -ne $EXPECTED_VERSION) {
    throw "FileVersionが一致しない。expected=$EXPECTED_VERSION actual=$($VERSION_INFO.FileVersion)"
}
if ($VERSION_INFO.ProductVersion -ne $EXPECTED_VERSION) {
    throw "ProductVersionが一致しない。expected=$EXPECTED_VERSION actual=$($VERSION_INFO.ProductVersion)"
}

Write-Output "Windows exe version verified: $EXPECTED_VERSION"
