"""章・節番号を無視する抽出、比較、ブロック整列を検証する。"""

from dataclasses import replace

import pytest

from markup_diff_review.differ import blocks_equal_for_review, diff_blocks
from markup_diff_review.extractor import extract_blocks
from markup_diff_review.heading_numbers import without_heading_number
from markup_diff_review.models import ContentBlock


@pytest.mark.scenario("ADR-SC-050")
@pytest.mark.parametrize("level", range(1, 7))
@pytest.mark.parametrize(
    "prefix", ["1.", "1.2", "1.2.3.", "1.2.3.4.5.6.7.8.9", "1234567890.2"]
)
def test_adr_sc_050_extracts_number_comparison_information(
    level: int, prefix: str
) -> None:
    """ADR-SC-050: 全階層と番号段数で表示を残し、番号なし比較を生成する。"""
    html = f'<article class="doc"><h{level} id="guide">{prefix} 設定方法</h{level}></article>'
    block = extract_blocks(html)[0]
    plain = extract_blocks(
        f'<article class="doc"><h{level} id="guide">設定方法</h{level}></article>'
    )[0]
    assert block.heading_number == prefix
    assert block.display_text == f"{prefix} 設定方法"
    assert block.heading_path == (f"{prefix} 設定方法",)
    assert block.text.startswith(prefix)
    assert without_heading_number(block).text == plain.text
    assert without_heading_number(block).inline_comparison_segments == (
        plain.inline_comparison_segments
    )
    assert _equal(block, plain)
    assert not _equal(block, plain, detect_numbers=True)


@pytest.mark.scenario("ADR-SC-050")
@pytest.mark.parametrize(
    "old_html,new_html,equal",
    [
        (
            '<h2><a href="guide.html">1. 設定</a></h2>',
            '<h2><a href="guide.html">2. 設定</a></h2>',
            True,
        ),
        (
            '<h2><a href="guide.html">1.</a> 設定</h2>',
            '<h2><a href="guide.html">2.</a> 設定</h2>',
            True,
        ),
        ("<h2>1. 設定</h2>", "<h2>2. 設定</h2>", True),
        (
            "<h2><span>1.</span> <strong>設定</strong></h2>",
            "<h2><span>2.</span> <strong>設定</strong></h2>",
            True,
        ),
        (
            "<h2><strong>1.</strong> 設定</h2>",
            "<h2><strong>2.</strong> 設定</h2>",
            True,
        ),
        ("<h2>1. 設定</h2>", "<h2>2. 初期設定</h2>", False),
        ("<h2>1. 設定</h2>", "<h3>2. 設定</h3>", False),
        ("<h2>1. <strong>設定</strong></h2>", "<h2>2. <em>設定</em></h2>", False),
        (
            '<h2>1. <a href="old.html">設定</a></h2>',
            '<h2>2. <a href="new.html">設定</a></h2>',
            False,
        ),
        (
            '<h2>1. 設定<img src="old.png" alt="画面"></h2>',
            '<h2>2. 設定<img src="new.png" alt="画面"></h2>',
            False,
        ),
        ("<h2>2025 年度</h2>", "<h2>2026 年度</h2>", False),
        ("<h2>v1.2 製品</h2>", "<h2>v2.2 製品</h2>", False),
        ("<h2>1.2設定</h2>", "<h2>2.2設定</h2>", False),
        ("<h2>１． 設定</h2>", "<h2>２． 設定</h2>", False),
        ("<h2>第1章 設定</h2>", "<h2>第2章 設定</h2>", False),
        ("<h2>A. 設定</h2>", "<h2>B. 設定</h2>", False),
        ("<h2>1.</h2>", "<h2>2.</h2>", False),
        ("<p>1. 設定</p>", "<p>2. 設定</p>", False),
        ("<h7>1. 設定</h7>", "<h7>2. 設定</h7>", False),
        ("<h2>設定 1.2 参照</h2>", "<h2>設定 2.2 参照</h2>", False),
    ],
)
def test_adr_sc_050_preserves_non_number_changes(
    old_html: str, new_html: str, equal: bool
) -> None:
    """ADR-SC-050: 番号だけを無視し、本文・階層・意味と対象外の数値を維持する。"""
    old = extract_blocks(f'<article class="doc">{old_html}</article>')[0]
    new = extract_blocks(f'<article class="doc">{new_html}</article>')[0]
    assert _equal(old, new) is equal
    if old.inline_references:
        assert blocks_equal_for_review(
            old,
            new,
            detect_heading_anchor_id_changes=False,
            detect_link_attribute_changes=False,
            detect_heading_number_changes=False,
        )


@pytest.mark.scenario("ADR-SC-050")
@pytest.mark.parametrize("deletion", [False, True])
def test_adr_sc_050_aligns_renumbered_sections(deletion: bool) -> None:
    """ADR-SC-050: 章追加・削除でずれた後続見出しを整列し、正規IDを保持する。"""
    old = extract_blocks(
        '<article class="doc"><h2>1. 設定</h2><h2>2. 運用</h2></article>'
    )
    new = extract_blocks(
        '<article class="doc"><h2>1. 概要</h2><h2>2. 設定</h2><h2>3. 運用</h2></article>'
    )
    if deletion:
        old, new = new, old
    diffs = diff_blocks("guide.html", old, new, include_unchanged=True)
    assert [diff.status for diff in diffs] == [
        "deleted" if deletion else "added",
        "changed",
    ]
    changed = diffs[1]
    assert all(
        _equal(before, after)
        for before, after in zip(changed.old_blocks, changed.new_blocks, strict=True)
    )
    # 番号中立情報を追加しても正規差分の本文ハッシュは元番号を使う。
    bare_old = tuple(
        replace(
            block,
            number_neutral_text=None,
            number_link_neutral_text=None,
            number_neutral_inline_segments=None,
        )
        for block in changed.old_blocks
    )
    bare_new = tuple(
        replace(
            block,
            number_neutral_text=None,
            number_link_neutral_text=None,
            number_neutral_inline_segments=None,
        )
        for block in changed.new_blocks
    )
    from markup_diff_review.differ import build_diff_block_id

    assert changed.block_id == build_diff_block_id("guide.html", 1, bare_old, bare_new)


def _equal(
    old: ContentBlock, new: ContentBlock, *, detect_numbers: bool = False
) -> bool:
    """番号以外を検出する設定で2ブロックを比較する。

    Args:
        old: 変更前の抽出ブロック。
        new: 変更後の抽出ブロック。
        detect_numbers: 章・節番号を比較する場合はTrue。

    Returns:
        有効設定で同一の場合はTrue。
    """
    return blocks_equal_for_review(
        old,
        new,
        detect_heading_anchor_id_changes=False,
        detect_link_attribute_changes=True,
        detect_heading_number_changes=detect_numbers,
    )
