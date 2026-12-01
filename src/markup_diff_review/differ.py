"""本文ブロック列の差分計算を提供する。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from difflib import SequenceMatcher
from hashlib import sha1

from markup_diff_review.heading_numbers import without_heading_number
from markup_diff_review.models import ContentBlock, DiffBlock, DiffStatus


def blocks_equal_for_review(
    old_block: ContentBlock,
    new_block: ContentBlock,
    *,
    detect_heading_anchor_id_changes: bool,
    detect_link_attribute_changes: bool,
    detect_heading_number_changes: bool = True,
) -> bool:
    """有効な差分検出設定で2ブロックが同一か判定する。

    Args:
        old_block: 比較元ブロック。
        new_block: 比較先ブロック。
        detect_heading_anchor_id_changes: 見出しアンカーIDを比較する場合はTrue。
        detect_link_attribute_changes: リンクの有無・リンク先・属性を比較する場合はTrue。
        detect_heading_number_changes: 章・節番号を比較する場合はTrue。

    Returns:
        レビュー対象の差異がなければTrue。
    """
    return _comparison_key(
        old_block,
        detect_heading_anchor_id_changes=detect_heading_anchor_id_changes,
        detect_link_attribute_changes=detect_link_attribute_changes,
        detect_heading_number_changes=detect_heading_number_changes,
    ) == _comparison_key(
        new_block,
        detect_heading_anchor_id_changes=detect_heading_anchor_id_changes,
        detect_link_attribute_changes=detect_link_attribute_changes,
        detect_heading_number_changes=detect_heading_number_changes,
    )


def diff_blocks(
    page_path: str,
    old_blocks: Sequence[ContentBlock],
    new_blocks: Sequence[ContentBlock],
    *,
    include_unchanged: bool = False,
) -> tuple[DiffBlock, ...]:
    """old/newの本文ブロック列を比較し、差分ブロック列を返す。

    Args:
        page_path: old/newサイトからのページ相対パス。
        old_blocks: 比較元ページの本文ブロック列。
        new_blocks: 比較先ページの本文ブロック列。
        include_unchanged: Trueの場合、変更なしブロックも結果へ含める。

    Returns:
        差分ID付きの差分ブロック列。
    """
    old_tuple = tuple(old_blocks)
    new_tuple = tuple(new_blocks)
    diff_items: list[DiffBlock] = []

    opcodes = _comparison_opcodes(old_tuple, new_tuple)
    for opcode_index, (tag, old_start, old_end, new_start, new_end) in enumerate(
        opcodes
    ):
        if tag == "equal" and not include_unchanged:
            continue

        old_slice = old_tuple[old_start:old_end]
        new_slice = new_tuple[new_start:new_end]
        status = _opcode_status(tag)
        diff_items.append(
            DiffBlock(
                block_id=build_diff_block_id(
                    page_path=page_path,
                    opcode_index=opcode_index,
                    old_blocks=old_slice,
                    new_blocks=new_slice,
                ),
                status=status,
                old_blocks=old_slice,
                new_blocks=new_slice,
            )
        )

    return tuple(diff_items)


def build_diff_block_id(
    page_path: str,
    opcode_index: int,
    old_blocks: Sequence[ContentBlock],
    new_blocks: Sequence[ContentBlock],
) -> str:
    """設計書の形式で差分ブロックIDを生成する。

    Args:
        page_path: old/newサイトからのページ相対パス。
        opcode_index: difflib opcodeの0始まりインデックス。
        old_blocks: opcodeに対応する比較元ブロック列。
        new_blocks: opcodeに対応する比較先ブロック列。

    Returns:
        `{page_path}:{opcode_index}:{old_hash}:{new_hash}`形式のID。
    """
    old_hash = _hash_blocks(old_blocks)
    new_hash = _hash_blocks(new_blocks)
    return f"{page_path}:{opcode_index}:{old_hash}:{new_hash}"


def _comparison_key(
    block: ContentBlock,
    *,
    detect_heading_anchor_id_changes: bool = True,
    detect_link_attribute_changes: bool = True,
    detect_heading_number_changes: bool = True,
) -> tuple[object, ...]:
    """本文、インライン意味、構造、見出し情報、画像依存からキーを作る。

    Args:
        block: 比較する本文ブロック。
        detect_heading_anchor_id_changes: 見出しアンカーIDを含める場合はTrue。
        detect_link_attribute_changes: リンクの有無・リンク先・属性を含める場合はTrue。
        detect_heading_number_changes: 章・節番号を含める場合はTrue。

    Returns:
        ブロック種別、比較用本文、見出しアンカーIDとレベル、DOM順インライン意味、
        ブロックと表セルの構造、画像依存メタデータを含むキー。
    """
    # 正規比較には番号を含め、設定OFFと整列だけに中立情報を使う。
    if not detect_heading_number_changes:
        block = without_heading_number(block)
    image_dependencies = tuple(
        (
            dependency.source,
            dependency.attribute,
            dependency.ordinal,
            dependency.state,
            dependency.binary_sha256,
            dependency.binary_size,
        )
        for dependency in block.image_dependencies
    )
    inline_segments = tuple(
        (segment.kind, segment.text)
        for segment in block.inline_comparison_segments
        if detect_link_attribute_changes
        or segment.kind not in {"reference_start", "reference_end"}
    )
    structure_metadata = tuple(
        (metadata.key, metadata.value) for metadata in block.structure_metadata
    )
    cell_structure_metadata = tuple(
        tuple((metadata.key, metadata.value) for metadata in cell_metadata)
        for cell_metadata in block.cell_structure_metadata
    )
    return (
        block.kind,
        (
            block.text
            if detect_link_attribute_changes or block.link_neutral_text is None
            else block.link_neutral_text
        ),
        block.heading_anchor_id if detect_heading_anchor_id_changes else None,
        block.heading_level,
        inline_segments,
        structure_metadata,
        cell_structure_metadata,
        image_dependencies,
    )


def _alignment_key(block: ContentBlock) -> tuple[object, ...]:
    """設定対象・構造変更前後の同じ本文ブロックを対応付けるキーを作る。

    Args:
        block: 整列する本文ブロック。

    Returns:
        完全比較キーから見出しアンカーID、リンクの有無・リンク先・属性、
        見出しレベル、ブロック・セル構造メタデータを除いたキー。
    """
    comparison_key = _comparison_key(
        block,
        detect_heading_anchor_id_changes=False,
        detect_link_attribute_changes=False,
        detect_heading_number_changes=False,
    )
    return (*comparison_key[:3], *comparison_key[4:5], *comparison_key[7:])


def _comparison_opcodes(
    old_blocks: Sequence[ContentBlock],
    new_blocks: Sequence[ContentBlock],
) -> tuple[tuple[str, int, int, int, int], ...]:
    """重複本文を位置対応し、それ以外は完全一致優先で再整列する。

    Args:
        old_blocks: 比較元の本文ブロック列。
        new_blocks: 比較先の本文ブロック列。

    Returns:
        同じ整列キー列では位置を対応付け、それ以外では完全一致をアンカーにし、
        設定対象・構造だけの変更をreplaceへ昇格したopcode列。
    """
    old_exact_keys = [_comparison_key(block) for block in old_blocks]
    new_exact_keys = [_comparison_key(block) for block in new_blocks]
    old_alignment_keys = [_alignment_key(block) for block in old_blocks]
    new_alignment_keys = [_alignment_key(block) for block in new_blocks]
    if old_alignment_keys == new_alignment_keys and Counter(old_exact_keys) != Counter(
        new_exact_keys
    ):
        # 可視本文の並びが同じで整列キーから除く情報だけが変わる場合は位置で対応付ける。
        # 完全一致を先に固定すると、重複本文のリンク追加・削除が別opcodeへ割れる。
        return _refine_equal_opcodes(
            (("equal", 0, len(old_blocks), 0, len(new_blocks)),),
            old_blocks,
            new_blocks,
        )

    exact_matcher = SequenceMatcher(
        a=old_exact_keys,
        b=new_exact_keys,
        autojunk=False,
    )
    aligned: list[tuple[str, int, int, int, int]] = []
    for tag, old_start, old_end, new_start, new_end in exact_matcher.get_opcodes():
        if tag == "equal":
            aligned.append((tag, old_start, old_end, new_start, new_end))
            continue

        relaxed_matcher = SequenceMatcher(
            a=old_alignment_keys[old_start:old_end],
            b=new_alignment_keys[new_start:new_end],
            autojunk=False,
        )
        aligned.extend(
            (
                relaxed_tag,
                old_start + relaxed_old_start,
                old_start + relaxed_old_end,
                new_start + relaxed_new_start,
                new_start + relaxed_new_end,
            )
            for (
                relaxed_tag,
                relaxed_old_start,
                relaxed_old_end,
                relaxed_new_start,
                relaxed_new_end,
            ) in relaxed_matcher.get_opcodes()
        )
    return _refine_equal_opcodes(aligned, old_blocks, new_blocks)


def _refine_equal_opcodes(
    opcodes: Sequence[tuple[str, int, int, int, int]],
    old_blocks: Sequence[ContentBlock],
    new_blocks: Sequence[ContentBlock],
) -> tuple[tuple[str, int, int, int, int], ...]:
    """整列上equalの範囲を設定対象・構造情報の完全比較で再分割する。

    Args:
        opcodes: 設定対象・構造情報を除く整列キーで生成したopcode列。
        old_blocks: 比較元の本文ブロック列。
        new_blocks: 比較先の本文ブロック列。

    Returns:
        見出しアンカーID、リンク、見出しレベル、構造メタデータの差を
        replaceへ昇格したopcode列。
    """
    refined: list[tuple[str, int, int, int, int]] = []
    for tag, old_start, old_end, new_start, new_end in opcodes:
        if tag != "equal":
            refined.append((tag, old_start, old_end, new_start, new_end))
            continue

        run_tag: str | None = None
        run_old_start = old_start
        run_new_start = new_start
        for offset in range(old_end - old_start):
            old_index = old_start + offset
            new_index = new_start + offset
            pair_tag = (
                "equal"
                if _comparison_key(old_blocks[old_index])
                == _comparison_key(new_blocks[new_index])
                else "replace"
            )
            if run_tag is None:
                run_tag = pair_tag
                run_old_start = old_index
                run_new_start = new_index
                continue
            if pair_tag == run_tag:
                continue
            refined.append(
                (run_tag, run_old_start, old_index, run_new_start, new_index)
            )
            run_tag = pair_tag
            run_old_start = old_index
            run_new_start = new_index
        if run_tag is not None:
            refined.append((run_tag, run_old_start, old_end, run_new_start, new_end))
    return tuple(refined)


def _opcode_status(tag: str) -> DiffStatus:
    """difflibのtag文字列をブロック差分状態へ変換する。

    Args:
        tag: difflibが返すopcode種別。

    Returns:
        差分ブロック状態。
    """
    if tag == "insert":
        return "added"
    if tag == "delete":
        return "deleted"
    if tag == "replace":
        return "changed"
    return "unchanged"


def _hash_blocks(blocks: Sequence[ContentBlock]) -> str:
    """差分IDに使う本文ブロック列の短縮ハッシュを生成する。

    Args:
        blocks: ハッシュ化する本文ブロック列。

    Returns:
        空の場合は`none`、それ以外は12桁のSHA-1短縮ハッシュ。
    """
    if not blocks:
        return "none"

    digest = sha1()
    for block in blocks:
        digest.update(block.kind.encode("utf-8"))
        digest.update(b"\0")
        digest.update((block.legacy_diff_id_text or block.text).encode("utf-8"))
        digest.update(b"\0")
        if (
            block.kind == "heading"
            and block.legacy_diff_id_text is None
            and block.heading_anchor_id is not None
        ):
            # 自己リンクがない見出しはアンカーIDも差分IDへ含めて変更を区別する。
            digest.update(b"heading-anchor-id\0")
            digest.update(block.heading_anchor_id.encode("utf-8"))
            digest.update(b"\0")
    return digest.hexdigest()[:12]
