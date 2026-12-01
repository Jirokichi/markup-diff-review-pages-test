"""サンプルHTMLの比較結果を検証するテストである。"""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re

import pytest

from markup_diff_review.differ import diff_blocks
from markup_diff_review.extractor import extract_blocks
from markup_diff_review.models import ContentBlock
from markup_diff_review.server import (
    DEFAULT_USER,
    ReviewState,
    build_page_detail,
    build_page_summaries,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EDGE_CASE_SOURCE_CONFIGURATION_PATHS = (
    "antora-playbook-old.yml",
    "antora-playbook-new.yml",
    "build.sh",
    "package.json",
    "package-lock.json",
)


def _asciidoc_support_rows(
    support_matrix: str,
) -> dict[str, tuple[str, ...]]:
    """構文別のサポート詳細を構文名と6項目へ変換する。

    Args:
        support_matrix: 仕様書から切り出した索引と詳細を含むAsciiDoc文字列。

    Returns:
        構文名をキー、構文名と6項目の値を順番に保持した辞書。
    """
    # 表の列幅に依存せず、索引の参照先と詳細項目の対応を検証する。
    expected_headers = (
        "主な生成HTML",
        "差分判定に使う情報",
        "表示だけ保持する情報",
        "対象外・現在の制約",
        "対応状態",
        "確認HTML・シナリオ",
    )
    entries = re.findall(
        r"^\[\[(syntax-support-\d+)\]\]\n==== ([^\n]+)\n\n" r"((?:[^\n]+:: [^\n]+\n)+)",
        support_matrix,
        re.MULTILINE,
    )
    index_targets = re.findall(r"\|<<(syntax-support-\d+),([^>]+)>>", support_matrix)
    assert entries
    assert index_targets == [(anchor, name) for anchor, name, _ in entries]
    assert len({name for _, name, _ in entries}) == len(entries)
    rows = {}
    for _, name, body in entries:
        fields = [line.split(":: ", maxsplit=1) for line in body.splitlines()]
        assert tuple(label for label, _ in fields) == expected_headers
        rows[name] = (name, *(value for _, value in fields))
    return rows


def _write_edge_case_html_fixture(
    site_root: Path,
    pages: dict[str, str],
) -> None:
    """現行のAsciiDoc制約を表す最小HTMLサイトを書き出す。

    Args:
        site_root: HTMLサイトを書き出すルートディレクトリ。
        pages: サイト相対パスとarticle.doc内部のHTMLを対応付けた辞書。
    """
    for relative_path, article_body in pages.items():
        output_path = site_root / relative_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            f'<html><body><article class="doc">{article_body}</article></body></html>',
            encoding="utf-8",
        )


def _edge_case_source_files(sample_dir: Path) -> tuple[Path, ...]:
    """Antora出力へ影響するサンプルソースと設定を列挙する。

    Args:
        sample_dir: AsciiDoc制約サンプルのルートディレクトリ。

    Returns:
        サンプルの設定ファイルとold/newコンテンツファイルの列。
    """
    configured_files = tuple(
        sample_dir / relative_path
        for relative_path in EDGE_CASE_SOURCE_CONFIGURATION_PATHS
    )
    content_files = tuple(
        sorted(
            path
            for side in ("old", "new")
            for path in (sample_dir / side).rglob("*")
            if path.is_file()
        )
    )
    return configured_files + content_files


def _file_sha256(path: Path) -> str:
    """ファイルのSHA-256を計算する。

    Args:
        path: ハッシュ対象ファイル。

    Returns:
        16進数表記のSHA-256。
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_sample_runner_scripts_are_executable_and_forward_cli_options() -> None:
    """各サンプルを1コマンドで起動するスクリプトのパスと引数転送を検証する。"""
    expected_site_paths = {
        "run-sample-example01.sh": (
            "sample/example01/old-site",
            "sample/example01/new-site",
        ),
        "run-sample-many-diffs.sh": (
            "sample/many-diffs/old-site",
            "sample/many-diffs/new-site",
        ),
        "run-sample-asciidoc-edge-cases.sh": (
            "sample/asciidoc-edge-cases/build/old-site",
            "sample/asciidoc-edge-cases/build/new-site",
        ),
    }

    for script_name, site_paths in expected_site_paths.items():
        script_path = PROJECT_ROOT / "bin" / script_name
        script = script_path.read_text(encoding="utf-8")

        assert os.access(script_path, os.X_OK)
        assert "exec uv run markup-diff-review" in script
        assert '"$@"' in script
        assert all(site_path in script for site_path in site_paths)

    edge_case_runner = (
        PROJECT_ROOT / "bin" / "run-sample-asciidoc-edge-cases.sh"
    ).read_text(encoding="utf-8")
    assert "npm ci" in edge_case_runner
    assert '"$SAMPLE_DIR/build.sh"' in edge_case_runner


def test_asciidoc_edge_case_sample_uses_parent_git_worktree() -> None:
    """AsciiDoc制約サンプルが入れ子Gitなしでold/newソースを対応付けることを検証する。"""
    sample_dir = PROJECT_ROOT / "sample" / "asciidoc-edge-cases"
    expected_pages = {
        "adjacent-tables.adoc",
        "code-block.adoc",
        "custom-html.adoc",
        "heading-anchor-id.adoc",
        "index.adoc",
        "inline-image-position.adoc",
        "japanese-inline-diff.adoc",
        "nested-list.adoc",
        "silent-diffs.adoc",
    }

    assert not (sample_dir / ".git").exists()
    for side in ("old", "new"):
        assert not (sample_dir / side / ".git").exists()
        page_dir = sample_dir / side / "modules" / "ROOT" / "pages"
        assert {path.name for path in page_dir.glob("*.adoc")} == expected_pages

        playbook = (sample_dir / f"antora-playbook-{side}.yml").read_text(
            encoding="utf-8"
        )
        assert "url: ../.." in playbook
        assert "worktrees: ." in playbook
        assert f"start_path: sample/asciidoc-edge-cases/{side}" in playbook


@pytest.mark.scenario("ADR-SC-014")
def test_adr_sc_014_antora_fixture_matches_sample_sources_and_status_baseline(
    tmp_path: Path,
) -> None:
    """ADR-SC-014: Antora生成fixtureが現行ソースと10ページの状態基準に一致することを検証する。"""
    sample_dir = PROJECT_ROOT / "sample" / "asciidoc-edge-cases"
    fixture_dir = PROJECT_ROOT / "tests" / "fixtures" / "asciidoc-edge-cases"
    manifest = json.loads(
        (fixture_dir / "source-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["algorithm"] == "sha256"

    source_hashes = {
        path.relative_to(PROJECT_ROOT).as_posix(): _file_sha256(path)
        for path in _edge_case_source_files(sample_dir)
    }
    assert manifest["files"] == source_hashes

    generated_files = tuple(
        path
        for side in ("old", "new")
        for path in (fixture_dir / f"{side}-site").rglob("*")
        if path.is_file()
    )
    generated_hashes = {
        path.relative_to(PROJECT_ROOT).as_posix(): _file_sha256(path)
        for path in generated_files
    }
    assert manifest["generated_files"] == generated_hashes
    for html_path in (path for path in generated_files if path.suffix == ".html"):
        html = html_path.read_text(encoding="utf-8")
        assert "file://" not in html
        assert str(PROJECT_ROOT) not in html

    state = ReviewState(
        old_site=fixture_dir / "old-site",
        new_site=fixture_dir / "new-site",
        db_path=tmp_path / "antora-fixture-review.sqlite3",
        user=DEFAULT_USER,
    )
    summaries = build_page_summaries(state)
    statuses = {summary.relative_path: summary.status for summary in summaries}
    expected_modified = {
        "diff-limitations/1.0/adjacent-tables.html",
        "diff-limitations/1.0/code-block.html",
        "diff-limitations/1.0/custom-html.html",
        "diff-limitations/1.0/inline-image-position.html",
        "diff-limitations/1.0/japanese-inline-diff.html",
        "diff-limitations/1.0/nested-list.html",
        "diff-limitations/1.0/silent-diffs.html",
    }
    expected_unchanged = {
        "diff-limitations/1.0/heading-anchor-id.html",
        "diff-limitations/1.0/index.html",
        "index.html",
    }

    assert len(summaries) == 10
    assert Counter(statuses.values()) == Counter({"modified": 7, "unchanged": 3})
    assert {path for path, status in statuses.items() if status == "modified"} == (
        expected_modified
    )
    assert {path for path, status in statuses.items() if status == "unchanged"} == (
        expected_unchanged
    )


@pytest.mark.scenario("ADR-SC-016")
def test_adr_sc_016_edge_case_sample_detects_auxiliary_visible_text_changes() -> None:
    """ADR-SC-016: 固定Antoraサンプルから補助本文と独自HTML本文を抽出する。"""
    fixture_dir = PROJECT_ROOT / "tests" / "fixtures" / "asciidoc-edge-cases"
    page_root = Path("diff-limitations") / "1.0"

    def texts(side: str, page: str) -> list[str]:
        html = (fixture_dir / f"{side}-site" / page_root / page).read_text(
            encoding="utf-8"
        )
        return [block.display_text or block.text for block in extract_blocks(html)]

    old_custom = texts("old", "custom-html.html")
    new_custom = texts("new", "custom-html.html")
    old_silent = texts("old", "silent-diffs.html")
    new_silent = texts("new", "silent-diffs.html")

    assert {"Old custom message", "Old button label"} <= set(old_custom)
    assert {"New custom message", "New button label"} <= set(new_custom)
    assert {
        "Old term",
        r"\[sqrt(4) = 2\]",
        "Old collapsible title",
        "— Old Author Old Source",
        "1 . Old footnote body",
    } <= set(old_silent)
    assert {
        "New term",
        r"\[sqrt(9) = 3\]",
        "New collapsible title",
        "— New Author New Source",
        "1 . New footnote body",
    } <= set(new_silent)
    assert "Old source title" not in old_silent
    assert "Old table title" not in old_silent


@pytest.mark.scenario("ADR-SC-017")
def test_adr_sc_017_edge_case_sample_detects_inline_semantics_and_image_position(
    tmp_path: Path,
) -> None:
    """ADR-SC-017: 固定サンプルの強調、改行、インライン画像位置を検出する。"""
    fixture_dir = PROJECT_ROOT / "tests" / "fixtures" / "asciidoc-edge-cases"
    page_root = Path("diff-limitations") / "1.0"

    def blocks(side: str, page: str) -> tuple[ContentBlock, ...]:
        """固定fixtureの1ページから本文ブロックを抽出する。"""
        html = (fixture_dir / f"{side}-site" / page_root / page).read_text(
            encoding="utf-8"
        )
        return extract_blocks(html)

    old_silent = blocks("old", "silent-diffs.html")
    new_silent = blocks("new", "silent-diffs.html")
    old_inline_image = blocks("old", "inline-image-position.html")
    new_inline_image = blocks("new", "inline-image-position.html")

    old_emphasis = next(block for block in old_silent if block.text == "同じ表示文字列")
    new_emphasis = next(block for block in new_silent if block.text == "同じ表示文字列")
    old_break = next(
        block for block in old_silent if block.text == "first line second line"
    )
    new_break = next(
        block for block in new_silent if block.text == "first line second line"
    )
    old_image_paragraph = old_inline_image[1]
    new_image_paragraph = new_inline_image[1]

    assert (
        old_emphasis.inline_comparison_segments
        != new_emphasis.inline_comparison_segments
    )
    assert old_break.inline_comparison_segments != new_break.inline_comparison_segments
    assert (
        old_image_paragraph.inline_comparison_segments
        != new_image_paragraph.inline_comparison_segments
    )
    assert old_image_paragraph.text == new_image_paragraph.text

    state = ReviewState(
        old_site=fixture_dir / "old-site",
        new_site=fixture_dir / "new-site",
        db_path=tmp_path / "review.sqlite3",
        user=DEFAULT_USER,
    )
    statuses = {
        summary.relative_path: summary.status for summary in build_page_summaries(state)
    }
    assert statuses[(page_root / "silent-diffs.html").as_posix()] == "modified"
    assert statuses[(page_root / "inline-image-position.html").as_posix()] == "modified"


@pytest.mark.scenario("ADR-SC-018")
def test_adr_sc_018_edge_case_sample_detects_block_structure_metadata() -> None:
    """ADR-SC-018: 固定Antoraサンプルからリスト、コード、表、区切りの構造差分を検出する。"""
    fixture_dir = PROJECT_ROOT / "tests" / "fixtures" / "asciidoc-edge-cases"
    page_path = Path("diff-limitations") / "1.0" / "silent-diffs.html"

    def blocks(side: str) -> tuple[ContentBlock, ...]:
        """固定fixtureのsilent-diffs.htmlから本文ブロックを抽出する。"""
        return extract_blocks(
            (fixture_dir / f"{side}-site" / page_path).read_text(encoding="utf-8")
        )

    old_blocks = blocks("old")
    new_blocks = blocks("new")
    old_by_kind = {
        block.kind: block for block in old_blocks if block.kind != "separator"
    }
    new_by_kind = {
        block.kind: block for block in new_blocks if block.kind != "separator"
    }

    for kind in ("list_item", "code", "table_row"):
        assert old_by_kind[kind].text == new_by_kind[kind].text
        assert (
            old_by_kind[kind].structure_metadata != new_by_kind[kind].structure_metadata
            or old_by_kind[kind].cell_structure_metadata
            != new_by_kind[kind].cell_structure_metadata
        )
    assert [
        block.structure_metadata[0].value
        for block in old_blocks
        if block.kind == "separator"
    ] == ["horizontal_rule"]
    assert [
        block.structure_metadata[0].value
        for block in new_blocks
        if block.kind == "separator"
    ] == ["page_break"]
    assert any(
        diff.status == "changed"
        for diff in diff_blocks(page_path.as_posix(), old_blocks, new_blocks)
    )


@pytest.mark.scenario("ADR-SC-019")
def test_adr_sc_019_edge_case_sample_preserves_list_hierarchy_and_table_boundaries() -> (
    None
):
    """ADR-SC-019: 固定sampleで子項目と隣接表の境界情報を保持する。"""
    fixture_dir = PROJECT_ROOT / "tests" / "fixtures" / "asciidoc-edge-cases"
    page_root = Path("diff-limitations") / "1.0"

    def blocks(side: str, page_name: str) -> tuple[ContentBlock, ...]:
        """固定fixtureの指定ページから本文ブロックを抽出する。"""
        return extract_blocks(
            (fixture_dir / f"{side}-site" / page_root / page_name).read_text(
                encoding="utf-8"
            )
        )

    old_nested = blocks("old", "nested-list.html")
    new_nested = blocks("new", "nested-list.html")
    old_items = [block for block in old_nested if block.kind == "list_item"]
    new_items = [block for block in new_nested if block.kind == "list_item"]
    nested_diffs = diff_blocks(
        (page_root / "nested-list.html").as_posix(),
        old_nested,
        new_nested,
        include_unchanged=True,
    )

    assert [block.text for block in old_items] == [
        "Parent item",
        "Old child item",
        "Same child item",
    ]
    assert [block.text for block in new_items] == [
        "Parent item",
        "New child item",
        "Same child item",
    ]
    assert [block.list_path for block in old_items] == [(1,), (1, 1), (1, 2)]
    assert [diff.status for diff in nested_diffs] == [
        "unchanged",
        "changed",
        "unchanged",
    ]

    old_tables = blocks("old", "adjacent-tables.html")
    new_tables = blocks("new", "adjacent-tables.html")
    old_rows = [block for block in old_tables if block.kind == "table_row"]
    table_diffs = diff_blocks(
        (page_root / "adjacent-tables.html").as_posix(),
        old_tables,
        new_tables,
        include_unchanged=True,
    )

    assert [block.table_index for block in old_rows] == [0, 0, 1, 1]
    changed_texts = [
        (
            tuple(block.text for block in diff.old_blocks),
            tuple(block.text for block in diff.new_blocks),
        )
        for diff in table_diffs
        if diff.status == "changed"
    ]
    assert changed_texts == [(("Beta | Old value",), ("Beta | New value",))]


@pytest.mark.scenario("ADR-SC-020")
def test_adr_sc_020_edge_case_sample_highlights_only_japanese_insert(
    tmp_path: Path,
) -> None:
    """ADR-SC-020: 固定sampleの日本語文で追加された短い範囲だけを強調する。"""
    fixture_dir = PROJECT_ROOT / "tests" / "fixtures" / "asciidoc-edge-cases"
    page_path = "diff-limitations/1.0/japanese-inline-diff.html"
    detail = build_page_detail(
        ReviewState(
            old_site=fixture_dir / "old-site",
            new_site=fixture_dir / "new-site",
            db_path=tmp_path / "review.sqlite3",
            user=DEFAULT_USER,
        ),
        page_path,
    )
    changes = [item.diff for item in detail.display_items if item.diff is not None]

    assert len(changes) == 1
    assert changes[0].old_blocks[0].segments == ()
    assert [
        (segment.text, segment.status) for segment in changes[0].new_blocks[0].segments
    ] == [
        ("設定値を", "unchanged"),
        ("自動", "added"),
        ("保存する。", "unchanged"),
    ]


@pytest.mark.scenario("ADR-SC-021")
def test_adr_sc_021_edge_case_sample_marks_only_changed_code_line(
    tmp_path: Path,
) -> None:
    """ADR-SC-021: 固定sampleのコード変更・追加・削除を行番号付きで表示する。"""
    fixture_dir = PROJECT_ROOT / "tests" / "fixtures" / "asciidoc-edge-cases"
    page_path = "diff-limitations/1.0/code-block.html"
    detail = build_page_detail(
        ReviewState(
            old_site=fixture_dir / "old-site",
            new_site=fixture_dir / "new-site",
            db_path=tmp_path / "review.sqlite3",
            user=DEFAULT_USER,
        ),
        page_path,
    )
    changes = [item.diff for item in detail.display_items if item.diff is not None]

    assert len(changes) == 1
    assert changes[0].old_blocks[0].kind == "code"
    assert [
        (line.line_number, line.status, line.text)
        for line in changes[0].old_blocks[0].code_lines
    ] == [
        (1, "unchanged", "def message():"),
        (2, "changed", '    return "old"'),
        (3, "unchanged", ""),
        (4, "deleted", "legacy_hook()"),
        (5, "unchanged", "common_marker()"),
        (None, "placeholder", ""),
        (
            6,
            "unchanged",
            'print("This is a deliberately long line used to verify that the code diff '
            'keeps whitespace and scrolls horizontally: " + message())',
        ),
    ]
    assert [
        (line.line_number, line.status, line.text)
        for line in changes[0].new_blocks[0].code_lines
    ] == [
        (1, "unchanged", "def message():"),
        (2, "changed", '    return "new"'),
        (3, "unchanged", ""),
        (None, "placeholder", ""),
        (4, "unchanged", "common_marker()"),
        (5, "added", "new_hook()"),
        (
            6,
            "unchanged",
            'print("This is a deliberately long line used to verify that the code diff '
            'keeps whitespace and scrolls horizontally: " + message())',
        ),
    ]


@pytest.mark.scenario("ADR-SC-014")
def test_adr_sc_014_minimal_html_behaviors_match_documented_counts(
    tmp_path: Path,
) -> None:
    """ADR-SC-014: 代表最小HTMLの10ページがmodified 7件とunchanged 3件になることを検証する。"""
    component_root = "diff-limitations/1.0"
    page_pairs = {
        f"{component_root}/silent-diffs.html": (
            "<h1>制約</h1><p><strong>同じ表示文字列</strong></p>"
            "<table><tr><th>同じセル</th></tr></table><dl><dt>変更前用語</dt>"
            "<dd><p>同じ説明</p></dd></dl>",
            "<h1>制約</h1><p><em>同じ表示文字列</em></p>"
            "<table><tr><td>同じセル</td></tr></table><dl><dt>変更後用語</dt>"
            "<dd><p>同じ説明</p></dd></dl>",
        ),
        f"{component_root}/heading-anchor-id.html": (
            '<h1>見出し</h1><h2 id="old-anchor"><a class="anchor" '
            'href="#old-anchor"></a>同じ見出し本文</h2>',
            '<h1>見出し</h1><h2 id="new-anchor"><a class="anchor" '
            'href="#new-anchor"></a>同じ見出し本文</h2>',
        ),
        f"{component_root}/custom-html.html": (
            "<h1>独自HTML</h1><section><div>変更前</div>"
            "<button>旧ボタン</button></section>",
            "<h1>独自HTML</h1><section><div>変更後</div>"
            "<button>新ボタン</button></section>",
        ),
        f"{component_root}/inline-image-position.html": (
            '<h1>画像位置</h1><p>前 <span class="image"><img '
            'src="_images/marker.svg" alt="Marker"></span> 後</p>',
            '<h1>画像位置</h1><p><span class="image"><img '
            'src="_images/marker.svg" alt="Marker"></span> 前 後</p>',
        ),
        f"{component_root}/nested-list.html": (
            "<h1>リスト</h1><ul><li>親<ul><li>変更前</li></ul></li></ul>",
            "<h1>リスト</h1><ul><li>親<ul><li>変更後</li></ul></li></ul>",
        ),
        f"{component_root}/adjacent-tables.html": (
            "<h1>表</h1><table><tr><td>A</td></tr></table>"
            "<table><tr><td>変更前</td></tr></table>",
            "<h1>表</h1><table><tr><td>A</td></tr></table>"
            "<table><tr><td>変更後</td></tr></table>",
        ),
        f"{component_root}/japanese-inline-diff.html": (
            "<h1>日本語</h1><p>認証処理を実行する</p>",
            "<h1>日本語</h1><p>認可処理を実行する</p>",
        ),
        f"{component_root}/code-block.html": (
            '<h1>コード</h1><div class="listingblock"><div class="content">'
            "<pre><code>old()</code></pre></div></div>",
            '<h1>コード</h1><div class="listingblock"><div class="content">'
            "<pre><code>new()</code></pre></div></div>",
        ),
        f"{component_root}/index.html": (
            "<h1>制約一覧</h1><p>同じ索引</p>",
            "<h1>制約一覧</h1><p>同じ索引</p>",
        ),
        "index.html": (
            "<h1>サイト</h1><p>同じトップページ</p>",
            "<h1>サイト</h1><p>同じトップページ</p>",
        ),
    }
    old_pages = {path: pair[0] for path, pair in page_pairs.items()}
    new_pages = {path: pair[1] for path, pair in page_pairs.items()}
    old_site = tmp_path / "old-site"
    new_site = tmp_path / "new-site"
    _write_edge_case_html_fixture(old_site, old_pages)
    _write_edge_case_html_fixture(new_site, new_pages)

    state = ReviewState(
        old_site=old_site,
        new_site=new_site,
        db_path=tmp_path / "review.sqlite3",
        user=DEFAULT_USER,
    )
    summaries = build_page_summaries(state)
    statuses = {summary.relative_path: summary.status for summary in summaries}
    expected_modified = {
        f"{component_root}/silent-diffs.html",
        f"{component_root}/custom-html.html",
        f"{component_root}/inline-image-position.html",
        f"{component_root}/nested-list.html",
        f"{component_root}/adjacent-tables.html",
        f"{component_root}/japanese-inline-diff.html",
        f"{component_root}/code-block.html",
    }
    expected_unchanged = set(page_pairs) - expected_modified

    assert len(summaries) == 10
    assert Counter(statuses.values()) == Counter({"modified": 7, "unchanged": 3})
    assert {path for path, status in statuses.items() if status == "modified"} == (
        expected_modified
    )
    assert {path for path, status in statuses.items() if status == "unchanged"} == (
        expected_unchanged
    )


@pytest.mark.scenario("ADR-SC-007")
def test_adr_sc_007_many_diffs_sample_has_multiple_page_statuses(
    tmp_path: Path,
) -> None:
    """ADR-SC-007: many-diffsサンプルで複数状態のページ一覧を表示できることを検証する。"""
    sample_dir = PROJECT_ROOT / "sample" / "many-diffs"
    state = ReviewState(
        old_site=sample_dir / "old-site",
        new_site=sample_dir / "new-site",
        db_path=tmp_path / "review.sqlite3",
        user=DEFAULT_USER,
    )

    summaries = build_page_summaries(state)
    statuses = Counter(summary.status for summary in summaries)

    assert len(summaries) == 14
    assert dict(statuses) == {
        "modified": 9,
        "added": 2,
        "deleted": 2,
        "unchanged": 1,
    }
    assert sum(summary.diff_count for summary in summaries) == 29
