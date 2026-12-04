"""閲覧専用レビュー用パッケージの保存形式を検証する。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import zipfile

import pytest

from markup_diff_review.review_package import (
    REVIEW_PACKAGE_FORMAT_VERSION,
    ReviewPackageError,
    write_review_package,
)


@pytest.mark.scenario("ADR-SC-036")
def test_adr_sc_036_writes_versioned_manifest_and_verifiable_hashes(
    tmp_path: Path,
) -> None:
    """ADR-SC-036: 保存形式と各ファイル・全体ハッシュを検証できる。"""
    destination = tmp_path / "review.zip"
    files = {
        "index.html": b"<!doctype html><title>Review</title>",
        "assets/app.css": b"body { color: #123; }\n",
        "pages/page-0001-side-by-side.html": b"<!doctype html><p>Diff</p>",
    }

    returned_manifest = write_review_package(
        destination,
        comparison_id="cmp_0123456789abcdef",
        created_at="2026-09-12T01:02:03Z",
        comparison_mode="generated_sites",
        comparison_metadata={"label": "生成済みサイトを比較"},
        pages=(
            {
                "page_path": "guide/index.html",
                "status": "modified",
                "diff_block_ids": ["diff-guide-1"],
                "comments": [
                    {
                        "diff_block_id": "diff-guide-1",
                        "author": "Reviewer",
                        "body": "確認する",
                        "status": "open",
                        "created_at": "2026-09-12T01:00:00Z",
                    }
                ],
            },
        ),
        files=files,
    )

    assert destination.is_file()
    with zipfile.ZipFile(destination) as archive:
        assert set(archive.namelist()) == {*files, "manifest.json"}
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest == returned_manifest
        assert manifest["format_version"] == REVIEW_PACKAGE_FORMAT_VERSION
        assert manifest["comparison_id"] == "cmp_0123456789abcdef"
        assert manifest["created_at"] == "2026-09-12T01:02:03Z"
        assert manifest["comparison"]["mode"] == "generated_sites"
        assert manifest["pages"][0]["diff_block_ids"] == ["diff-guide-1"]
        assert manifest["pages"][0]["comments"][0]["status"] == "open"

        content_hasher = hashlib.sha256()
        for record in manifest["files"]:
            content = archive.read(record["path"])
            digest = hashlib.sha256(content).hexdigest()
            assert digest == record["sha256"]
            assert len(content) == record["size"]
            content_hasher.update(record["path"].encode("utf-8"))
            content_hasher.update(b"\0")
            content_hasher.update(digest.encode("ascii"))
            content_hasher.update(b"\n")
        assert content_hasher.hexdigest() == manifest["content_sha256"]


@pytest.mark.scenario("ADR-SC-036")
def test_adr_sc_036_rejects_unsafe_entries_without_partial_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-036: 危険な内部パスを拒否し不完全なZIPを残さない。"""
    destination = tmp_path / "review.zip"

    with pytest.raises(ReviewPackageError, match="unsafe review package path"):
        write_review_package(
            destination,
            comparison_id="cmp_unsafe",
            created_at="2026-09-12T01:02:03Z",
            comparison_mode="generated_sites",
            comparison_metadata={},
            pages=(),
            files={"../outside.html": b"unsafe"},
        )

    with pytest.raises(ReviewPackageError, match="unsafe review package path"):
        write_review_package(
            destination,
            comparison_id="cmp_current_directory",
            created_at="2026-09-12T01:02:03Z",
            comparison_mode="generated_sites",
            comparison_metadata={},
            pages=(),
            files={".": b"unsafe"},
        )

    assert not destination.exists()
    assert tuple(tmp_path.iterdir()) == ()

    def fail_to_write(*_args: object, **_kwargs: object) -> None:
        """ZIP書き出し途中のI/O失敗を再現する。"""
        raise OSError("simulated write failure")

    original_write = zipfile.ZipFile.writestr
    monkeypatch.setattr(zipfile.ZipFile, "writestr", fail_to_write)
    with pytest.raises(OSError, match="simulated write failure"):
        write_review_package(
            destination,
            comparison_id="cmp_failure",
            created_at="2026-09-12T01:02:03Z",
            comparison_mode="generated_sites",
            comparison_metadata={},
            pages=(),
            files={"index.html": b"partial"},
        )
    assert not destination.exists()
    assert tuple(tmp_path.iterdir()) == ()
    monkeypatch.setattr(zipfile.ZipFile, "writestr", original_write)

    destination.write_bytes(b"existing archive")
    with pytest.raises(ReviewPackageError, match="destination already exists"):
        write_review_package(
            destination,
            comparison_id="cmp_existing",
            created_at="2026-09-12T01:02:03Z",
            comparison_mode="generated_sites",
            comparison_metadata={},
            pages=(),
            files={"index.html": b"replacement"},
        )
    assert destination.read_bytes() == b"existing archive"


@pytest.mark.scenario("ADR-SC-052")
def test_adr_sc_052_preserves_destination_created_during_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-SC-052: ZIPの完成直前に出力先を取得した別の書き込みを保護する。"""
    destination = tmp_path / "review.zip"
    link = os.link

    def create_competing_file(temporary_path: Path, target: Path) -> None:
        """一時ZIPの確定時に出力先を作成して実際のリンク作成を呼ぶ。"""
        with zipfile.ZipFile(temporary_path) as archive:
            assert archive.testzip() is None
        target.write_bytes(b"concurrent output")
        link(temporary_path, target)

    monkeypatch.setattr(os, "link", create_competing_file)
    with pytest.raises(ReviewPackageError, match="destination already exists"):
        write_review_package(
            destination,
            comparison_id="cmp_race",
            created_at="2026-09-12T01:02:03Z",
            comparison_mode="generated_sites",
            comparison_metadata={},
            pages=(),
            files={"index.html": b"review"},
        )
    assert destination.read_bytes() == b"concurrent output"
    assert list(tmp_path.iterdir()) == [destination]
