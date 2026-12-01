"""HTMLと本文内ローカル画像による早期判定を検証する。"""

from pathlib import Path

import pytest

import markup_diff_review.fingerprint as fingerprint_module
from markup_diff_review.fingerprint import (
    FileFingerprintCache,
    compare_page_fingerprints,
)
from markup_diff_review.models import SitePage


@pytest.mark.scenario("ADR-SC-009")
def test_adr_sc_009_matches_identical_html_and_local_images(
    tmp_path: Path,
) -> None:
    """ADR-SC-009: HTMLと本文内ローカル画像が同一なら早期一致と判定する。"""
    old_site, new_site = _write_sites(
        tmp_path,
        """
        <article class="doc">
          <p>Inline <img src="_images/inline.png" alt="Inline"></p>
        </article>
        """,
    )
    _write_image_pair(old_site, new_site, "inline.png", b"same-image")

    result = compare_page_fingerprints(
        _common_page(old_site, new_site),
        old_site=old_site,
        new_site=new_site,
        cache=FileFingerprintCache(),
    )

    assert result.outcome == "match"
    assert result.image_reference_count == 1
    assert result.html_seconds >= 0
    assert result.image_seconds >= 0


@pytest.mark.scenario("ADR-SC-009")
def test_adr_sc_009_detects_changed_missing_and_srcset_images(
    tmp_path: Path,
) -> None:
    """ADR-SC-009: srcset内容変更と画像の片側欠落を早期不一致として検出する。"""
    html = """
    <article class="doc">
      <picture>
        <source srcset="_images/small.png 1x, _images/large.png 2x">
        <img src="_images/fallback.png" alt="Diagram">
      </picture>
    </article>
    """
    old_site, new_site = _write_sites(tmp_path, html)
    _write_image_pair(old_site, new_site, "small.png", b"small")
    _write_image_pair(old_site, new_site, "fallback.png", b"fallback")
    (old_site / "example" / "_images" / "large.png").write_bytes(b"old-large")
    (new_site / "example" / "_images" / "large.png").write_bytes(b"new-large")

    changed_result = compare_page_fingerprints(
        _common_page(old_site, new_site),
        old_site=old_site,
        new_site=new_site,
        cache=FileFingerprintCache(),
    )
    assert changed_result.outcome == "different"

    (new_site / "example" / "_images" / "large.png").write_bytes(b"old-large")
    (new_site / "example" / "_images" / "fallback.png").unlink()
    missing_result = compare_page_fingerprints(
        _common_page(old_site, new_site),
        old_site=old_site,
        new_site=new_site,
        cache=FileFingerprintCache(),
    )
    assert missing_result.outcome == "different"


@pytest.mark.scenario("ADR-SC-009")
def test_adr_sc_009_falls_back_for_unsafe_or_unreadable_local_references(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-009: サイト外参照と読取失敗では安全側へフォールバックする。"""
    unsafe_html = """
    <article class="doc"><img src="../../../outside.png" alt="Unsafe"></article>
    """
    unsafe_old, unsafe_new = _write_sites(tmp_path / "unsafe", unsafe_html)
    unsafe_result = compare_page_fingerprints(
        _common_page(unsafe_old, unsafe_new),
        old_site=unsafe_old,
        new_site=unsafe_new,
        cache=FileFingerprintCache(),
    )
    assert unsafe_result.outcome == "fallback"
    assert unsafe_result.reason == "ローカルサイト配下の画像ではない"

    readable_html = """
    <article class="doc"><img src="_images/diagram.png" alt="Diagram"></article>
    """
    old_site, new_site = _write_sites(tmp_path / "unreadable", readable_html)
    _write_image_pair(old_site, new_site, "diagram.png", b"same-image")
    original_fingerprint_file = fingerprint_module.fingerprint_file

    def fail_for_image(path: Path) -> tuple[str, int]:
        """画像ファイルだけ読み取り失敗を再現する。"""
        if path.suffix == ".png":
            raise OSError("画像を読み取れない")
        return original_fingerprint_file(path)

    monkeypatch.setattr(fingerprint_module, "fingerprint_file", fail_for_image)
    unreadable_result = compare_page_fingerprints(
        _common_page(old_site, new_site),
        old_site=old_site,
        new_site=new_site,
        cache=FileFingerprintCache(),
    )
    assert unreadable_result.outcome == "fallback"
    assert unreadable_result.reason == "画像を読み取れない"


@pytest.mark.scenario("ADR-SC-009")
def test_adr_sc_009_ignores_external_and_embedded_images(tmp_path: Path) -> None:
    """ADR-SC-009: 外部URLを取得せずdata URLはHTMLハッシュだけで判定する。"""
    old_site, new_site = _write_sites(
        tmp_path,
        """
        <article class="doc">
          <img src="https://example.com/diagram.png" alt="Remote">
          <img src="data:image/png;base64,c2FtZQ==" alt="Embedded">
        </article>
        """,
    )

    result = compare_page_fingerprints(
        _common_page(old_site, new_site),
        old_site=old_site,
        new_site=new_site,
        cache=FileFingerprintCache(),
    )

    assert result.outcome == "match"
    assert result.image_reference_count == 0


@pytest.mark.scenario("ADR-SC-009")
def test_adr_sc_009_reuses_cached_file_fingerprints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-009: 同じ実ファイルのSHA-256計算を比較実行内で再利用する。"""
    image_path = tmp_path / "shared.png"
    image_path.write_bytes(b"shared-image")
    calls: list[Path] = []
    original_fingerprint_file = fingerprint_module.fingerprint_file

    def count_fingerprint(path: Path) -> tuple[str, int]:
        """実ファイルのハッシュ計算回数を記録する。"""
        calls.append(path)
        return original_fingerprint_file(path)

    monkeypatch.setattr(fingerprint_module, "fingerprint_file", count_fingerprint)
    cache = FileFingerprintCache()

    first = cache.fingerprint(image_path)
    second = cache.fingerprint(image_path)

    assert first == second
    assert calls == [image_path.resolve()]


def _write_sites(tmp_path: Path, html: str) -> tuple[Path, Path]:
    """同じHTMLを持つold/newサイトを作る。

    Args:
        tmp_path: サイトを配置する一時フォルダー。
        html: old/newへ書き込むHTML。

    Returns:
        old-siteとnew-siteのパス。
    """
    old_site = tmp_path / "old-site"
    new_site = tmp_path / "new-site"
    (old_site / "example" / "_images").mkdir(parents=True)
    (new_site / "example" / "_images").mkdir(parents=True)
    (old_site / "example" / "index.html").write_text(html, encoding="utf-8")
    (new_site / "example" / "index.html").write_text(html, encoding="utf-8")
    return old_site, new_site


def _write_image_pair(
    old_site: Path,
    new_site: Path,
    name: str,
    content: bytes,
) -> None:
    """old/newサイトへ同じ画像ファイルを書く。

    Args:
        old_site: 比較元サイト。
        new_site: 比較先サイト。
        name: `_images`配下のファイル名。
        content: 書き込むバイト列。
    """
    (old_site / "example" / "_images" / name).write_bytes(content)
    (new_site / "example" / "_images" / name).write_bytes(content)


def _common_page(old_site: Path, new_site: Path) -> SitePage:
    """テストサイトのcommonページを返す。

    Args:
        old_site: 比較元サイト。
        new_site: 比較先サイト。

    Returns:
        `example/index.html`の突き合わせ結果。
    """
    return SitePage(
        relative_path="example/index.html",
        old_path=old_site / "example" / "index.html",
        new_path=new_site / "example" / "index.html",
        presence="common",
    )
