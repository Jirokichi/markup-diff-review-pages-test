"""MSIX manifest生成と配布資産を検証するテストである。"""

from pathlib import Path
import shutil
import struct
import subprocess
from textwrap import dedent
import xml.etree.ElementTree as ET

import pytest

from markup_diff_review import msix

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_TEMPLATE = PROJECT_ROOT / "msix/AppxManifest.template.xml"
ASSET_DIRECTORY = PROJECT_ROOT / "msix/Assets"


@pytest.mark.scenario("ADR-SC-041")
def test_adr_sc_041_normalizes_release_version_for_msix() -> None:
    """ADR-SC-041: リリース版を4要素のMSIX Versionへ正規化する。"""
    assert msix.normalize_msix_version("0.4.2") == "0.4.2.0"
    assert msix.normalize_msix_version("1.2.3.4") == "1.2.3.4"

    for invalid_version in ("0.4", "0.4.2rc1", "0.4.2+local", "1.2.3.4.5", "1.2.65536"):
        with pytest.raises(ValueError):
            msix.normalize_msix_version(invalid_version)


@pytest.mark.scenario("ADR-SC-041")
def test_adr_sc_041_generates_manifest_with_external_identity_and_assets(
    tmp_path: Path,
) -> None:
    """ADR-SC-041: 外部Identityを展開し、manifest参照がstaging内に存在する。"""
    executable_name = "markup-diff-review-windows-x64.exe"
    for relative_path in (
        Path("app") / executable_name,
        Path("Assets/StoreLogo.png"),
        Path("Assets/Square150x150Logo.png"),
        Path("Assets/Square44x44Logo.png"),
    ):
        path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")
    settings = msix.MsixManifestSettings(
        package_name="MarkupDiffReview.Development",
        publisher="CN=Example & Development",
        publisher_display_name="Example & Development",
        version="0.4.2.0",
        architecture="x64",
        executable_name=executable_name,
    )

    manifest_path = msix.write_msix_manifest(
        MANIFEST_TEMPLATE,
        tmp_path / "AppxManifest.xml",
        settings=settings,
        staging_root=tmp_path,
    )

    manifest_text = manifest_path.read_text(encoding="utf-8")
    assert "{{" not in manifest_text
    assert "CN=Example &amp; Development" in manifest_text
    root = ET.fromstring(manifest_text)
    identity = root.find(f"{{{msix.FOUNDATION_NAMESPACE}}}Identity")
    assert identity is not None
    assert identity.attrib == {
        "Name": "MarkupDiffReview.Development",
        "Publisher": "CN=Example & Development",
        "Version": "0.4.2.0",
        "ProcessorArchitecture": "x64",
    }
    application = root.find(f".//{{{msix.FOUNDATION_NAMESPACE}}}Application")
    assert application is not None
    assert application.get("Executable") == f"app\\{executable_name}"


@pytest.mark.scenario("ADR-SC-041")
def test_adr_sc_041_rejects_invalid_identity_and_missing_reference(
    tmp_path: Path,
) -> None:
    """ADR-SC-041: 不正なIdentityと欠落したstaging参照を拒否する。"""
    invalid_settings = msix.MsixManifestSettings(
        package_name="invalid package name",
        publisher="CN=Development",
        publisher_display_name="Development",
        version="0.4.2.0",
        architecture="x64",
        executable_name="markup-diff-review-windows-x64.exe",
    )
    with pytest.raises(ValueError, match="Package Name"):
        msix.write_msix_manifest(
            MANIFEST_TEMPLATE,
            tmp_path / "AppxManifest.xml",
            settings=invalid_settings,
            staging_root=tmp_path,
        )

    valid_settings = msix.MsixManifestSettings(
        package_name="MarkupDiffReview.Development",
        publisher="CN=Development",
        publisher_display_name="Development",
        version="0.4.2.0",
        architecture="x64",
        executable_name="markup-diff-review-windows-x64.exe",
    )
    with pytest.raises(FileNotFoundError):
        msix.write_msix_manifest(
            MANIFEST_TEMPLATE,
            tmp_path / "AppxManifest.xml",
            settings=valid_settings,
            staging_root=tmp_path,
        )


@pytest.mark.scenario("ADR-SC-041")
def test_adr_sc_041_msix_png_assets_have_manifest_dimensions() -> None:
    """ADR-SC-041: manifestが参照するPNG資産を所定サイズで保持する。"""
    expected_sizes = {
        "StoreLogo.png": (50, 50),
        "Square150x150Logo.png": (150, 150),
        "Square44x44Logo.png": (44, 44),
    }
    for asset_name, expected_size in expected_sizes.items():
        asset = (ASSET_DIRECTORY / asset_name).read_bytes()
        assert asset.startswith(b"\x89PNG\r\n\x1a\n")
        assert struct.unpack(">II", asset[16:24]) == expected_size


@pytest.mark.scenario("ADR-SC-041")
def test_adr_sc_041_signature_policy_and_registration_rollback(tmp_path: Path) -> None:
    """ADR-SC-041: 未信頼ルートだけを許容し、登録後の署名障害では証明書を削除する。

    Args:
        tmp_path: 実スクリプトの署名検証関数を実行する一時PowerShellファイルの保存先。
    """
    powershell = shutil.which("pwsh") or shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("PowerShellがない環境では署名ポリシーの実行検証を省略する")
    policy_test = tmp_path / "signature-policy.ps1"
    # 登録やUACを実行せず、実装の関数をASTから読み込み、OS署名APIの応答だけを置き換える。
    policy_test.write_text(
        dedent(r"""
            param([string]$RegistrationScript)
            $ErrorActionPreference = "Stop"
            [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
            $tokens = $null
            $errors = $null
            $ast = [System.Management.Automation.Language.Parser]::ParseFile(
                $RegistrationScript, [ref]$tokens, [ref]$errors)
            if ($errors.Count -ne 0) { throw "PowerShell syntax errors: $errors" }
            $functions = $ast.FindAll({ param($node)
                $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
                $node.Name -in @("Assert-MsixSignature", "Register-MsixCertificate")
            }, $true)
            if ($functions.Count -ne 2) { throw "Signature policy functions missing" }
            foreach ($function in $functions) { Invoke-Expression $function.Extent.Text }
            function Get-AuthenticodeSignature {
                param([string]$LiteralPath)
                return $script:testSignature
            }
            $rsa = [System.Security.Cryptography.RSA]::Create(2048)
            $request = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
                "CN=Policy Test", $rsa, [System.Security.Cryptography.HashAlgorithmName]::SHA256,
                [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
            $certificate = $request.CreateSelfSigned(
                [DateTimeOffset]::Now.AddDays(-1), [DateTimeOffset]::Now.AddDays(1))
            $rootMessage = [System.ComponentModel.Win32Exception]::new(-2146762487).Message
            $cases = @(
                @{ Status="Valid"; Message=""; Allow=$false; Accept=$true; Signer="match" },
                @{ Status="UnknownError"; Message=$rootMessage; Allow=$true; Accept=$true; Signer="match" },
                @{ Status="UnknownError"; Message=$rootMessage; Allow=$false; Accept=$false; Signer="match" },
                @{ Status="UnknownError"; Message="unrelated error"; Allow=$true; Accept=$false; Signer="match" },
                @{ Status="NotTrusted"; Message="explicit distrust"; Allow=$true; Accept=$false; Signer="match" },
                @{ Status="HashMismatch"; Message="tampered"; Allow=$true; Accept=$false; Signer="match" },
                @{ Status="NotSigned"; Message="unsigned"; Allow=$true; Accept=$false; Signer="none" },
                @{ Status="Valid"; Message=""; Allow=$true; Accept=$false; Signer="other" }
            )
            try {
                foreach ($case in $cases) {
                    $signer = if ($case.Signer -eq "match") { $certificate }
                        elseif ($case.Signer -eq "other") { [pscustomobject]@{ Thumbprint="other" } }
                        else { $null }
                    $script:testSignature = [pscustomobject]@{
                        Status=$case.Status; StatusMessage=$case.Message; SignerCertificate=$signer
                    }
                    $accepted = $true
                    try {
                        Assert-MsixSignature -Path "test.msix" -Certificate $certificate `
                            -AllowUntrustedRoot:$case.Allow
                    } catch { $accepted = $false }
                    if ($accepted -ne $case.Accept) {
                        throw "Unexpected result: $($case.Status) / $($case.Signer) / $($case.Allow)"
                    }
                }
                function Import-Certificate {
                    param([string]$FilePath, [string]$CertStoreLocation)
                    $script:registered = $true
                    return $certificate
                }
                function Test-Path {
                    param([string]$LiteralPath, [string]$PathType)
                    return $script:registered
                }
                function Remove-Item {
                    param([string]$LiteralPath, [switch]$Force)
                    $script:registered = $false
                    $script:removals++
                }
                foreach ($status in @("Valid", "HashMismatch", "UnknownError")) {
                    $script:registered = $false
                    $script:removals = 0
                    $script:testSignature = [pscustomobject]@{
                        Status=$status; StatusMessage=$rootMessage; SignerCertificate=$certificate
                    }
                    $accepted = $true
                    try {
                        Register-MsixCertificate -PublicCertificatePath "test.cer" `
                            -PackagePath "test.msix" -Certificate $certificate
                    } catch { $accepted = $false }
                    $expected = $status -eq "Valid"
                    if ($accepted -ne $expected -or $script:registered -ne $expected) {
                        throw "Registration rollback failed: $status"
                    }
                    if (-not $expected -and $script:removals -ne 1) {
                        throw "Failed signature must remove newly registered certificate"
                    }
                }
            } finally {
                $certificate.Dispose()
                $rsa.Dispose()
            }
            Write-Output "8 signature policy and 3 registration cases passed"
            """),
        encoding="utf-8-sig",
    )
    result = subprocess.run(
        [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(policy_test),
            "-RegistrationScript",
            str(PROJECT_ROOT / "bin/install-msix-certificate.ps1"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "8 signature policy and 3 registration cases passed" in result.stdout
