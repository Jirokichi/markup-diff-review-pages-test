#!/usr/bin/env python3
"""Antora生成済みAsciiDoc制約サンプルを固定テスト資産へ同期する。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess

from bs4 import BeautifulSoup

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = PROJECT_ROOT / "sample" / "asciidoc-edge-cases"
FIXTURE_ROOT = PROJECT_ROOT / "tests" / "fixtures" / "asciidoc-edge-cases"
SITE_RELATIVE_PATHS = (
    "index.html",
    "diff-limitations/1.0/index.html",
    "diff-limitations/1.0/adjacent-tables.html",
    "diff-limitations/1.0/code-block.html",
    "diff-limitations/1.0/custom-html.html",
    "diff-limitations/1.0/heading-anchor-id.html",
    "diff-limitations/1.0/inline-image-position.html",
    "diff-limitations/1.0/japanese-inline-diff.html",
    "diff-limitations/1.0/nested-list.html",
    "diff-limitations/1.0/silent-diffs.html",
    "diff-limitations/1.0/_images/marker.svg",
)
SOURCE_CONFIGURATION_PATHS = (
    "antora-playbook-old.yml",
    "antora-playbook-new.yml",
    "build.sh",
    "package.json",
    "package-lock.json",
)


def _source_files() -> tuple[Path, ...]:
    """Antora出力へ影響するサンプルソースと設定を列挙する。

    Returns:
        プロジェクトルートから参照できるソースファイルの列。
    """
    configured_files = tuple(
        SAMPLE_ROOT / relative_path for relative_path in SOURCE_CONFIGURATION_PATHS
    )
    content_files = tuple(
        sorted(
            path
            for side in ("old", "new")
            for path in (SAMPLE_ROOT / side).rglob("*")
            if path.is_file()
        )
    )
    return configured_files + content_files


def _sha256(path: Path) -> str:
    """ファイルのSHA-256を計算する。

    Args:
        path: ハッシュ対象ファイル。

    Returns:
        16進数表記のSHA-256。
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy_generated_sites() -> None:
    """old/newの生成HTML本文と参照画像を固定fixtureへ上書きする。"""
    for side in ("old", "new"):
        source_site = SAMPLE_ROOT / "build" / f"{side}-site"
        target_site = FIXTURE_ROOT / f"{side}-site"
        for relative_path in SITE_RELATIVE_PATHS:
            source_path = source_site / relative_path
            target_path = target_site / relative_path
            if not source_path.is_file():
                raise FileNotFoundError(
                    f"Antora生成ファイルが存在しない: {source_path}"
                )
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if source_path.suffix == ".html" and relative_path != "index.html":
                _write_article_fixture(source_path, target_path)
            else:
                shutil.copy2(source_path, target_path)


def _write_article_fixture(source_path: Path, target_path: Path) -> None:
    """Antora HTMLから比較対象本文だけを決定的なfixtureとして保存する。

    Args:
        source_path: Antoraが生成したHTMLファイル。
        target_path: 固定fixtureの出力先。
    """
    soup = BeautifulSoup(source_path.read_text(encoding="utf-8"), "lxml")
    article = soup.select_one("article.doc")
    if article is None:
        raise ValueError(f"article.docが存在しない: {source_path}")
    target_path.write_text(
        f"<!doctype html>\n<html><body>{article}</body></html>\n",
        encoding="utf-8",
    )


def _generated_fixture_files() -> tuple[Path, ...]:
    """同期対象となる固定fixtureファイルを列挙する。

    Returns:
        old/newサイトのHTMLと参照画像の列。
    """
    return tuple(
        FIXTURE_ROOT / f"{side}-site" / relative_path
        for side in ("old", "new")
        for relative_path in SITE_RELATIVE_PATHS
    )


def _write_source_manifest() -> None:
    """fixture生成時点のサンプルソースハッシュを保存する。"""
    source_hashes = {
        path.relative_to(PROJECT_ROOT).as_posix(): _sha256(path)
        for path in _source_files()
    }
    manifest = {
        "algorithm": "sha256",
        "files": source_hashes,
        "generated_files": {
            path.relative_to(PROJECT_ROOT).as_posix(): _sha256(path)
            for path in _generated_fixture_files()
        },
    }
    FIXTURE_ROOT.mkdir(parents=True, exist_ok=True)
    (FIXTURE_ROOT / "source-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    """Antoraをビルドし、比較対象だけをfixtureとして固定する。"""
    subprocess.run([str(SAMPLE_ROOT / "build.sh")], check=True, cwd=PROJECT_ROOT)
    _copy_generated_sites()
    _write_source_manifest()


if __name__ == "__main__":
    main()
