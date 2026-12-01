# Windows配布成果物が同梱変換器でAsciiDoc/Markdown比較できることを検証する。

$ErrorActionPreference = "Stop"

$SCRIPT_DIR = Split-Path -Parent $MyInvocation.MyCommand.Path
$PROJECT_DIR = (Resolve-Path (Join-Path $SCRIPT_DIR "..")).Path
$artifact = if ($args.Count -gt 0) {
    $args[0]
}
else {
    Join-Path $PROJECT_DIR "dist/markup-diff-review-windows-x64.exe"
}
if (-not (Test-Path -LiteralPath $artifact -PathType Leaf)) {
    throw "配布成果物がない: $artifact"
}
$ARTIFACT_TIMEOUT_SECONDS = 120

# 起動検証の前に、実exeの構成と管理中の全通知の同梱を照合する。
uv run --project $PROJECT_DIR python (Join-Path $PROJECT_DIR "bin/audit_windows_bundle.py") `
    $artifact --output (Join-Path $PROJECT_DIR "dist/oss-bundle-audit.json")
if ($LASTEXITCODE -ne 0) {
    throw "配布成果物のOSS通知・構成検査に失敗した"
}

<#
.SYNOPSIS
GitHub Actions上でsmokeの進行状況を判別できるログを標準出力へ記録する。

.PARAMETER Phase
実行中の工程名。

.PARAMETER Status
工程の状態。

.PARAMETER Detail
終了コードや経過時間などの補足情報。
#>
function Write-SmokeProgress {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Phase,
        [Parameter(Mandatory = $true)]
        [ValidateSet("START", "PASS", "FAIL", "INFO")]
        [string]$Status,
        [string]$Detail = ""
    )

    $message = "[bundled-runtime][$Status] $Phase"
    if (-not [string]::IsNullOrWhiteSpace($Detail)) {
        $message += " | $Detail"
    }
    Write-Host $message
}

<#
.SYNOPSIS
検査用Gitが新たに受け取ったサブコマンドをActionsログへ記録する。

.PARAMETER ProbePath
検査用Gitが追記するログファイル。

.PARAMETER ReportedCount
すでにActionsログへ記録した行数。

.PARAMETER StepName
実行中の成果物工程名。

.OUTPUTS
記録後の検査ログ行数。
#>
function Write-GitProbeUpdates {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ProbePath,
        [Parameter(Mandatory = $true)]
        [int]$ReportedCount,
        [Parameter(Mandatory = $true)]
        [string]$StepName
    )

    if (-not (Test-Path -LiteralPath $ProbePath -PathType Leaf)) {
        return $ReportedCount
    }
    $records = @(Get-Content -LiteralPath $ProbePath)
    for ($index = $ReportedCount; $index -lt $records.Count; $index++) {
        $fields = $records[$index] -split "`t", 2
        $command = if ($fields.Count -gt 1) { $fields[1] } else { "unknown" }
        Write-SmokeProgress -Phase "$StepName / Git子プロセス" -Status "INFO" `
            -Detail "command=$command; console=$($fields[0])"
    }
    return $records.Count
}

<#
.SYNOPSIS
コンソールなしのPyInstaller成果物を同期実行して終了コードを返す。

.PARAMETER ArtifactPath
実行する配布成果物のパス。

.PARAMETER ArtifactArguments
配布成果物へ渡す引数。

.PARAMETER StepName
Actionsログへ表示する工程名。
#>
function Invoke-BundledArtifact {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ArtifactPath,
        [Parameter(Mandatory = $true)]
        [string[]]$ArtifactArguments,
        [Parameter(Mandatory = $true)]
        [string]$StepName
    )

    # PowerShellはGUIサブシステムのexeを待たないため、明示的に同期実行する。
    $quotedArguments = $ArtifactArguments | ForEach-Object { '"' + $_ + '"' }
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $probePath = $env:MARKUP_DIFF_REVIEW_GIT_PROBE
    $reportedProbeCount = if (
        -not [string]::IsNullOrWhiteSpace($probePath) -and
        (Test-Path -LiteralPath $probePath -PathType Leaf)
    ) {
        @(Get-Content -LiteralPath $probePath).Count
    }
    else {
        0
    }
    Write-SmokeProgress -Phase $StepName -Status "START" `
        -Detail "entrypoint=$($ArtifactArguments[0])"
    $process = Start-Process `
        -FilePath $ArtifactPath `
        -ArgumentList $quotedArguments `
        -PassThru
    $completed = $false
    while (-not $completed -and $stopwatch.Elapsed.TotalSeconds -lt $ARTIFACT_TIMEOUT_SECONDS) {
        $completed = $process.WaitForExit(1000)
        if (-not [string]::IsNullOrWhiteSpace($probePath)) {
            $reportedProbeCount = Write-GitProbeUpdates `
                -ProbePath $probePath `
                -ReportedCount $reportedProbeCount `
                -StepName $StepName
        }
    }
    if (-not $completed) {
        Stop-Process -InputObject $process -Force -ErrorAction SilentlyContinue
        $stopwatch.Stop()
        Write-SmokeProgress -Phase $StepName -Status "FAIL" `
            -Detail "timeout_seconds=$ARTIFACT_TIMEOUT_SECONDS"
        throw "成果物が${ARTIFACT_TIMEOUT_SECONDS}秒以内に終了しない: $($ArtifactArguments[0])"
    }
    $stopwatch.Stop()
    $resultStatus = if ($process.ExitCode -eq 0) { "PASS" } else { "FAIL" }
    Write-SmokeProgress -Phase $StepName -Status $resultStatus `
        -Detail "exit_code=$($process.ExitCode); elapsed_seconds=$([math]::Round($stopwatch.Elapsed.TotalSeconds, 1))"
    return $process.ExitCode
}

<#
.SYNOPSIS
Gitのコンソール接続状態を記録し、システムGitへ処理を委譲する検査用exeを作成する。

.PARAMETER OutputPath
生成する検査用git.exeのパス。
#>
function New-GitConsoleProbe {
    param(
        [Parameter(Mandatory = $true)]
        [string]$OutputPath
    )

    # GUI成果物がGitへCREATE_NO_WINDOWを渡したことを実プロセス境界で検証する。
    $source = @'
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;

internal static class GitConsoleProbe
{
    [DllImport("kernel32.dll")]
    private static extern IntPtr GetConsoleWindow();

    private static string QuoteArgument(string value)
    {
        if (value.Length > 0 && value.IndexOfAny(new[] { ' ', '\t', '"' }) < 0)
        {
            return value;
        }

        StringBuilder quoted = new StringBuilder();
        quoted.Append('"');
        int backslashes = 0;
        foreach (char current in value)
        {
            if (current == '\\')
            {
                backslashes++;
                continue;
            }
            if (current == '"')
            {
                quoted.Append('\\', backslashes * 2 + 1);
                quoted.Append('"');
                backslashes = 0;
                continue;
            }
            quoted.Append('\\', backslashes);
            backslashes = 0;
            quoted.Append(current);
        }
        quoted.Append('\\', backslashes * 2);
        quoted.Append('"');
        return quoted.ToString();
    }

    /// <summary>Git引数からActionsログへ表示するサブコマンド名を返す。</summary>
    /// <param name="args">検査用git.exeが受け取った引数。</param>
    /// <returns>Gitサブコマンド名。</returns>
    private static string GitCommandName(string[] args)
    {
        if (args.Length == 0)
        {
            return "<none>";
        }
        if (args.Length > 2 && String.Equals(args[0], "-C", StringComparison.Ordinal))
        {
            return args[2];
        }
        return args[0];
    }

    private static int Main(string[] args)
    {
        string realGit = Environment.GetEnvironmentVariable("MARKUP_DIFF_REVIEW_REAL_GIT");
        string realPath = Environment.GetEnvironmentVariable("MARKUP_DIFF_REVIEW_REAL_PATH");
        string probePath = Environment.GetEnvironmentVariable("MARKUP_DIFF_REVIEW_GIT_PROBE");
        if (String.IsNullOrWhiteSpace(realGit) || String.IsNullOrWhiteSpace(realPath) ||
            String.IsNullOrWhiteSpace(probePath))
        {
            Console.Error.WriteLine("Git console probe environment is incomplete.");
            return 127;
        }

        string state = GetConsoleWindow() == IntPtr.Zero ? "no-console" : "console-attached";
        string record = state + "\t" + GitCommandName(args) + Environment.NewLine;
        File.AppendAllText(probePath, record, new UTF8Encoding(false));

        ProcessStartInfo startInfo = new ProcessStartInfo();
        startInfo.FileName = realGit;
        startInfo.Arguments = String.Join(" ", args.Select(QuoteArgument).ToArray());
        startInfo.UseShellExecute = false;
        startInfo.RedirectStandardOutput = true;
        startInfo.RedirectStandardError = true;
        startInfo.CreateNoWindow = true;
        // Git for Windowsが内部起動するgit.exeには検査プロキシを含まないPATHを渡す。
        startInfo.EnvironmentVariables["PATH"] = realPath;

        using (Process process = new Process())
        {
            process.StartInfo = startInfo;
            process.Start();
            // 実Gitの終了前に両ストリームを読み切り、パイプ容量による待機を防ぐ。
            using (MemoryStream stdoutBuffer = new MemoryStream())
            using (MemoryStream stderrBuffer = new MemoryStream())
            {
                Task stdout = process.StandardOutput.BaseStream.CopyToAsync(stdoutBuffer);
                Task stderr = process.StandardError.BaseStream.CopyToAsync(stderrBuffer);
                process.WaitForExit();
                Task.WaitAll(stdout, stderr);

                // 実Gitの終了後に親へ返し、子Gitと親の相互待機を発生させない。
                Stream parentStdout = Console.OpenStandardOutput();
                Stream parentStderr = Console.OpenStandardError();
                stdoutBuffer.WriteTo(parentStdout);
                stderrBuffer.WriteTo(parentStderr);
                parentStdout.Flush();
                parentStderr.Flush();
                return process.ExitCode;
            }
        }
    }
}
'@

    $sourcePath = [System.IO.Path]::ChangeExtension($OutputPath, ".cs")
    [System.IO.File]::WriteAllText(
        $sourcePath,
        $source,
        (New-Object System.Text.UTF8Encoding($false))
    )
    $compilerCandidates = @(
        (Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        (Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe")
    )
    $compiler = $compilerCandidates |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
        Select-Object -First 1
    if ($null -eq $compiler) {
        throw ".NET Framework C#コンパイラーが見つからない。"
    }
    Write-SmokeProgress -Phase "Gitコンソール検査用exeのビルド" -Status "START" `
        -Detail "compiler=$compiler"
    & $compiler /nologo /target:exe "/out:$OutputPath" $sourcePath
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $OutputPath -PathType Leaf)) {
        throw "Gitコンソール検査用exeを生成できない。"
    }
    Write-SmokeProgress -Phase "Gitコンソール検査用exeのビルド" -Status "PASS"
}

$savedNodeOverride = $env:MARKUP_DIFF_REVIEW_NODE
$savedRealGit = $env:MARKUP_DIFF_REVIEW_REAL_GIT
$savedRealPath = $env:MARKUP_DIFF_REVIEW_REAL_PATH
$savedGitProbe = $env:MARKUP_DIFF_REVIEW_GIT_PROBE
$savedPythonUtf8 = $env:PYTHONUTF8
$savedPythonIoEncoding = $env:PYTHONIOENCODING
$savedPath = $env:PATH
$systemGitCommand = Get-Command git -ErrorAction SilentlyContinue
if ($null -eq $systemGitCommand) {
    throw "システムGit 2.30.0以上がPATHに必要である。"
}
$systemGit = $systemGitCommand.Source
$smokeDir = Join-Path ([System.IO.Path]::GetTempPath()) ("markup-diff-review-smoke-" + [guid]::NewGuid())
$probeDir = Join-Path ([System.IO.Path]::GetTempPath()) ("markup-diff-review-probe-" + [guid]::NewGuid())
$overallStopwatch = [System.Diagnostics.Stopwatch]::StartNew()
Write-SmokeProgress -Phase "Windows配布成果物smoke" -Status "START" `
    -Detail "artifact=$([System.IO.Path]::GetFileName($artifact)); system_git=$systemGit"
try {
    Remove-Item Env:MARKUP_DIFF_REVIEW_NODE -ErrorAction SilentlyContinue
    # 凍結exeの子プロセス復号がPython UTF-8モードへ依存しないことを確認する。
    Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Path $smokeDir | Out-Null
    New-Item -ItemType Directory -Path $probeDir | Out-Null
    $probeGit = Join-Path $probeDir "git.exe"
    $probeLog = Join-Path $probeDir "git-console-probe.txt"
    New-GitConsoleProbe -OutputPath $probeGit
    $env:MARKUP_DIFF_REVIEW_REAL_GIT = $systemGit
    $env:MARKUP_DIFF_REVIEW_REAL_PATH = $savedPath
    $env:MARKUP_DIFF_REVIEW_GIT_PROBE = $probeLog
    $env:PATH = $probeDir + [System.IO.Path]::PathSeparator + $savedPath
    Write-SmokeProgress -Phase "Gitコンソール検査環境の準備" -Status "PASS"

    $gitExitCode = Invoke-BundledArtifact `
        -ArtifactPath $artifact `
        -ArtifactArguments @("--check-git") `
        -StepName "システムGit自己診断"
    if ($gitExitCode -ne 0) {
        throw "システムGitの自己診断に失敗した。Git 2.30.0以上がPATHに必要である。"
    }
    $runtimeExitCode = Invoke-BundledArtifact `
        -ArtifactPath $artifact `
        -ArtifactArguments @("--check-runtime") `
        -StepName "同梱ランタイム自己診断"
    if ($runtimeExitCode -ne 0) {
        throw "同梱ランタイムまたはタスクトレイ依存の自己診断に失敗した。"
    }

    Write-SmokeProgress -Phase "Git比較用リポジトリの作成" -Status "START"
    & $systemGit -C $smokeDir init --quiet
    & $systemGit -C $smokeDir config user.email "smoke@example.com"
    & $systemGit -C $smokeDir config user.name "Smoke Test"
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $nonAsciiSource = Join-Path $smokeDir "日本語ガイド.adoc"
    # 同名Markdownの変換と拡張pluginの同梱を実成果物で確認する。
    $markdownSource = Join-Path $smokeDir "日本語ガイド.md"
    [System.IO.File]::WriteAllText($nonAsciiSource, "= Before`n`nOld paragraph.`n", $utf8NoBom)
    [System.IO.File]::WriteAllText($markdownSource, "# Guide`n`n- [ ] Task`n`n~~Old~~`n`nNote[^1]`n`n[^1]: Old note`n`n`$`$x=1`$`$`n", $utf8NoBom)
    & $systemGit -C $smokeDir add "日本語ガイド.adoc" "日本語ガイド.md"
    & $systemGit -C $smokeDir commit --quiet -m initial
    $beforeCommit = (& $systemGit -C $smokeDir rev-parse HEAD).Trim()
    [System.IO.File]::WriteAllText($nonAsciiSource, "= After`n`nNew paragraph.`n", $utf8NoBom)
    [System.IO.File]::WriteAllText($markdownSource, "# Guide`n`n- [x] Task`n`n~~New~~`n`nNote[^1]`n`n[^1]: New note`n`n`$`$x=2`$`$`n", $utf8NoBom)
    Write-SmokeProgress -Phase "Git比較用リポジトリの作成" -Status "PASS" `
        -Detail "before_commit=$($beforeCommit.Substring(0, 12))"
    $smokeExitCode = Invoke-BundledArtifact `
        -ArtifactPath $artifact `
        -ArtifactArguments @(
            "--smoke-adoc",
            $nonAsciiSource,
            "--db",
            (Join-Path $smokeDir "review.sqlite3")
        ) `
        -StepName "HEADと作業ツリーの比較"
    if ($smokeExitCode -ne 0) {
        throw "Git管理AsciiDoc比較smokeに失敗した。"
    }
    $markdownSmokeExitCode = Invoke-BundledArtifact `
        -ArtifactPath $artifact `
        -ArtifactArguments @("--smoke-adoc", $markdownSource, "--db", (Join-Path $smokeDir "markdown-review.sqlite3")) `
        -StepName "MarkdownのHEADと作業ツリーの比較"
    if ($markdownSmokeExitCode -ne 0) {
        throw "Git管理Markdown比較smokeに失敗した。"
    }
    & $systemGit -C $smokeDir add "日本語ガイド.adoc" "日本語ガイド.md"
    & $systemGit -C $smokeDir commit --quiet -m after
    $revisionSmokeExitCode = Invoke-BundledArtifact `
        -ArtifactPath $artifact `
        -ArtifactArguments @(
            "--git-repository",
            $smokeDir,
            "--before-ref",
            $beforeCommit,
            "--after-ref",
            "HEAD",
            "--smoke-revisions",
            "--db",
            (Join-Path $smokeDir "revision-review.sqlite3")
        ) `
        -StepName "Gitの2リビジョン比較"
    if ($revisionSmokeExitCode -ne 0) {
        throw "Gitの2リビジョン比較smokeに失敗した。"
    }

    $probeResults = @(Get-Content -LiteralPath $probeLog)
    Write-SmokeProgress -Phase "Git子プロセスの検出" -Status "INFO" `
        -Detail "detected_count=$($probeResults.Count)"
    if ($probeResults.Count -eq 0) {
        throw "成果物から起動したGit子プロセスを検出できなかった。"
    }
    $consoleAttached = @(
        $probeResults | Where-Object { ($_ -split "`t", 2)[0] -ne "no-console" }
    )
    if ($consoleAttached.Count -gt 0) {
        throw "成果物から起動したGit子プロセスにコンソールが接続されている。"
    }
    Write-SmokeProgress -Phase "Git子プロセスのコンソール確認" -Status "PASS" `
        -Detail "no_console_count=$($probeResults.Count)"
    $overallStopwatch.Stop()
    Write-SmokeProgress -Phase "Windows配布成果物smoke" -Status "PASS" `
        -Detail "elapsed_seconds=$([math]::Round($overallStopwatch.Elapsed.TotalSeconds, 1))"
}
catch {
    $overallStopwatch.Stop()
    Write-SmokeProgress -Phase "Windows配布成果物smoke" -Status "FAIL" `
        -Detail $_.Exception.Message
    throw
}
finally {
    Write-SmokeProgress -Phase "smoke一時データの後片付け" -Status "START"
    if ($null -ne $savedNodeOverride) {
        $env:MARKUP_DIFF_REVIEW_NODE = $savedNodeOverride
    }
    if ($null -ne $savedRealGit) {
        $env:MARKUP_DIFF_REVIEW_REAL_GIT = $savedRealGit
    }
    else {
        Remove-Item Env:MARKUP_DIFF_REVIEW_REAL_GIT -ErrorAction SilentlyContinue
    }
    if ($null -ne $savedRealPath) {
        $env:MARKUP_DIFF_REVIEW_REAL_PATH = $savedRealPath
    }
    else {
        Remove-Item Env:MARKUP_DIFF_REVIEW_REAL_PATH -ErrorAction SilentlyContinue
    }
    if ($null -ne $savedGitProbe) {
        $env:MARKUP_DIFF_REVIEW_GIT_PROBE = $savedGitProbe
    }
    else {
        Remove-Item Env:MARKUP_DIFF_REVIEW_GIT_PROBE -ErrorAction SilentlyContinue
    }
    if ($null -ne $savedPythonUtf8) {
        $env:PYTHONUTF8 = $savedPythonUtf8
    }
    else {
        Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    }
    if ($null -ne $savedPythonIoEncoding) {
        $env:PYTHONIOENCODING = $savedPythonIoEncoding
    }
    else {
        Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
    }
    $env:PATH = $savedPath
    if (Test-Path -LiteralPath $smokeDir) {
        Remove-Item -LiteralPath $smokeDir -Recurse -Force
    }
    if (Test-Path -LiteralPath $probeDir) {
        Remove-Item -LiteralPath $probeDir -Recurse -Force
    }
    Write-SmokeProgress -Phase "smoke一時データの後片付け" -Status "PASS"
}
