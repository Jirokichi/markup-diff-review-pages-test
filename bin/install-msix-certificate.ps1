<#
.SYNOPSIS
MSIXの署名に使われた公開証明書を、管理者権限でTrustedPeopleへ登録する。

.DESCRIPTION
指定されたCERとMSIXの存在および署名者の一致を確認する。
LocalMachine\TrustedPeopleに同じ証明書があれば何も変更せず、未登録ならUACで昇格して登録する。
未信頼ルート証明書エラーだけを登録前に許容し、登録後は署名を再検証する。
再検証に失敗した場合は今回追加した証明書だけを削除する。
証明書は自動削除しないため、信頼する開発用MSIXにだけ使用すること。

.PARAMETER CertificatePath
登録する公開証明書。省略時はdistの開発用CERを使用する。

.PARAMETER MsixPath
証明書との一致を確認する署名済みMSIX。省略時はdistの開発用MSIXを使用する。
#>

[CmdletBinding()]
param(
    [string]$CertificatePath,
    [string]$MsixPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not [System.Environment]::OSVersion.Platform.Equals([System.PlatformID]::Win32NT)) {
    throw "証明書の登録はWindowsでのみ実行できる。"
}

$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $scriptDirectory ".."))
if ([string]::IsNullOrWhiteSpace($CertificatePath)) {
    $CertificatePath = Join-Path $projectRoot "dist\markup-diff-review-development.cer"
}
if ([string]::IsNullOrWhiteSpace($MsixPath)) {
    $MsixPath = Join-Path $projectRoot "dist\markup-diff-review-windows-x64.msix"
}

# 昇格前に入力を検査し、存在しないファイルや別のMSIXに対してUACを表示しない。
if (-not (Test-Path -LiteralPath $CertificatePath -PathType Leaf)) {
    throw "公開証明書が見つからない: $CertificatePath"
}
if (-not (Test-Path -LiteralPath $MsixPath -PathType Leaf)) {
    throw "署名済みMSIXが見つからない: $MsixPath"
}
$CertificatePath = (Resolve-Path -LiteralPath $CertificatePath).ProviderPath
$MsixPath = (Resolve-Path -LiteralPath $MsixPath).ProviderPath

function Assert-MsixSignature {
    <#
    .SYNOPSIS
    MSIXの署名者と署名状態を検証し、初回登録前だけ未信頼ルートを許容する。
    .PARAMETER Path
    検証対象の署名済みMSIXの絶対パス。
    .PARAMETER Certificate
    MSIXの署名者と一致しなければならない公開証明書。
    .PARAMETER AllowUntrustedRoot
    登録前のCERT_E_UNTRUSTEDROOTだけを許容する。登録後は指定しない。
    #>
    param(
        [string]$Path,
        [System.Security.Cryptography.X509Certificates.X509Certificate2]$Certificate,
        [switch]$AllowUntrustedRoot
    )

    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    Write-Host "MSIX signature: $($signature.Status) / $($signature.StatusMessage)"
    if ($null -eq $signature.SignerCertificate) {
        throw "MSIXに署名証明書がない: $Path"
    }
    if ($signature.SignerCertificate.Thumbprint -ne $Certificate.Thumbprint) {
        throw "CERとMSIXの署名証明書が一致しない: $Path"
    }
    # PowerShellは0x800B0109をUnknownErrorへ分類し、OSのWin32Exception.Messageを表示する。
    # 同じOSで生成した診断文との一致に限定し、別のUnknownErrorや明示的不信頼は許容しない。
    $untrustedRootMessage = [System.ComponentModel.Win32Exception]::new(-2146762487).Message
    $untrustedRoot = $signature.Status -eq "UnknownError" -and `
        $signature.StatusMessage -ceq $untrustedRootMessage
    if ($signature.Status -ne "Valid" -and -not ($AllowUntrustedRoot -and $untrustedRoot)) {
        throw "MSIXの署名を検証できない: $($signature.Status) / $($signature.StatusMessage) / $Path"
    }
}

function Register-MsixCertificate {
    <#
    .SYNOPSIS
    公開証明書を登録して署名を再検証し、失敗時は新規登録だけを取り消す。
    .PARAMETER PublicCertificatePath
    TrustedPeopleへ登録するCERの絶対パス。
    .PARAMETER PackagePath
    登録後に署名を再検証するMSIXの絶対パス。
    .PARAMETER Certificate
    登録と署名者照合の対象公開証明書。
    #>
    param(
        [string]$PublicCertificatePath,
        [string]$PackagePath,
        [System.Security.Cryptography.X509Certificates.X509Certificate2]$Certificate
    )

    $trustedPath = "Cert:\LocalMachine\TrustedPeople\$($Certificate.Thumbprint)"
    $importedCertificate = $null
    try {
        $importedCertificate = Import-Certificate -FilePath $PublicCertificatePath `
            -CertStoreLocation "Cert:\LocalMachine\TrustedPeople"
        if (-not (Test-Path -LiteralPath $trustedPath -PathType Leaf)) {
            throw "公開証明書の登録を確認できない: $trustedPath"
        }
        Assert-MsixSignature -Path $PackagePath -Certificate $Certificate
    } catch {
        if ($null -ne $importedCertificate) {
            Remove-Item -LiteralPath $trustedPath -Force
        }
        throw
    }
}

$certificate = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($CertificatePath)
try {
    if ($certificate.HasPrivateKey) {
        throw "公開証明書に秘密鍵が含まれている: $CertificatePath"
    }
    $now = Get-Date
    if ($now -lt $certificate.NotBefore -or $now -ge $certificate.NotAfter) {
        throw "公開証明書の有効期間外である: $CertificatePath"
    }
    # 初回登録前だけ信頼未設定を許容し、以後の全経路でValidを必須とする。
    Assert-MsixSignature -Path $MsixPath -Certificate $certificate -AllowUntrustedRoot

    $trustedPath = "Cert:\LocalMachine\TrustedPeople\$($certificate.Thumbprint)"
    if (Test-Path -LiteralPath $trustedPath -PathType Leaf) {
        Assert-MsixSignature -Path $MsixPath -Certificate $certificate
        Write-Host "登録済み: $trustedPath" -ForegroundColor Green
        return
    }

    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [System.Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Write-Host "LocalMachine\TrustedPeopleへの登録には管理者権限が必要である。UACを表示する。"
        # Start-ProcessはArgumentListを結合するため、空白を含む各パスを明示的に引用する。
        $arguments = @(
            "-NoProfile"
            "-ExecutionPolicy", "Bypass"
            "-File", ('"{0}"' -f $MyInvocation.MyCommand.Path)
            "-CertificatePath", ('"{0}"' -f $CertificatePath)
            "-MsixPath", ('"{0}"' -f $MsixPath)
        )
        $elevated = Start-Process -FilePath "powershell.exe" -Verb RunAs `
            -ArgumentList $arguments -Wait -PassThru
        if ($elevated.ExitCode -ne 0) {
            throw "管理者権限での証明書登録に失敗した。終了コード: $($elevated.ExitCode)"
        }
        if (-not (Test-Path -LiteralPath $trustedPath -PathType Leaf)) {
            throw "管理者権限で実行した後も証明書を確認できない: $trustedPath"
        }
        Assert-MsixSignature -Path $MsixPath -Certificate $certificate
        Write-Host "登録済み: $trustedPath" -ForegroundColor Green
        return
    }

    # 今回追加した証明書だけをrollbackし、別経路の登録済み証明書は削除しない。
    Register-MsixCertificate -PublicCertificatePath $CertificatePath `
        -PackagePath $MsixPath -Certificate $certificate
    Write-Host "登録完了: $trustedPath" -ForegroundColor Green
} finally {
    $certificate.Dispose()
}
