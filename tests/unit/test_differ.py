"""ブロック差分シナリオを検証するテストである。"""

import pytest

from markup_diff_review.differ import (
    blocks_equal_for_review,
    build_diff_block_id,
    diff_blocks,
)
from markup_diff_review.extractor import extract_blocks
from markup_diff_review.models import (
    BlockStructureMetadata,
    ContentBlock,
    ImageDependency,
    InlineComparisonSegment,
    InlineDisplaySegment,
    InlineReference,
)


@pytest.mark.scenario("ADR-SC-027")
def test_adr_sc_027_ignores_source_node_ids_in_diff_identity() -> None:
    """ADR-SC-027: source node IDを比較キーと差分IDハッシュから除外する。"""
    old_block = ContentBlock(
        kind="paragraph",
        text="Same paragraph",
        source_node_id="adr-source-4",
    )
    new_block = ContentBlock(
        kind="paragraph",
        text="Same paragraph",
        source_node_id="adr-source-9",
    )

    diffs = diff_blocks(
        "example.html",
        (old_block,),
        (new_block,),
        include_unchanged=True,
    )

    assert len(diffs) == 1
    assert diffs[0].status == "unchanged"
    assert build_diff_block_id("example.html", 0, (old_block,), ()) == (
        build_diff_block_id("example.html", 0, (new_block,), ())
    )


@pytest.mark.scenario("ADR-SC-045")
def test_adr_sc_045_excludes_heading_context_from_comparison_and_diff_id() -> None:
    """ADR-SC-045: 表示専用見出し位置を比較キーと差分IDから除外する。"""
    old_block = ContentBlock(
        kind="paragraph",
        text="同じ本文",
        heading_path=("旧見出し",),
    )
    new_block = ContentBlock(
        kind="paragraph",
        text="同じ本文",
        heading_path=("新見出し", "子見出し"),
    )

    diffs = diff_blocks(
        "docs/example.html",
        (old_block,),
        (new_block,),
        include_unchanged=True,
    )

    assert [diff.status for diff in diffs] == ["unchanged"]
    assert build_diff_block_id("docs/example.html", 0, (old_block,), ()) == (
        build_diff_block_id("docs/example.html", 0, (new_block,), ())
    )


@pytest.mark.scenario("ADR-SC-004")
def test_adr_sc_004_detects_changed_added_and_deleted_blocks() -> None:
    """ADR-SC-004: 変更、追加、削除されたブロックを検出できることを検証する。"""
    same = ContentBlock(kind="paragraph", text="same paragraph")
    tail = ContentBlock(kind="paragraph", text="tail paragraph")
    old_changed = ContentBlock(kind="paragraph", text="old paragraph")
    new_changed = ContentBlock(kind="paragraph", text="new paragraph")
    added = ContentBlock(kind="paragraph", text="added paragraph")
    deleted = ContentBlock(kind="paragraph", text="deleted paragraph")

    changed_and_added = diff_blocks(
        "component/page.html",
        [same, old_changed, tail],
        [same, new_changed, tail, added],
    )
    deleted_only = diff_blocks(
        "component/page.html",
        [same, deleted, tail],
        [same, tail],
    )

    assert [diff.status for diff in changed_and_added] == ["changed", "added"]
    assert changed_and_added[0].old_blocks == (old_changed,)
    assert changed_and_added[0].new_blocks == (new_changed,)
    assert changed_and_added[1].old_blocks == ()
    assert changed_and_added[1].new_blocks == (added,)
    assert [diff.status for diff in deleted_only] == ["deleted"]
    assert deleted_only[0].old_blocks == (deleted,)
    assert deleted_only[0].new_blocks == ()
    assert changed_and_added[0].block_id.startswith("component/page.html:")


@pytest.mark.scenario("ADR-SC-004")
def test_adr_sc_004_detects_changed_reference_attributes() -> None:
    """ADR-SC-004: 参照属性だけが変わった非テキスト系ブロックを変更検出する。"""
    old_reference = ContentBlock(
        kind="reference",
        text='link text="Guide" href="old-guide.html"',
    )
    new_reference = ContentBlock(
        kind="reference",
        text='link text="Guide" href="new-guide.html"',
    )

    diffs = diff_blocks(
        "component/page.html",
        [old_reference],
        [new_reference],
    )

    assert [diff.status for diff in diffs] == ["changed"]
    assert diffs[0].old_blocks == (old_reference,)
    assert diffs[0].new_blocks == (new_reference,)


@pytest.mark.scenario("ADR-SC-004")
def test_adr_sc_004_ignores_display_only_link_fields_for_diff_and_id() -> None:
    """ADR-SC-004: 表示専用リンクデータが差分判定と差分IDへ影響しないことを検証する。"""
    canonical_text = 'Read Guide. [link text="Guide" href="guide.html"]'
    before = ContentBlock(kind="paragraph", text=canonical_text)
    after = ContentBlock(
        kind="paragraph",
        text=canonical_text,
        display_text="Read Guide.",
        display_segments=(
            InlineDisplaySegment(kind="text", text="Read "),
            InlineDisplaySegment(kind="link", text="Guide", reference_index=0),
            InlineDisplaySegment(kind="text", text="."),
        ),
        inline_references=(
            InlineReference(
                kind="link",
                text="Guide",
                ordinal=1,
                href="guide.html",
            ),
        ),
    )

    diffs = diff_blocks("component/page.html", [before], [after])
    before_id = build_diff_block_id("component/page.html", 0, [before], [before])
    after_id = build_diff_block_id("component/page.html", 0, [after], [after])

    assert diffs == ()
    assert before_id == after_id


@pytest.mark.scenario("ADR-SC-004")
def test_adr_sc_004_detects_heading_level_and_preserves_diff_id_hash() -> None:
    """ADR-SC-004: 見出しレベルを検出しつつ差分IDハッシュから除外する。"""
    before = ContentBlock(kind="heading", text="Stable heading", heading_level=1)
    after = ContentBlock(kind="heading", text="Stable heading", heading_level=2)

    diffs = diff_blocks("component/page.html", [before], [after])
    before_id = build_diff_block_id("component/page.html", 0, [before], [before])
    after_id = build_diff_block_id("component/page.html", 0, [after], [after])

    assert [diff.status for diff in diffs] == ["changed"]
    assert before_id == after_id


@pytest.mark.scenario("ADR-SC-015")
def test_adr_sc_015_detects_heading_anchor_change_and_preserves_legacy_id() -> None:
    """ADR-SC-015: 見出しID変更を検出し、Antora自己リンク由来の従来IDを維持する。"""
    old_legacy_text = 'Stable heading [link href="#old-anchor"]'
    new_legacy_text = 'Stable heading [link href="#new-anchor"]'
    old_legacy_block = ContentBlock(kind="heading", text=old_legacy_text)
    new_legacy_block = ContentBlock(kind="heading", text=new_legacy_text)
    old_block = ContentBlock(
        kind="heading",
        text="Stable heading",
        heading_anchor_id="old-anchor",
        legacy_diff_id_text=old_legacy_text,
        heading_level=2,
    )
    new_block = ContentBlock(
        kind="heading",
        text="Stable heading",
        heading_anchor_id="new-anchor",
        legacy_diff_id_text=new_legacy_text,
        heading_level=2,
    )

    diffs = diff_blocks("component/page.html", [old_block], [new_block])
    legacy_id = build_diff_block_id(
        "component/page.html",
        0,
        [old_legacy_block],
        [new_legacy_block],
    )
    current_id = build_diff_block_id(
        "component/page.html",
        0,
        [old_block],
        [new_block],
    )

    assert [diff.status for diff in diffs] == ["changed"]
    assert current_id == legacy_id
    assert (
        diff_blocks(
            "component/page.html",
            [ContentBlock(kind="heading", text="Stable heading")],
            [
                ContentBlock(
                    kind="heading", text="Stable heading", heading_anchor_id="added"
                )
            ],
        )[0].status
        == "changed"
    )
    assert (
        diff_blocks(
            "component/page.html",
            [
                ContentBlock(
                    kind="heading", text="Stable heading", heading_anchor_id="removed"
                )
            ],
            [ContentBlock(kind="heading", text="Stable heading")],
        )[0].status
        == "changed"
    )


@pytest.mark.scenario("ADR-SC-025")
def test_adr_sc_025_classifies_anchor_link_and_heading_level_changes() -> None:
    """ADR-SC-025: 設定別の補助差分と常時検出する階層差分を分類する。"""
    old_anchor = ContentBlock(
        kind="heading",
        text="見出し",
        link_neutral_text="見出し",
        heading_anchor_id="_変更_2",
        heading_level=2,
    )
    new_anchor = ContentBlock(
        kind="heading",
        text="見出し",
        link_neutral_text="見出し",
        heading_anchor_id="_変更_3",
        heading_level=2,
    )
    old_link = ContentBlock(
        kind="paragraph",
        text='Guide [link text="Guide" href="old.html"]',
        link_neutral_text="Guide",
        inline_comparison_segments=(
            InlineComparisonSegment(
                kind="reference_start",
                text='link text="Guide" href="old.html"',
            ),
            InlineComparisonSegment(kind="text", text="Guide"),
            InlineComparisonSegment(kind="reference_end"),
        ),
    )
    new_link = ContentBlock(
        kind="paragraph",
        text='Guide [link text="Guide" href="new.html"]',
        link_neutral_text="Guide",
        inline_comparison_segments=(
            InlineComparisonSegment(
                kind="reference_start",
                text='link text="Guide" href="new.html"',
            ),
            InlineComparisonSegment(kind="text", text="Guide"),
            InlineComparisonSegment(kind="reference_end"),
        ),
    )
    new_level = ContentBlock(
        kind="heading",
        text="見出し",
        link_neutral_text="見出し",
        heading_anchor_id="_変更_2",
        heading_level=3,
    )

    assert blocks_equal_for_review(
        old_anchor,
        new_anchor,
        detect_heading_anchor_id_changes=False,
        detect_link_attribute_changes=True,
    )
    assert blocks_equal_for_review(
        old_link,
        new_link,
        detect_heading_anchor_id_changes=True,
        detect_link_attribute_changes=False,
    )
    assert not blocks_equal_for_review(
        old_anchor,
        new_level,
        detect_heading_anchor_id_changes=False,
        detect_link_attribute_changes=False,
    )


@pytest.mark.scenario("ADR-SC-025")
def test_adr_sc_025_aligns_duplicate_link_text_before_review_filtering() -> None:
    """ADR-SC-025: 重複本文でもリンク追加・削除前後を同じブロックへ整列する。"""
    old_blocks = extract_blocks(
        '<article class="doc"><p><a href="old.html">Guide</a></p>'
        "<p>Guide</p></article>"
    )
    new_blocks = extract_blocks(
        '<article class="doc"><p>Guide</p><p>Guide</p></article>'
    )

    diffs = diff_blocks(
        "component/page.html",
        old_blocks,
        new_blocks,
        include_unchanged=True,
    )

    assert [diff.status for diff in diffs] == ["changed", "unchanged"]
    assert diffs[0].old_blocks == (old_blocks[0],)
    assert diffs[0].new_blocks == (new_blocks[0],)
    assert blocks_equal_for_review(
        diffs[0].old_blocks[0],
        diffs[0].new_blocks[0],
        detect_heading_anchor_id_changes=True,
        detect_link_attribute_changes=False,
    )


@pytest.mark.scenario("ADR-SC-017")
def test_adr_sc_017_detects_inline_semantics_and_keeps_text_hash() -> None:
    """ADR-SC-017: インライン意味だけの変更を検出し本文由来のIDハッシュを維持する。"""
    text = "Same text"
    strong = ContentBlock(
        kind="paragraph",
        text=text,
        inline_comparison_segments=(
            InlineComparisonSegment(kind="strong_start"),
            InlineComparisonSegment(kind="text", text=text),
            InlineComparisonSegment(kind="strong_end"),
        ),
    )
    emphasis = ContentBlock(
        kind="paragraph",
        text=text,
        inline_comparison_segments=(
            InlineComparisonSegment(kind="emphasis_start"),
            InlineComparisonSegment(kind="text", text=text),
            InlineComparisonSegment(kind="emphasis_end"),
        ),
    )
    with_break = ContentBlock(
        kind="paragraph",
        text=text,
        inline_comparison_segments=(
            InlineComparisonSegment(kind="text", text="Same"),
            InlineComparisonSegment(kind="line_break"),
            InlineComparisonSegment(kind="text", text="text"),
        ),
    )
    image_before = ContentBlock(
        kind="paragraph",
        text='Before After [image src="marker.svg"]',
        inline_comparison_segments=(
            InlineComparisonSegment(kind="text", text="Before"),
            InlineComparisonSegment(kind="media", text='image src="marker.svg"'),
            InlineComparisonSegment(kind="text", text="After"),
        ),
    )
    image_first = ContentBlock(
        kind="paragraph",
        text=image_before.text,
        inline_comparison_segments=(
            InlineComparisonSegment(kind="media", text='image src="marker.svg"'),
            InlineComparisonSegment(kind="text", text="Before After"),
        ),
    )

    for old_block, new_block in (
        (strong, emphasis),
        (with_break, ContentBlock(kind="paragraph", text=text)),
        (image_before, image_first),
    ):
        diffs = diff_blocks("component/page.html", [old_block], [new_block])
        assert [diff.status for diff in diffs] == ["changed"]

    strong_id = build_diff_block_id("component/page.html", 0, [strong], [strong])
    emphasis_id = build_diff_block_id("component/page.html", 0, [emphasis], [emphasis])
    assert strong_id == emphasis_id


@pytest.mark.scenario("ADR-SC-018")
def test_adr_sc_018_detects_structure_metadata_and_keeps_text_hash() -> None:
    """ADR-SC-018: 構造情報だけの変更を検出し本文由来のIDハッシュを維持する。"""
    text = "Same content"
    old_list = ContentBlock(
        kind="list_item",
        text=text,
        structure_metadata=(
            BlockStructureMetadata(key="list_kind", value="unordered"),
        ),
    )
    new_list = ContentBlock(
        kind="list_item",
        text=text,
        structure_metadata=(BlockStructureMetadata(key="list_kind", value="ordered"),),
    )
    old_table = ContentBlock(
        kind="table_row",
        text=text,
        cell_structure_metadata=(
            (
                BlockStructureMetadata(key="cell_role", value="data"),
                BlockStructureMetadata(key="cell_rowspan", value="1"),
                BlockStructureMetadata(key="cell_colspan", value="2"),
            ),
        ),
    )
    new_table = ContentBlock(
        kind="table_row",
        text=text,
        cell_structure_metadata=(
            (
                BlockStructureMetadata(key="cell_role", value="data"),
                BlockStructureMetadata(key="cell_rowspan", value="1"),
                BlockStructureMetadata(key="cell_colspan", value="1"),
            ),
        ),
    )

    for old_block, new_block in ((old_list, new_list), (old_table, new_table)):
        assert [
            diff.status
            for diff in diff_blocks("component/page.html", [old_block], [new_block])
        ] == ["changed"]
        assert build_diff_block_id(
            "component/page.html", 0, [old_block], [old_block]
        ) == build_diff_block_id("component/page.html", 0, [new_block], [new_block])


@pytest.mark.scenario("ADR-SC-018")
def test_adr_sc_018_keeps_headerless_table_rows_aligned_after_boundary_changes() -> (
    None
):
    """ADR-SC-018: ヘッダーなし表の先頭行追加・削除で既存行を維持する。"""
    table = """
    <article class="doc"><table class="tableblock">
      <caption class="title">Table 1. Stable table</caption>
      <colgroup><col></colgroup><tbody>{rows}</tbody>
    </table></article>
    """
    original = extract_blocks(
        table.format(rows="<tr><td>A</td></tr><tr><td>B</td></tr>")
    )
    with_prefix = extract_blocks(
        table.format(rows="<tr><td>X</td></tr><tr><td>A</td></tr><tr><td>B</td></tr>")
    )

    added = diff_blocks(
        "component/page.html", original, with_prefix, include_unchanged=True
    )
    deleted = diff_blocks(
        "component/page.html", with_prefix, original, include_unchanged=True
    )

    assert [diff.status for diff in added] == ["added", "unchanged"]
    assert tuple(block.text for block in added[0].new_blocks) == ("X",)
    assert tuple(block.text for block in added[1].new_blocks) == ("A", "B")
    assert [diff.status for diff in deleted] == ["deleted", "unchanged"]
    assert tuple(block.text for block in deleted[0].old_blocks) == ("X",)
    assert tuple(block.text for block in deleted[1].old_blocks) == ("A", "B")


@pytest.mark.scenario("ADR-SC-018")
def test_adr_sc_018_prefers_exact_structure_match_for_duplicate_text() -> None:
    """ADR-SC-018: 同一本文では既存の構造完全一致を追加ブロックより優先する。"""
    cases = (
        (
            ContentBlock(
                kind="list_item",
                text="Same",
                structure_metadata=(
                    BlockStructureMetadata(key="list_kind", value="unordered"),
                ),
            ),
            ContentBlock(
                kind="list_item",
                text="Same",
                structure_metadata=(
                    BlockStructureMetadata(key="list_kind", value="ordered"),
                ),
            ),
        ),
        (
            ContentBlock(
                kind="code",
                text="print('same')",
                structure_metadata=(
                    BlockStructureMetadata(key="code_language", value="python"),
                ),
            ),
            ContentBlock(
                kind="code",
                text="print('same')",
                structure_metadata=(
                    BlockStructureMetadata(key="code_language", value="ruby"),
                ),
            ),
        ),
    )

    for existing, inserted in cases:
        diffs = diff_blocks(
            "component/page.html",
            [existing],
            [inserted, existing],
            include_unchanged=True,
        )

        assert [diff.status for diff in diffs] == ["added", "unchanged"]
        assert diffs[0].new_blocks == (inserted,)
        assert diffs[1].old_blocks == (existing,)
        assert diffs[1].new_blocks == (existing,)


@pytest.mark.scenario("ADR-SC-019")
def test_adr_sc_019_changes_only_nested_child_and_ignores_display_hierarchy() -> None:
    """ADR-SC-019: 子項目だけを変更し、表示階層は比較とIDから除外する。"""
    old_blocks = extract_blocks("""<article class="doc"><ul><li>Parent<ul>
        <li>Old child</li><li>Same child</li></ul></li></ul></article>""")
    new_blocks = extract_blocks("""<article class="doc"><ul><li>Parent<ul>
        <li>New child</li><li>Same child</li></ul></li></ul></article>""")

    diffs = diff_blocks(
        "component/page.html", old_blocks, new_blocks, include_unchanged=True
    )

    assert [diff.status for diff in diffs] == ["unchanged", "changed", "unchanged"]
    assert diffs[0].old_blocks[0].text == "Parent"
    assert diffs[1].old_blocks[0].text == "Old child"
    assert diffs[1].new_blocks[0].text == "New child"
    assert diffs[2].new_blocks[0].text == "Same child"

    shallow = ContentBlock(
        kind="list_item",
        text="Stable",
        list_kind="unordered",
        list_depth=1,
        list_path=(1,),
        structure_metadata=(
            BlockStructureMetadata(key="list_kind", value="unordered"),
        ),
    )
    deep = ContentBlock(
        kind="list_item",
        text="Stable",
        list_kind="unordered",
        list_depth=3,
        list_path=(2, 1, 4),
        structure_metadata=shallow.structure_metadata,
    )

    assert diff_blocks("component/page.html", [shallow], [deep]) == ()
    assert build_diff_block_id(
        "component/page.html", 0, [shallow], [shallow]
    ) == build_diff_block_id("component/page.html", 0, [deep], [deep])


@pytest.mark.scenario("ADR-SC-009")
def test_adr_sc_009_detects_image_dependency_change_without_changing_text_hash() -> (
    None
):
    """ADR-SC-009: 画像内容だけを差分検出し既存本文由来のIDハッシュを維持する。"""
    text = 'Inline [image img src="_images/diagram.png"]'
    old_block = ContentBlock(
        kind="paragraph",
        text=text,
        image_dependencies=(
            ImageDependency(
                source="_images/diagram.png",
                attribute="src",
                ordinal=1,
                state="present",
                binary_sha256="old-sha256",
                binary_size=10,
            ),
        ),
    )
    new_block = ContentBlock(
        kind="paragraph",
        text=text,
        image_dependencies=(
            ImageDependency(
                source="_images/diagram.png",
                attribute="src",
                ordinal=1,
                state="present",
                binary_sha256="new-sha256",
                binary_size=10,
            ),
        ),
    )

    diffs = diff_blocks("component/page.html", [old_block], [new_block])
    old_id = build_diff_block_id("component/page.html", 0, [old_block], [old_block])
    new_id = build_diff_block_id("component/page.html", 0, [new_block], [new_block])

    assert [diff.status for diff in diffs] == ["changed"]
    assert old_id == new_id


@pytest.mark.scenario("ADR-SC-022")
def test_adr_sc_022_detects_table_cell_list_and_break_structure() -> None:
    """ADR-SC-022: 平文化本文が同じ表セル構造変更を検出してIDハッシュを維持する。"""
    old_row = extract_blocks("""<article class="doc"><table><tr>
        <td><p>同じ<br>説明</p><ul><li>項目</li></ul></td><td>変更なし</td>
        </tr></table></article>""")[0]
    new_row = extract_blocks("""<article class="doc"><table><tr>
        <td><p>同じ 説明</p><ol><li>項目</li></ol></td><td>変更なし</td>
        </tr></table></article>""")[0]

    diffs = diff_blocks("component/page.html", [old_row], [new_row])

    assert old_row.text == new_row.text
    assert old_row.inline_comparison_segments != new_row.inline_comparison_segments
    assert old_row.cell_inline_comparison_segments[1] == (
        InlineComparisonSegment(kind="text", text="変更なし"),
    )
    assert [diff.status for diff in diffs] == ["changed"]
    assert build_diff_block_id(
        "component/page.html", 0, [old_row], [old_row]
    ) == build_diff_block_id("component/page.html", 0, [new_row], [new_row])
