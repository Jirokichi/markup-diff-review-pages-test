"""MSIX manifestの生成と構造検証を提供する。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from html import escape
from pathlib import Path, PureWindowsPath
import re
import xml.etree.ElementTree as ET

from markup_diff_review import __version__

FOUNDATION_NAMESPACE = "http://schemas.microsoft.com/appx/manifest/foundation/windows10"
UAP_NAMESPACE = "http://schemas.microsoft.com/appx/manifest/uap/windows10"
PLACEHOLDER_PATTERN = re.compile(r"{{[A-Z0-9_]+}}")
PACKAGE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9.-]{3,50}$")
WINDOWS_VERSION_PATTERN = re.compile(r"^\d+(?:\.\d+){2,3}$")
SUPPORTED_ARCHITECTURES = frozenset({"x64", "x86", "arm64"})
REQUIRED_REFERENCE_ATTRIBUTES = (
    (f"{{{FOUNDATION_NAMESPACE}}}Application", "Executable"),
    (f"{{{UAP_NAMESPACE}}}VisualElements", "Square150x150Logo"),
    (f"{{{UAP_NAMESPACE}}}VisualElements", "Square44x44Logo"),
)


@dataclass(frozen=True)
class MsixManifestSettings:
    """MSIX manifestへ埋め込む検証済み設定を保持する。

    Attributes:
        package_name: 更新時に維持するPackage Identity Name。
        publisher: 署名証明書Subjectと完全一致させるPublisher。
        publisher_display_name: Windows UIへ表示する発行者名。
        version: 4要素のMSIXバージョン。
        architecture: パッケージのプロセッサアーキテクチャ。
        executable_name: appディレクトリ配下の実行ファイル名。
        display_name: Windows UIへ表示するアプリ名。
        description: Windows UIへ表示する説明。
        max_version_tested: 検証対象とした最大Windowsバージョン。
        default_language: パッケージの既定言語。
    """

    package_name: str
    publisher: str
    publisher_display_name: str
    version: str
    architecture: str
    executable_name: str
    display_name: str = "Markup Diff Review"
    description: str = "AntoraサイトのHTML差分をローカルでレビューする。"
    max_version_tested: str = "10.0.26100.0"
    default_language: str = "ja-JP"


def normalize_msix_version(version: str) -> str:
    """Pythonパッケージのリリース版をMSIXの4要素へ正規化する。

    Args:
        version: 3要素または4要素の数値リリースバージョン。

    Raises:
        ValueError: pre/dev/local版、要素数違反、または範囲外の場合。

    Returns:
        `Major.Minor.Build.Revision`形式のバージョン。
    """
    if WINDOWS_VERSION_PATTERN.fullmatch(version) is None:
        raise ValueError(f"MSIXバージョンへ変換できないリリース版である: {version}")
    values = [int(value) for value in version.split(".")]
    if any(value > 65535 for value in values):
        raise ValueError(f"MSIXバージョン要素が範囲外である: {version}")
    if len(values) == 3:
        values.append(0)
    return ".".join(str(value) for value in values)


def write_msix_manifest(
    template_path: Path,
    destination: Path,
    *,
    settings: MsixManifestSettings,
    staging_root: Path | None = None,
) -> Path:
    """テンプレートを展開して検証済みmanifestを書き出す。

    Args:
        template_path: AppxManifestテンプレート。
        destination: 生成先。
        settings: manifestへ埋め込む値。
        staging_root: 参照ファイルの存在を検証するstagingルート。

    Raises:
        FileNotFoundError: テンプレートまたは参照ファイルがない場合。
        ValueError: 設定または生成manifestが不正な場合。

    Returns:
        生成したmanifestパス。
    """
    _validate_settings(settings)
    template = template_path.read_text(encoding="utf-8")
    replacements = {
        "{{PACKAGE_NAME}}": settings.package_name,
        "{{PUBLISHER}}": settings.publisher,
        "{{PUBLISHER_DISPLAY_NAME}}": settings.publisher_display_name,
        "{{VERSION}}": settings.version,
        "{{ARCHITECTURE}}": settings.architecture,
        "{{EXE_NAME}}": settings.executable_name,
        "{{DISPLAY_NAME}}": settings.display_name,
        "{{DESCRIPTION}}": settings.description,
        "{{MAX_VERSION_TESTED}}": settings.max_version_tested,
        "{{DEFAULT_LANGUAGE}}": settings.default_language,
    }
    manifest = template
    for placeholder, value in replacements.items():
        manifest = manifest.replace(placeholder, escape(value, quote=True))
    unresolved = PLACEHOLDER_PATTERN.findall(manifest)
    if unresolved:
        raise ValueError(f"未解決のMSIX manifest値がある: {', '.join(unresolved)}")
    validate_msix_manifest(manifest, settings=settings, staging_root=staging_root)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(manifest, encoding="utf-8", newline="\n")
    return destination


def validate_msix_manifest(
    manifest: str,
    *,
    settings: MsixManifestSettings,
    staging_root: Path | None = None,
) -> None:
    """生成済みmanifestのIdentityと参照ファイルを検証する。

    Args:
        manifest: UTF-8のAppxManifest本文。
        settings: 期待するmanifest設定。
        staging_root: 参照ファイルの存在を検証するstagingルート。

    Raises:
        FileNotFoundError: staging内の参照ファイルがない場合。
        ValueError: XML、Identity、または参照パスが不正な場合。
    """
    if PLACEHOLDER_PATTERN.search(manifest):
        raise ValueError("MSIX manifestに未解決のプレースホルダーがある。")
    try:
        root = ET.fromstring(manifest)
    except ET.ParseError as exc:
        raise ValueError("MSIX manifestをXMLとして解析できない。") from exc
    identity = root.find(f"{{{FOUNDATION_NAMESPACE}}}Identity")
    if identity is None:
        raise ValueError("MSIX manifestにIdentityがない。")
    expected_identity = {
        "Name": settings.package_name,
        "Publisher": settings.publisher,
        "Version": settings.version,
        "ProcessorArchitecture": settings.architecture,
    }
    for attribute, expected in expected_identity.items():
        if identity.get(attribute) != expected:
            raise ValueError(f"MSIX Identity {attribute}が期待値と一致しない。")
    properties_logo = root.find(
        f".//{{{FOUNDATION_NAMESPACE}}}Properties/" f"{{{FOUNDATION_NAMESPACE}}}Logo"
    )
    if properties_logo is None or not properties_logo.text:
        raise ValueError("MSIX manifestの参照がない: Logo")
    if staging_root is not None:
        _validate_staged_reference(staging_root, properties_logo.text)
    for element_name, attribute in REQUIRED_REFERENCE_ATTRIBUTES:
        element = root.find(f".//{element_name}")
        if element is None or not element.get(attribute):
            raise ValueError(f"MSIX manifestの参照がない: {attribute}")
        if staging_root is not None:
            _validate_staged_reference(staging_root, element.get(attribute, ""))


def _validate_settings(settings: MsixManifestSettings) -> None:
    """manifest設定の形式を検証する。

    Args:
        settings: 検証対象。

    Raises:
        ValueError: 必須値または形式が不正な場合。
    """
    if PACKAGE_NAME_PATTERN.fullmatch(settings.package_name) is None:
        raise ValueError(
            "MSIX Package Nameは3～50文字の英数字・ピリオド・ハイフンで指定する。"
        )
    for field_name, value in (
        ("Publisher", settings.publisher),
        ("PublisherDisplayName", settings.publisher_display_name),
        ("Executable", settings.executable_name),
        ("DisplayName", settings.display_name),
        ("Description", settings.description),
    ):
        if not value.strip():
            raise ValueError(f"MSIX {field_name}は空にできない。")
    if settings.version != normalize_msix_version(settings.version):
        raise ValueError("MSIX Versionは正規化済みの4要素で指定する。")
    if settings.architecture not in SUPPORTED_ARCHITECTURES:
        raise ValueError(f"MSIX architectureが対象外である: {settings.architecture}")
    windows_executable = PureWindowsPath(settings.executable_name)
    if windows_executable.is_absolute() or len(windows_executable.parts) != 1:
        raise ValueError("MSIX実行ファイル名にディレクトリや絶対パスを指定できない。")


def _validate_staged_reference(staging_root: Path, windows_reference: str) -> None:
    """Windows相対参照がstagingルート内に存在することを検証する。

    Args:
        staging_root: stagingルート。
        windows_reference: manifest内のWindows相対パス。

    Raises:
        FileNotFoundError: 参照先が存在しない場合。
        ValueError: 絶対パスまたは親参照を含む場合。
    """
    reference = PureWindowsPath(windows_reference)
    if reference.is_absolute() or ".." in reference.parts:
        raise ValueError(f"MSIX manifestに安全でない参照がある: {windows_reference}")
    resolved_reference = staging_root.joinpath(*reference.parts)
    if not resolved_reference.is_file():
        raise FileNotFoundError(resolved_reference)


def _build_argument_parser() -> argparse.ArgumentParser:
    """manifest生成CLIの引数parserを返す。

    Returns:
        設定済みArgumentParser。
    """
    parser = argparse.ArgumentParser(description="MSIX manifestを生成・検証する。")
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--staging-root", type=Path, required=True)
    parser.add_argument("--package-name", required=True)
    parser.add_argument("--publisher", required=True)
    parser.add_argument("--publisher-display-name", required=True)
    parser.add_argument("--version", default=__version__)
    parser.add_argument(
        "--architecture", choices=sorted(SUPPORTED_ARCHITECTURES), required=True
    )
    parser.add_argument("--executable-name", required=True)
    return parser


def main() -> None:
    """コマンドライン引数からMSIX manifestを生成する。"""
    arguments = _build_argument_parser().parse_args()
    settings = MsixManifestSettings(
        package_name=arguments.package_name,
        publisher=arguments.publisher,
        publisher_display_name=arguments.publisher_display_name,
        version=normalize_msix_version(arguments.version),
        architecture=arguments.architecture,
        executable_name=arguments.executable_name,
    )
    write_msix_manifest(
        arguments.template,
        arguments.output,
        settings=settings,
        staging_root=arguments.staging_root,
    )
    print(
        f"MSIX manifest generated: {arguments.output} "
        f"identity={settings.package_name} version={settings.version}"
    )


if __name__ == "__main__":
    main()
