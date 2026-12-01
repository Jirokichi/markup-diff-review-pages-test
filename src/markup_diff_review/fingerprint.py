"""HTMLと本文内ローカル画像によるページ早期判定を提供する。"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Literal
from urllib.parse import unquote, urlsplit

from markup_diff_review.extractor import extract_image_dependencies
from markup_diff_review.models import SitePage

FileFingerprintState = Literal["present", "missing"]
PageFingerprintOutcome = Literal["match", "different", "fallback", "not_applicable"]
ImageReferenceKind = Literal["local", "external", "embedded"]


@dataclass(frozen=True, slots=True)
class FileFingerprint:
    """ローカルファイルの存在状態と内容フィンガープリントを表す。"""

    state: FileFingerprintState
    binary_sha256: str | None = None
    binary_size: int | None = None


@dataclass(slots=True)
class FileFingerprintCache:
    """1回の比較実行でファイルフィンガープリントを再利用する。"""

    _values: dict[Path, FileFingerprint] = field(default_factory=dict)

    def fingerprint(self, path: Path) -> FileFingerprint:
        """ファイルのSHA-256とサイズを取得し、同じ実パスでは再利用する。

        Args:
            path: 読み取るローカルファイルパス。

        Raises:
            OSError: 通常ファイルでない場合または読み取りに失敗した場合。

        Returns:
            存在状態、SHA-256、バイトサイズ。
        """
        cache_key = path.resolve(strict=False)
        cached = self._values.get(cache_key)
        if cached is not None:
            return cached

        if not cache_key.exists():
            result = FileFingerprint(state="missing")
            self._values[cache_key] = result
            return result
        if not cache_key.is_file():
            raise OSError(f"通常ファイルではない: {cache_key}")

        binary_sha256, binary_size = fingerprint_file(cache_key)
        result = FileFingerprint(
            state="present",
            binary_sha256=binary_sha256,
            binary_size=binary_size,
        )
        self._values[cache_key] = result
        return result


@dataclass(frozen=True, slots=True)
class PageFingerprintComparison:
    """ページ早期判定の結果とフェーズ別処理時間を表す。"""

    outcome: PageFingerprintOutcome
    html_seconds: float = 0.0
    image_seconds: float = 0.0
    image_reference_count: int = 0
    reason: str | None = None


def compare_page_fingerprints(
    page: SitePage,
    *,
    old_site: Path,
    new_site: Path,
    cache: FileFingerprintCache,
) -> PageFingerprintComparison:
    """commonページのHTMLと本文内ローカル画像が同一か判定する。

    Args:
        page: old/newサイト間で突き合わせたHTMLページ。
        old_site: 比較元サイトのルートフォルダー。
        new_site: 比較先サイトのルートフォルダー。
        cache: 比較実行内で共有するファイルフィンガープリントキャッシュ。

    Returns:
        一致、不一致、フォールバック、対象外のいずれかと処理時間。
    """
    if page.presence != "common" or page.old_path is None or page.new_path is None:
        return PageFingerprintComparison(outcome="not_applicable")

    html_started_at = perf_counter()
    try:
        old_html = cache.fingerprint(page.old_path)
        new_html = cache.fingerprint(page.new_path)
    except OSError as exc:
        return PageFingerprintComparison(
            outcome="fallback",
            html_seconds=perf_counter() - html_started_at,
            reason=str(exc),
        )
    html_seconds = perf_counter() - html_started_at
    if old_html.state != "present" or new_html.state != "present":
        return PageFingerprintComparison(
            outcome="fallback",
            html_seconds=html_seconds,
            reason="HTMLファイルが見つからない",
        )
    if (
        old_html.binary_sha256 != new_html.binary_sha256
        or old_html.binary_size != new_html.binary_size
    ):
        return PageFingerprintComparison(
            outcome="different",
            html_seconds=html_seconds,
        )

    image_started_at = perf_counter()
    try:
        html = page.old_path.read_text(encoding="utf-8", errors="replace")
        dependencies = extract_image_dependencies(html)
    except OSError as exc:
        return PageFingerprintComparison(
            outcome="fallback",
            html_seconds=html_seconds,
            image_seconds=perf_counter() - image_started_at,
            reason=str(exc),
        )

    local_reference_count = 0
    for dependency in dependencies:
        reference_kind = image_reference_kind(dependency.source)
        if reference_kind != "local":
            continue
        local_reference_count += 1
        try:
            old_image_path = resolve_local_image_path(
                site_root=old_site,
                page_path=page.relative_path,
                source=dependency.source,
            )
            new_image_path = resolve_local_image_path(
                site_root=new_site,
                page_path=page.relative_path,
                source=dependency.source,
            )
            old_image = cache.fingerprint(old_image_path)
            new_image = cache.fingerprint(new_image_path)
        except (OSError, ValueError) as exc:
            return PageFingerprintComparison(
                outcome="fallback",
                html_seconds=html_seconds,
                image_seconds=perf_counter() - image_started_at,
                image_reference_count=local_reference_count,
                reason=str(exc),
            )
        if old_image != new_image:
            return PageFingerprintComparison(
                outcome="different",
                html_seconds=html_seconds,
                image_seconds=perf_counter() - image_started_at,
                image_reference_count=local_reference_count,
            )

    return PageFingerprintComparison(
        outcome="match",
        html_seconds=html_seconds,
        image_seconds=perf_counter() - image_started_at,
        image_reference_count=local_reference_count,
    )


def fingerprint_file(path: Path) -> tuple[str, int]:
    """ローカルファイルのSHA-256とバイトサイズをストリーミング計算する。

    Args:
        path: 読み取る通常ファイルパス。

    Returns:
        SHA-256のhex文字列とバイトサイズ。
    """
    digest = sha256()
    binary_size = 0
    with path.open("rb") as binary_file:
        for chunk in iter(lambda: binary_file.read(1024 * 1024), b""):
            binary_size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), binary_size


def image_reference_kind(source: str) -> ImageReferenceKind:
    """画像参照をローカル、外部、埋め込みへ分類する。

    Args:
        source: HTML属性から取得した画像参照値。

    Returns:
        参照の分類。
    """
    split_source = urlsplit(source)
    if split_source.scheme.lower() == "data":
        return "embedded"
    if split_source.scheme or split_source.netloc:
        return "external"
    return "local"


def resolve_local_image_path(
    *,
    site_root: Path,
    page_path: str,
    source: str,
) -> Path:
    """ローカル画像参照をサイトルート配下の安全なパスへ解決する。

    Args:
        site_root: old-siteまたはnew-siteのルートフォルダー。
        page_path: サイトルートからのHTMLページ相対パス。
        source: HTML属性から取得したローカル画像参照値。

    Raises:
        ValueError: ローカル参照でない場合、空パス、サイトルート外参照の場合。

    Returns:
        サイトルート配下へ解決したパス。ファイルが未作成でもパスを返す。
    """
    if image_reference_kind(source) != "local":
        raise ValueError("ローカル画像参照ではない")
    split_source = urlsplit(source)
    decoded_path = unquote(split_source.path)
    if not decoded_path.strip():
        raise ValueError("画像参照パスが空である")

    source_path = Path(decoded_path)
    if source_path.is_absolute():
        relative_path = Path(*source_path.parts[1:])
    else:
        relative_path = Path(page_path).parent / source_path

    root = site_root.resolve()
    resolved_path = (root / relative_path).resolve(strict=False)
    try:
        resolved_path.relative_to(root)
    except ValueError as exc:
        raise ValueError("ローカルサイト配下の画像ではない") from exc
    return resolved_path
