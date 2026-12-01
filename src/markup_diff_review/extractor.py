"""Antora HTMLから本文領域を抽出し、差分用ブロックへ変換する。"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import replace

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString, PageElement

from markup_diff_review.heading_numbers import heading_number_prefix
from markup_diff_review.models import (
    AssetKind,
    BlockKind,
    BlockStructureMetadata,
    ContentBlock,
    HeadingLevel,
    ImageDependency,
    InlineComparisonSegment,
    InlineComparisonSegmentKind,
    InlineDisplaySegment,
    InlineDisplaySegmentKind,
    InlineReference,
    ListKind,
    SourceNodeCodeLine,
    SourceNodeDiffAnnotation,
    SourceNodeDiffReason,
    SourceNodeGapAnnotation,
    SourceNodeTableCell,
    SourceNodeTextDiffSegment,
    TableCellRole,
)

DEFAULT_BODY_SELECTORS = ("article.doc", ".doc", "main", "body")
DEFAULT_EXCLUDED_SELECTORS = (
    "nav",
    "header",
    "footer",
    ".toolbar",
    ".breadcrumbs",
    ".pagination",
    ".toc",
    ".docnav",
)
HEADING_LEVEL_BY_TAG: dict[str, HeadingLevel] = {
    "h1": 1,
    "h2": 2,
    "h3": 3,
    "h4": 4,
    "h5": 5,
    "h6": 6,
}
TEXT_BLOCK_TAGS = (*HEADING_LEVEL_BY_TAG, "p", "li", "pre")
MEDIA_TAGS = (
    "figure",
    "picture",
    "img",
    "video",
    "audio",
    "iframe",
    "embed",
    "object",
    "svg",
)
CLASS_BLOCK_SELECTORS = (
    ".imageblock",
    ".videoblock",
    ".audioblock",
    ".admonitionblock",
)
SUPPLEMENTAL_TEXT_BLOCK_SELECTORS = (
    "#footnotes .footnote",
    "dt",
    ".stemblock",
    "summary",
    ".quoteblock .attribution",
)
STRUCTURAL_SEPARATOR_SELECTORS = (
    "hr",
    'div[style*="page-break-after"]',
    'div[style*="break-after"]',
)
BLOCK_SELECTORS = (
    *TEXT_BLOCK_TAGS,
    "tr",
    *MEDIA_TAGS,
    "a[href]",
    *CLASS_BLOCK_SELECTORS,
    *SUPPLEMENTAL_TEXT_BLOCK_SELECTORS,
    *STRUCTURAL_SEPARATOR_SELECTORS,
)
BLOCK_SELECTOR = ", ".join(BLOCK_SELECTORS)
EXCLUDED_VISIBLE_TEXT_TAGS = frozenset(("script", "style", "template", "noscript"))
REFERENCE_ATTRIBUTES = ("href", "title", "target", "rel", "download", "type")
MEDIA_ATTRIBUTES = (
    "src",
    "srcset",
    "alt",
    "title",
    "width",
    "height",
    "poster",
    "controls",
    "loop",
    "muted",
    "autoplay",
    "data",
    "type",
    "role",
    "aria-label",
    "viewbox",
)
SOURCE_ATTRIBUTES = ("src", "srcset", "type", "media")
ICON_ATTRIBUTES = ("title", "aria-label", "role")
SOURCE_NODE_ID_PREFIX = "adr-source-"


def extract_blocks(
    html: str,
    body_selectors: Iterable[str] = DEFAULT_BODY_SELECTORS,
    excluded_selectors: Iterable[str] = DEFAULT_EXCLUDED_SELECTORS,
) -> tuple[ContentBlock, ...]:
    """HTML文字列から本文候補を選び、比較対象ブロックを抽出する。

    Args:
        html: Antoraが生成したHTML文字列。
        body_selectors: 本文領域候補を優先順に並べたCSSセレクター。
        excluded_selectors: 本文領域内から除外するノイズ要素のCSSセレクター。

    Returns:
        差分計算に使う本文ブロック列。
    """
    root, source_node_ids = _prepare_body_root(
        html,
        body_selectors,
        excluded_selectors,
    )

    descendants = tuple(root.descendants)
    document_order = {id(node): index for index, node in enumerate(descendants)}
    block_entries: list[tuple[int, ContentBlock]] = []
    covered_text_node_ids: set[int] = set()
    table_indexes: dict[int, int] = {}
    table_row_indexes: dict[int, int] = {}
    for element in root.select(BLOCK_SELECTOR):
        if (
            not isinstance(element, Tag)
            or _has_block_ancestor(element, root)
            or _is_excluded_visible_content(element, root)
        ):
            continue
        block = _content_block(
            element,
            table_indexes,
            table_row_indexes,
            source_node_ids,
        )
        if block is not None:
            block_entries.append((document_order[id(element)], block))
            covered_text_node_ids.update(
                id(node)
                for node in element.descendants
                if isinstance(node, NavigableString)
            )

    # 既存ブロックが所有しない可視文字列だけを安全なフォールバックとして補う。
    for node in descendants:
        if (
            not isinstance(node, NavigableString)
            or id(node) in covered_text_node_ids
            or _is_excluded_visible_content(node, root)
        ):
            continue
        block = _fallback_visible_text_block(node, source_node_ids)
        if block is not None:
            block_entries.append((document_order[id(node)], block))

    block_entries.sort(key=lambda entry: entry[0])
    return _blocks_with_heading_paths(tuple(block for _, block in block_entries))


def _blocks_with_heading_paths(
    blocks: tuple[ContentBlock, ...],
) -> tuple[ContentBlock, ...]:
    """DOM順の各ブロックへ直近のh1-h6階層を表示専用情報として付ける。

    Args:
        blocks: 文書順へ整列済みの本文ブロック列。

    Returns:
        見出し自身を含む現在位置の階層を付けた本文ブロック列。
    """
    heading_levels: list[str | None] = [None] * len(HEADING_LEVEL_BY_TAG)
    annotated: list[ContentBlock] = []
    for block in blocks:
        if block.kind == "heading" and block.heading_level is not None:
            level_index = block.heading_level - 1
            # 上位階層を維持し、同階層以下の古い見出しだけを破棄する。
            heading_levels[level_index:] = [None] * (len(heading_levels) - level_index)
            heading_levels[level_index] = block.display_text or block.text
        annotated.append(
            replace(
                block,
                heading_path=tuple(
                    heading for heading in heading_levels if heading is not None
                ),
            )
        )
    return tuple(annotated)


def extract_image_dependencies(
    html: str,
    body_selectors: Iterable[str] = DEFAULT_BODY_SELECTORS,
    excluded_selectors: Iterable[str] = DEFAULT_EXCLUDED_SELECTORS,
) -> tuple[ImageDependency, ...]:
    """HTMLの比較対象本文から画像ファイル参照だけを抽出する。

    Args:
        html: Antoraが生成したHTML文字列。
        body_selectors: 本文領域候補を優先順に並べたCSSセレクター。
        excluded_selectors: 本文領域内から除外するノイズ要素のCSSセレクター。

    Returns:
        DOM順の画像ファイル参照。ファイル内容のメタデータは未解決である。
    """
    root, _ = _prepare_body_root(html, body_selectors, excluded_selectors)
    return _image_dependencies(root)


def annotate_original_html(
    html: str,
    annotations: Iterable[SourceNodeDiffAnnotation | SourceNodeGapAnnotation],
    *,
    stylesheet_url: str,
) -> str:
    """元HTMLの対応要素へ表示専用の差分属性と説明を付与する。

    Args:
        html: 注釈を付ける元HTML文字列。
        annotations: source node IDに対応する差分状態または位置ガイド列。
        stylesheet_url: 本ツールが提供する元画面差分専用CSSのURL。

    Returns:
        元要素の内容を維持し、対応できた要素だけへ注釈を加えたHTML文字列。
    """
    soup = BeautifulSoup(html, "lxml")
    source_node_ids = _source_node_ids(soup)
    elements_by_source_id = {
        source_node_id: element
        for element in soup.find_all(True)
        if (source_node_id := source_node_ids.get(id(element))) is not None
    }

    document_root = soup.html if isinstance(soup.html, Tag) else soup
    document_root["data-adr-diff-highlights"] = "on"
    head = soup.head
    if not isinstance(head, Tag):
        head = soup.new_tag("head")
        document_root.insert(0, head)
    stylesheet = soup.new_tag(
        "link",
        rel="stylesheet",
        href=stylesheet_url,
    )
    stylesheet["data-adr-original-overlay-style"] = ""
    head.append(stylesheet)

    description_host = soup.body if isinstance(soup.body, Tag) else document_root
    status_labels = {"added": "追加", "deleted": "削除", "changed": "変更"}
    annotated_table_captions: set[int] = set()
    gap_insertion_tails: dict[tuple[int, str], Tag] = {}
    for ordinal, annotation in enumerate(annotations, start=1):
        if isinstance(annotation, SourceNodeGapAnnotation):
            anchor = (
                elements_by_source_id.get(annotation.source_node_id)
                if annotation.source_node_id is not None
                else None
            )
            element = _insert_original_gap_marker(
                soup,
                description_host,
                anchor,
                annotation,
                insertion_tails=gap_insertion_tails,
            )
        else:
            element = elements_by_source_id.get(annotation.source_node_id)
            if element is None:
                continue

        targets: list[tuple[Tag, str]] = []
        if annotation.status != "unchanged":
            targets.append((element, annotation.status))
        if isinstance(annotation, SourceNodeDiffAnnotation) and element.name == "tr":
            _annotate_original_table_cells(
                element,
                annotation.table_cells,
                row_index=annotation.table_row_index,
            )
            table = element.find_parent("table")
            caption_status = annotation.table_caption_status
            if (
                isinstance(table, Tag)
                and caption_status is not None
                and caption_status != "unchanged"
                and id(table) not in annotated_table_captions
            ):
                caption = table.find("caption", class_="title", recursive=False)
                if isinstance(caption, Tag):
                    targets.append((caption, caption_status))
                    annotated_table_captions.add(id(table))
        if not targets:
            continue

        description_id = f"adr-diff-description-{ordinal}"
        description = soup.new_tag("span", id=description_id)
        description["class"] = "adr-original-diff-description"
        primary_status = targets[0][1]
        description_kind = (
            "位置" if isinstance(annotation, SourceNodeGapAnnotation) else "差分"
        )
        description.string = (
            f"{status_labels[primary_status]}{description_kind}。"
            "選択すると同じ差分の詳細へ移動する。"
        )
        description_host.append(description)

        for target, status in targets:
            _annotate_original_diff_target(
                target,
                annotation,
                status=status,
                description_id=description_id,
            )
        if isinstance(annotation, SourceNodeDiffAnnotation):
            _annotate_original_inline_text(
                soup,
                element,
                annotation.inline_segments,
            )
            _annotate_original_code_lines(
                soup,
                element,
                annotation.code_lines,
            )

    return str(soup)


def _insert_original_gap_marker(
    soup: BeautifulSoup,
    description_host: Tag,
    anchor: Tag | None,
    annotation: SourceNodeGapAnnotation,
    *,
    insertion_tails: dict[tuple[int, str], Tag],
) -> Tag:
    """隣接ブロック境界へレイアウトを占有しない差分位置ガイドを挿入する。

    Args:
        soup: 元HTMLを解析したBeautifulSoup文書。
        description_host: 対応ブロックがない文書でガイドを置く要素。
        anchor: ガイド位置に隣接する実在DOM要素。
        annotation: 差分ID、状態、挿入方向を持つ位置ガイド。
        insertion_tails: 同じ境界へ複数ガイドを文書順で挿入するための末尾要素。

    Returns:
        差分選択属性を付ける位置ガイド要素。
    """
    status_labels = {"added": "追加位置", "deleted": "削除位置", "changed": "変更位置"}
    marker = soup.new_tag("span")
    marker["class"] = "adr-original-gap-marker"
    marker["data-adr-diff-gap"] = "true"
    marker["role"] = "button"
    label = soup.new_tag("span")
    label["class"] = "adr-original-gap-label"
    label.string = status_labels[annotation.status]
    marker.append(label)

    insertion_node: Tag = marker
    if isinstance(anchor, Tag) and anchor.name == "tr":
        row = soup.new_tag("tr")
        row["class"] = "adr-original-gap-row"
        cell = soup.new_tag("td")
        cell["colspan"] = str(_original_table_column_span(anchor))
        cell.append(marker)
        row.append(cell)
        insertion_node = row

    host = anchor if isinstance(anchor, Tag) else description_host
    key = (id(host), annotation.placement)
    previous_tail = insertion_tails.get(key)
    if previous_tail is not None:
        previous_tail.insert_after(insertion_node)
    elif isinstance(anchor, Tag) and annotation.placement == "before":
        anchor.insert_before(insertion_node)
    elif isinstance(anchor, Tag):
        anchor.insert_after(insertion_node)
    elif annotation.placement == "before":
        description_host.insert(0, insertion_node)
    else:
        description_host.append(insertion_node)
    insertion_tails[key] = insertion_node
    return marker


def _original_table_column_span(row: Tag) -> int:
    """位置ガイド行が既存表の全列を覆う安全なcolspanを返す。

    Args:
        row: ガイド位置に隣接する実在表行。

    Returns:
        不正なcolspanを1として扱った1以上の合計列数。
    """
    total = 0
    for cell in row.find_all(("th", "td"), recursive=False):
        try:
            span = int(str(cell.get("colspan", "1")))
        except ValueError:
            span = 1
        total += max(1, span)
    return max(1, total)


def _annotate_original_diff_target(
    element: Tag,
    annotation: SourceNodeDiffAnnotation | SourceNodeGapAnnotation,
    *,
    status: str,
    description_id: str,
) -> None:
    """元画面内の実在要素へ差分移動と説明の共通属性を付ける。

    Args:
        element: 強調と差分詳細への移動を付ける元DOM要素。
        annotation: source node、差分ID、または位置ガイドを持つ表示専用注釈。
        status: 要素へ表示する追加、削除、変更のいずれか。
        description_id: 支援技術向け説明要素のID。
    """
    original_tabindex = _attribute_value(element, "tabindex")
    original_describedby = _attribute_value(element, "aria-describedby")
    if annotation.source_node_id is not None:
        element["data-adr-source-node-id"] = annotation.source_node_id
    element["data-adr-diff-id"] = annotation.diff_block_id
    element["data-adr-diff-status"] = status
    element["data-adr-diff-target"] = str(annotation.target_index)
    element["data-adr-diff-description-id"] = description_id
    element["data-adr-diff-reasons"] = _serialized_original_diff_reasons(
        annotation.reasons
    )
    element["data-adr-original-tabindex"] = original_tabindex or ""
    element["data-adr-original-describedby"] = original_describedby or ""
    element["tabindex"] = original_tabindex or "0"
    element["aria-describedby"] = " ".join(
        value for value in (original_describedby, description_id) if value
    )


def _serialized_original_diff_reasons(
    reasons: tuple[SourceNodeDiffReason, ...],
) -> str:
    """変更理由を親画面が解析できる表示専用JSONへ変換する。

    Args:
        reasons: 通常理由と技術詳細の列。

    Returns:
        HTML属性へエスケープして格納される最小JSON文字列。
    """
    return json.dumps(
        [
            {
                "label": reason.label,
                "old": reason.old_value,
                "new": reason.new_value,
                "technical": reason.technical,
            }
            for reason in reasons
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _annotate_original_table_cells(
    row: Tag,
    annotations: tuple[SourceNodeTableCell, ...],
    *,
    row_index: int | None,
) -> bool:
    """元の表行に実在する変更セルだけへ表示専用状態を付ける。

    Args:
        row: source node IDに対応する`tr`要素。
        annotations: 差分詳細と同じ整列で得た実在セル番号と状態。
        row_index: 表内の0始まり元行番号。

    Returns:
        全セル番号を一意に対応付けて注釈できた場合はTrue。
    """
    if not annotations:
        return False
    cells = _table_cell_elements(row)
    indexes = tuple(annotation.cell_index for annotation in annotations)
    if (
        len(set(indexes)) != len(indexes)
        or any(index < 0 or index >= len(cells) for index in indexes)
        or any(annotation.status == "unchanged" for annotation in annotations)
    ):
        return False

    status_labels = {"added": "追加", "deleted": "削除", "changed": "変更"}
    display_row_number = row_index + 1 if row_index is not None else None
    for annotation in annotations:
        cell = cells[annotation.cell_index]
        row_label = (
            f"行 {display_row_number}、" if display_row_number is not None else ""
        )
        cell_text = _normalized_element_text(cell)
        cell_label = (
            f"{row_label}列 {annotation.cell_index + 1}、"
            f"{status_labels[annotation.status]}セル: {cell_text}"
        )
        original_label = _attribute_value(cell, "aria-label")
        cell["data-adr-table-cell-status"] = annotation.status
        cell["data-adr-table-row-number"] = (
            str(display_row_number) if display_row_number is not None else ""
        )
        cell["data-adr-table-cell-number"] = str(annotation.cell_index + 1)
        cell["data-adr-original-highlight-label"] = cell_label
        cell["data-adr-original-aria-label"] = original_label or ""
        cell["aria-label"] = cell_label
        cell["title"] = (
            f"{row_label}列 {annotation.cell_index + 1}: "
            f"{status_labels[annotation.status]}"
        )
    return True


def _annotate_original_inline_text(
    soup: BeautifulSoup,
    element: Tag,
    segments: tuple[SourceNodeTextDiffSegment, ...],
) -> bool:
    """通常文章の細粒度差分を元のテキストノード内へ安全に付与する。

    Args:
        soup: 元HTMLを解析したBeautifulSoup文書。
        element: ブロック注釈済みの抽出元DOM要素。
        segments: 差分詳細と同じ正規化本文を持つ細粒度差分列。

    Returns:
        全文と文字位置を一意に対応付けて変更範囲を付与できた場合はTrue。
    """
    if not segments:
        return False
    if any(
        segment.status not in {"unchanged", "added", "deleted"} for segment in segments
    ):
        return False

    text_nodes: list[NavigableString] = []
    normalized_fragments: list[str] = []
    for descendant in tuple(element.descendants):
        if not isinstance(descendant, NavigableString) or _is_excluded_visible_content(
            descendant,
            element,
        ):
            continue
        normalized = " ".join(str(descendant).split())
        if not normalized:
            continue
        text_nodes.append(descendant)
        normalized_fragments.append(normalized)

    normalized_text = " ".join(normalized_fragments)
    segment_text = "".join(segment.text for segment in segments)
    if not normalized_text or segment_text != normalized_text:
        return False

    statuses = tuple(
        status
        for segment in segments
        for status in (segment.status,) * len(segment.text)
    )
    replacements: list[tuple[NavigableString, tuple[tuple[str, str | None], ...]]] = []
    normalized_offset = 0
    changed_range_found = False
    for node_index, (text_node, normalized) in enumerate(
        zip(text_nodes, normalized_fragments, strict=True)
    ):
        if node_index:
            normalized_offset += 1
        raw_text = str(text_node)
        raw_statuses: list[str | None] = [None] * len(raw_text)
        local_offset = 0
        raw_tokens = tuple(re.finditer(r"\S+", raw_text))
        normalized_tokens = normalized.split(" ")
        if len(raw_tokens) != len(normalized_tokens):
            return False
        for token_index, (raw_token, normalized_token) in enumerate(
            zip(raw_tokens, normalized_tokens, strict=True)
        ):
            if raw_token.group(0) != normalized_token:
                return False
            if token_index:
                local_offset += 1
            for character_offset, raw_character_index in enumerate(
                range(raw_token.start(), raw_token.end())
            ):
                status = statuses[normalized_offset + local_offset + character_offset]
                if status in {"added", "deleted"}:
                    raw_statuses[raw_character_index] = status
                    changed_range_found = True
            local_offset += len(normalized_token)

        node_runs: list[tuple[str, str | None]] = []
        run_start = 0
        run_status = raw_statuses[0] if raw_statuses else None
        for raw_index in range(1, len(raw_text)):
            if raw_statuses[raw_index] == run_status:
                continue
            node_runs.append((raw_text[run_start:raw_index], run_status))
            run_start = raw_index
            run_status = raw_statuses[raw_index]
        if raw_text:
            node_runs.append((raw_text[run_start:], run_status))
        replacements.append((text_node, tuple(node_runs)))
        normalized_offset += len(normalized)

    if not changed_range_found or normalized_offset != len(normalized_text):
        return False

    status_labels = {"added": "追加範囲", "deleted": "削除範囲"}
    for text_node, replacement_runs in replacements:
        for text, status in replacement_runs:
            if not text:
                continue
            if status not in status_labels:
                text_node.insert_before(NavigableString(text))
                continue
            inline = soup.new_tag("span")
            inline["class"] = (
                f"adr-original-inline-diff adr-original-inline-diff-{status}"
            )
            inline["data-adr-inline-diff-status"] = status
            inline_label = f"{status_labels[status]}: {text}"
            inline["data-adr-original-highlight-label"] = inline_label
            inline["aria-label"] = inline_label
            inline.string = text
            text_node.insert_before(inline)
        text_node.extract()
    return True


def _annotate_original_code_lines(
    soup: BeautifulSoup,
    element: Tag,
    code_lines: tuple[SourceNodeCodeLine, ...],
) -> bool:
    """プレーンなコードDOMへ実在行の番号と状態を安全に付与する。

    Args:
        soup: 元HTMLを解析したBeautifulSoup文書。
        element: ブロック注釈済みの`pre`要素。
        code_lines: placeholderを除いた元画面用コード行列。

    Returns:
        コード全文と行列を一意に対応付けて注釈できた場合はTrue。
    """
    if not code_lines:
        return False
    if any(
        line.line_number != index
        or line.status not in {"unchanged", "changed", "added", "deleted"}
        for index, line in enumerate(code_lines, start=1)
    ):
        return False

    code_host = _plain_code_text_host(element)
    if code_host is None or len(code_host.contents) != 1:
        return False
    text_node = code_host.contents[0]
    if not isinstance(text_node, NavigableString):
        return False

    raw_text = str(text_node)
    core_start = len(raw_text) - len(raw_text.lstrip())
    core_end = len(raw_text.rstrip())
    prefix = raw_text[:core_start]
    core = raw_text[core_start:core_end]
    suffix = raw_text[core_end:]
    if any(character not in {"\r", "\n"} for character in prefix + suffix):
        return False

    raw_lines = tuple(core.splitlines(keepends=True))
    line_parts = tuple(_split_code_line_ending(raw_line) for raw_line in raw_lines)
    if tuple(text for text, _ in line_parts) != tuple(line.text for line in code_lines):
        return False

    status_labels = {
        "unchanged": "変更なし",
        "changed": "変更",
        "added": "追加",
        "deleted": "削除",
    }
    status_symbols = {
        "unchanged": " ",
        "changed": "~",
        "added": "+",
        "deleted": "-",
    }
    text_node.insert_before(NavigableString(prefix))
    for line, (text, ending) in zip(code_lines, line_parts, strict=True):
        line_element = soup.new_tag("span")
        line_element["class"] = (
            f"adr-original-code-line adr-original-code-line-{line.status}"
        )
        line_element["data-adr-code-line-status"] = line.status
        line_element["data-adr-code-line-number"] = str(line.line_number)
        line_element["data-adr-code-line-symbol"] = status_symbols[line.status]
        line_label = f"行 {line.line_number}、{status_labels[line.status]}: {text}"
        line_element["data-adr-original-highlight-label"] = line_label
        line_element["aria-label"] = line_label
        line_element["title"] = f"行 {line.line_number}: {status_labels[line.status]}"
        line_element.string = text
        text_node.insert_before(line_element)
        text_node.insert_before(NavigableString(ending))
    text_node.insert_before(NavigableString(suffix))
    text_node.extract()
    return True


def _plain_code_text_host(element: Tag) -> Tag | None:
    """行注釈を安全に付けられる単一テキストのコード要素を返す。

    Args:
        element: source node IDに対応するコードブロック要素。

    Returns:
        `pre`自身または直下の単一`code`。曖昧なDOMではNone。
    """
    if element.name == "code":
        return element
    if element.name != "pre":
        return None
    direct_tags = tuple(child for child in element.children if isinstance(child, Tag))
    direct_text = tuple(
        str(child)
        for child in element.children
        if isinstance(child, NavigableString) and str(child).strip()
    )
    if direct_text:
        return element if not direct_tags else None
    if not direct_tags:
        return element
    if len(direct_tags) == 1 and direct_tags[0].name == "code":
        return direct_tags[0]
    return None


def _split_code_line_ending(raw_line: str) -> tuple[str, str]:
    """コード行を本文と元の改行文字へ分割する。

    Args:
        raw_line: `splitlines(keepends=True)`で得たコード行。

    Returns:
        改行文字を除いた本文と、維持する改行文字。
    """
    text = raw_line.rstrip("\r\n")
    return text, raw_line[len(text) :]


def _prepare_body_root(
    html: str,
    body_selectors: Iterable[str],
    excluded_selectors: Iterable[str],
) -> tuple[Tag, dict[int, str]]:
    """HTMLを解析し、ノイズ要素を除いた本文ルートを返す。

    Args:
        html: Antoraが生成したHTML文字列。
        body_selectors: 本文領域候補を優先順に並べたCSSセレクター。
        excluded_selectors: 本文領域内から除外するノイズ要素のCSSセレクター。

    Returns:
        ノイズ要素を除去した本文ルートと、解析直後のDOM要素ID対応。
    """
    soup = BeautifulSoup(html, "lxml")
    source_node_ids = _source_node_ids(soup)
    root = _select_body_root(soup, body_selectors)
    _remove_noise(root, excluded_selectors)
    return root, source_node_ids


def _source_node_ids(soup: BeautifulSoup) -> dict[int, str]:
    """解析済みHTMLの全DOM要素へ文書順の表示専用IDを割り当てる。

    Args:
        soup: 元HTMLを解析したBeautifulSoup文書。

    Returns:
        PythonオブジェクトIDを表示専用source node IDへ対応付ける辞書。
    """
    return {
        id(element): f"{SOURCE_NODE_ID_PREFIX}{index}"
        for index, element in enumerate(soup.find_all(True), start=1)
    }


def _content_block(
    element: Tag,
    table_indexes: dict[int, int],
    table_row_indexes: dict[int, int],
    source_node_ids: dict[int, str],
) -> ContentBlock | None:
    """HTML要素から差分用ブロックを作成する。

    Args:
        element: ブロック対象のHTML要素。
        table_indexes: HTML上の表要素を本文内の表番号へ対応付ける辞書。
        table_row_indexes: HTML上の表要素ごとに次の行番号を保持する辞書。
        source_node_ids: DOM要素を表示専用source node IDへ対応付ける辞書。

    Returns:
        空テキストでなければContentBlock、空の場合はNone。
    """
    separator_kind = _separator_kind(element)
    if separator_kind is not None:
        return ContentBlock(
            kind="separator",
            text="区切り",
            display_text=(
                "水平線" if separator_kind == "horizontal_rule" else "改ページ"
            ),
            structure_metadata=(
                BlockStructureMetadata(
                    key="separator_kind",
                    value=separator_kind,
                ),
            ),
            source_node_id=source_node_ids.get(id(element)),
        )
    if _is_separator_style_candidate(element):
        # selectorへ該当しても改ページを表さない値は要素全体を所有せず、
        # 通常の未包含文字列と同じフォールバック規則へ委ねる。
        return None

    heading_anchor_id = _heading_anchor_id(element)
    legacy_diff_id_text = None
    if heading_anchor_id is not None:
        previous_text = _text_with_inline_references(
            element,
            include_heading_self_link=True,
        )
        current_text = _block_text(element)
        if previous_text != current_text:
            legacy_diff_id_text = previous_text
        text = current_text
    else:
        text = _block_text(element)
    if not text:
        return None
    if element.name == "tr":
        # 表行は差分比較用テキストに加えて、表示復元用のセル情報を保持する。
        table_index, row_index = _table_position(
            element,
            table_indexes,
            table_row_indexes,
        )
        display_cells, cell_segments, inline_references = _table_display_content(
            element,
            table_index=table_index,
            row_index=row_index,
        )
        return ContentBlock(
            kind="table_row",
            text=text,
            link_neutral_text=_link_neutral_text(element),
            cells=_table_cells(element),
            link_neutral_cells=tuple(
                _link_neutral_text(cell) for cell in _table_cell_elements(element)
            ),
            display_text=" | ".join(display_cells),
            display_cells=display_cells,
            cell_display_segments=cell_segments,
            inline_comparison_segments=_inline_comparison_segments(
                element,
                include_table_cell_structure=True,
            ),
            structure_metadata=_block_structure_metadata(element),
            cell_inline_comparison_segments=tuple(
                _inline_comparison_segments(
                    cell,
                    include_table_cell_structure=True,
                )
                for cell in _table_cell_elements(element)
            ),
            cell_structure_metadata=tuple(
                _table_cell_structure_metadata(cell)
                for cell in _table_cell_elements(element)
            ),
            inline_references=inline_references,
            image_dependencies=_image_dependencies(element),
            cell_roles=_table_cell_roles(element),
            table_index=table_index,
            row_index=row_index,
            source_node_id=source_node_ids.get(id(element)),
        )
    if _is_media_block(element):
        return ContentBlock(
            kind=_block_kind(element),
            text=text,
            link_neutral_text=text,
            asset_kind=_media_label(element),
            asset_src=_media_src(element),
            asset_alt=_media_attribute(element, "alt"),
            asset_title=_media_attribute(element, "title"),
            asset_caption=_caption_text(element) or None,
            image_dependencies=_image_dependencies(element),
            source_node_id=source_node_ids.get(id(element)),
        )
    display_text, display_segments, inline_references = _display_content(
        element,
        include_non_link_summaries=not (
            _is_reference_element(element) or _is_admonition_block(element)
        ),
    )
    if _is_reference_element(element) and not display_text and inline_references:
        # 表示文字列がない単独リンクも、変更なし表示で見失わないよう明示する。
        display_text = "（表示文字列なし）"
        display_segments = (
            InlineDisplaySegment(
                kind=inline_references[0].kind,
                text=display_text,
                reference_index=0,
            ),
        )
    list_path = _list_path(element)
    block = ContentBlock(
        kind=_block_kind(element),
        text=text,
        link_neutral_text=_link_neutral_text(element),
        heading_anchor_id=heading_anchor_id,
        legacy_diff_id_text=legacy_diff_id_text,
        heading_level=_heading_level(element),
        list_kind=_list_kind(element),
        list_depth=(len(list_path) or None),
        list_path=list_path,
        display_text=display_text,
        display_segments=display_segments,
        inline_comparison_segments=_inline_comparison_segments(element),
        structure_metadata=_block_structure_metadata(element),
        inline_references=inline_references,
        image_dependencies=_image_dependencies(element),
        source_node_id=source_node_ids.get(id(element)),
    )
    # 元の表示・差分ID用本文を保持したまま番号なしの比較情報を加える。
    return _heading_number_comparison(block, element)


def _heading_number_comparison(block: ContentBlock, element: Tag) -> ContentBlock:
    """見出しの複製から番号だけを除き、既存の抽出規則で比較情報を生成する。

    Args:
        block: 元の表示値と正規比較情報を持つ本文ブロック。
        element: 元のHTML見出し要素。

    Returns:
        元DOMと表示を変えずに番号なし比較情報を加えたブロック。
    """
    if block.kind != "heading" or block.heading_level is None:
        return block
    number = heading_number_prefix(block.display_text or block.text)
    if number is None:
        return block
    # リンク内番号の表示文字列サマリーにも同じ除去規則を反映する。
    # DOMの意味境界と属性を残した複製を使い、リンク・強調の別規則を作らない。
    neutral_element = deepcopy(element)
    remaining = len(number)
    for node in tuple(neutral_element.descendants):
        if not isinstance(node, NavigableString) or _is_excluded_visible_content(
            node, neutral_element
        ):
            continue
        text = str(node).lstrip()
        consumed = min(remaining, len(text))
        remaining -= consumed
        text = text[consumed:].lstrip()
        node.replace_with(NavigableString(text))
        if remaining == 0 and text:
            break
    return replace(
        block,
        heading_number=number,
        number_neutral_text=_block_text(neutral_element),
        number_link_neutral_text=_link_neutral_text(neutral_element),
        number_neutral_inline_segments=_inline_comparison_segments(neutral_element),
    )


def _fallback_visible_text_block(
    text_node: NavigableString,
    source_node_ids: dict[int, str],
) -> ContentBlock | None:
    """既存ブロックに属さない可視文字列を安全な段落ブロックへ変換する。

    Args:
        text_node: 本文ルート内の未包含文字列ノード。
        source_node_ids: DOM要素を表示専用source node IDへ対応付ける辞書。

    Returns:
        空白正規化後に内容があれば段落ブロック、空の場合はNone。
    """
    text = " ".join(str(text_node).split())
    if not text:
        return None
    segment = InlineDisplaySegment(kind="text", text=text)
    source_element = text_node.parent if isinstance(text_node.parent, Tag) else None
    return ContentBlock(
        kind="paragraph",
        text=text,
        link_neutral_text=text,
        display_text=text,
        display_segments=(segment,),
        inline_comparison_segments=(InlineComparisonSegment(kind="text", text=text),),
        source_node_id=(
            source_node_ids.get(id(source_element))
            if source_element is not None
            else None
        ),
    )


def _inline_comparison_segments(
    element: Tag,
    *,
    include_table_cell_structure: bool = False,
) -> tuple[InlineComparisonSegment, ...]:
    """通常本文内の意味を持つインライン要素をDOM順に正規化する。

    Args:
        element: 比較専用インラインセグメントを抽出するブロック要素。
        include_table_cell_structure: 表セル内の段落・リスト境界も保持する場合はTrue。

    Returns:
        通常テキスト、意味境界、改行、参照境界、メディア、アイコンの列。
    """
    if element.name == "pre" or _is_media_block(element):
        return ()

    segments: list[InlineComparisonSegment] = []

    def append(kind: InlineComparisonSegmentKind, text: str = "") -> None:
        """正規化済みセグメントを隣接テキストの結合規則付きで追加する。"""
        if kind == "text":
            normalized = " ".join(text.split())
            if not normalized:
                return
            if segments and segments[-1].kind == "text":
                previous = segments[-1]
                segments[-1] = InlineComparisonSegment(
                    kind="text",
                    text=f"{previous.text} {normalized}",
                )
                return
            text = normalized
        segments.append(InlineComparisonSegment(kind=kind, text=text))

    def visit(node: PageElement) -> None:
        """対象ノードと子孫を安全な比較専用セグメントへ変換する。"""
        if not isinstance(node, (Tag, NavigableString)):
            return
        if _is_excluded_visible_content(node, element):
            return
        if isinstance(node, NavigableString):
            append("text", str(node))
            return
        if _is_heading_self_link(node, element):
            return
        if node.name == "br":
            append("line_break")
            return
        # HTML属性になったチェック状態も可視本文として比較する。
        checkbox = _checkbox_text(node)
        if checkbox:
            append("text", checkbox)
            return
        if _is_media_block(node):
            append("media", _media_text(node))
            return
        if _is_icon_element(node):
            append("icon", _icon_text(node))
            return

        boundary_kind: (
            tuple[InlineComparisonSegmentKind, InlineComparisonSegmentKind] | None
        ) = None
        if node.name == "strong":
            boundary_kind = ("strong_start", "strong_end")
        elif node.name == "em":
            boundary_kind = ("emphasis_start", "emphasis_end")
        elif node.name in {"s", "del"}:
            boundary_kind = ("strikethrough_start", "strikethrough_end")
        elif include_table_cell_structure and node.name == "p":
            boundary_kind = ("paragraph_start", "paragraph_end")
        elif include_table_cell_structure and node.name in {"ul", "ol"}:
            list_kind = "ordered" if node.name == "ol" else "unordered"
            append("list_start", list_kind)
            for child in node.children:
                visit(child)
            append("list_end", list_kind)
            return
        elif include_table_cell_structure and node.name == "li":
            boundary_kind = ("list_item_start", "list_item_end")
        elif include_table_cell_structure and node.name in {"th", "td"}:
            boundary_kind = ("table_cell_start", "table_cell_end")
        elif _is_reference_element(node):
            append("reference_start", _reference_text(node))
            for child in node.children:
                visit(child)
            append("reference_end")
            return

        if boundary_kind is not None:
            append(boundary_kind[0])
        for child in node.children:
            visit(child)
        if boundary_kind is not None:
            append(boundary_kind[1])

    for child in element.children:
        visit(child)
    return tuple(segments)


def _table_display_content(
    element: Tag,
    *,
    table_index: int | None,
    row_index: int | None,
) -> tuple[
    tuple[str, ...],
    tuple[tuple[InlineDisplaySegment, ...], ...],
    tuple[InlineReference, ...],
]:
    """表行から自然なセル本文とセル座標付きリンク情報を作る。

    Args:
        element: `tr`要素。
        table_index: 本文内の0始まり表番号。
        row_index: 表内の0始まり行番号。

    Returns:
        表示用セル文字列、セル別表示セグメント、行内リンク情報。
    """
    display_cells: list[str] = []
    cell_segments: list[tuple[InlineDisplaySegment, ...]] = []
    inline_references: list[InlineReference] = []
    for cell_index, cell in enumerate(_table_cell_elements(element)):
        display_text, segments, references = _display_content(
            cell,
            ordinal_offset=len(inline_references),
            table_index=table_index,
            row_index=row_index,
            cell_index=cell_index,
            preserve_block_structure=True,
        )
        segment_offset = len(inline_references)
        display_cells.append(display_text)
        cell_segments.append(
            tuple(
                InlineDisplaySegment(
                    kind=segment.kind,
                    text=segment.text,
                    reference_index=(
                        segment.reference_index + segment_offset
                        if segment.reference_index is not None
                        else None
                    ),
                )
                for segment in segments
            )
        )
        inline_references.extend(references)
    return tuple(display_cells), tuple(cell_segments), tuple(inline_references)


def _display_content(
    element: Tag,
    *,
    ordinal_offset: int = 0,
    table_index: int | None = None,
    row_index: int | None = None,
    cell_index: int | None = None,
    include_non_link_summaries: bool = True,
    preserve_block_structure: bool = False,
) -> tuple[str, tuple[InlineDisplaySegment, ...], tuple[InlineReference, ...]]:
    """HTML要素から自然な本文とHTML順のリンクセグメントを作る。

    Args:
        element: 表示内容を抽出するHTML要素。
        ordinal_offset: 親ブロック内のリンク出現番号へ加算する件数。
        table_index: 本文内の0始まり表番号。
        row_index: 表内の0始まり行番号。
        cell_index: 行内の0始まりセル番号。
        include_non_link_summaries: インライン画像とアイコンの既存サマリーを付ける場合はTrue。
        preserve_block_structure: 表セル内の段落・リスト・改行を表示用に保持する場合はTrue。

    Returns:
        自然な表示本文、表示セグメント、リンク情報。
    """
    reference_elements = _reference_elements(element)
    reference_indexes = {
        id(reference): index for index, reference in enumerate(reference_elements)
    }
    references = tuple(
        _inline_reference(
            reference,
            ordinal=ordinal_offset + index + 1,
            table_index=table_index,
            row_index=row_index,
            cell_index=cell_index,
        )
        for index, reference in enumerate(reference_elements)
    )

    segments: list[InlineDisplaySegment] = []
    for descendant in element.descendants:
        if not isinstance(
            descendant, (NavigableString, Tag)
        ) or _is_excluded_visible_content(
            descendant,
            element,
        ):
            continue
        # 通常HTMLとAsciiDoc/Markdownのcheckboxを同じ記号で表示する。
        text = (
            _checkbox_text(descendant)
            if isinstance(descendant, Tag)
            else " ".join(str(descendant).split())
        )
        if not text:
            continue
        reference_index = _containing_reference_index(
            descendant,
            element,
            reference_indexes,
        )
        kind = (
            references[reference_index].kind if reference_index is not None else "text"
        )
        # 既存の空白正規化と同様、HTML上の文字列断片を単一空白で連結する。
        text = f" {text}" if segments else text
        if (
            segments
            and segments[-1].kind == kind
            and segments[-1].reference_index == reference_index
        ):
            previous = segments[-1]
            segments[-1] = InlineDisplaySegment(
                kind=previous.kind,
                text=previous.text + text,
                reference_index=previous.reference_index,
            )
            continue
        segments.append(
            InlineDisplaySegment(
                kind=kind,
                text=text,
                reference_index=reference_index,
            )
        )
    if include_non_link_summaries:
        for summary in _inline_non_link_summaries(element):
            text = f" {summary}" if segments else summary
            if segments and segments[-1].kind == "text":
                previous = segments[-1]
                segments[-1] = InlineDisplaySegment(
                    kind="text",
                    text=previous.text + text,
                )
            else:
                segments.append(InlineDisplaySegment(kind="text", text=text))
    display_segments = tuple(segments)
    structured_segments = (
        _table_cell_display_segments(
            element,
            references=references,
            reference_indexes=reference_indexes,
            include_non_link_summaries=include_non_link_summaries,
        )
        if preserve_block_structure
        else display_segments
    )
    return (
        "".join(segment.text for segment in display_segments),
        structured_segments,
        references,
    )


def _table_cell_display_segments(
    element: Tag,
    *,
    references: tuple[InlineReference, ...],
    reference_indexes: dict[int, int],
    include_non_link_summaries: bool,
) -> tuple[InlineDisplaySegment, ...]:
    """表セルの安全な本文と段落・リスト構造をDOM順に保持する。

    Args:
        element: 表示内容を抽出する`th`または`td`要素。
        references: 表セル内の表示用リンク情報。
        reference_indexes: リンク要素IDとセル内参照番号の対応。
        include_non_link_summaries: 画像とアイコンの既存サマリーを付ける場合はTrue。

    Returns:
        固定の意味種別だけで構成した表示セグメント列。
    """
    segments: list[InlineDisplaySegment] = []
    has_inline_content = False

    def append(
        kind: InlineDisplaySegmentKind,
        text: str = "",
        reference_index: int | None = None,
    ) -> None:
        """表示セグメントを空白正規化と隣接本文の結合付きで追加する。"""
        nonlocal has_inline_content
        if kind in {"text", "link", "attachment"}:
            normalized = " ".join(text.split())
            if not normalized:
                return
            if has_inline_content:
                normalized = f" {normalized}"
            if (
                segments
                and segments[-1].kind == kind
                and segments[-1].reference_index == reference_index
            ):
                previous = segments[-1]
                segments[-1] = InlineDisplaySegment(
                    kind=previous.kind,
                    text=previous.text + normalized,
                    reference_index=previous.reference_index,
                )
            else:
                segments.append(
                    InlineDisplaySegment(
                        kind=kind,
                        text=normalized,
                        reference_index=reference_index,
                    )
                )
            has_inline_content = True
            return
        segments.append(InlineDisplaySegment(kind=kind, text=text))
        # ブロック境界と強制改行をまたいだ不要な先頭空白を作らない。
        has_inline_content = False

    def visit(node: PageElement) -> None:
        """表セルの子孫を許可済み表示イベントへ変換する。"""
        if not isinstance(node, (Tag, NavigableString)):
            return
        if _is_excluded_visible_content(node, element):
            return
        if isinstance(node, NavigableString):
            reference_index = _containing_reference_index(
                node,
                element,
                reference_indexes,
            )
            kind: InlineDisplaySegmentKind = (
                references[reference_index].kind
                if reference_index is not None
                else "text"
            )
            append(kind, str(node), reference_index)
            return
        if _is_heading_self_link(node, element):
            return
        if node.name == "br":
            append("line_break")
            return

        checkbox = _checkbox_text(node)
        if checkbox:
            append("text", checkbox)
            return

        boundary: tuple[InlineDisplaySegmentKind, InlineDisplaySegmentKind] | None = (
            None
        )
        boundary_text = ""
        if node.name == "p":
            boundary = ("paragraph_start", "paragraph_end")
        elif node.name in {"ul", "ol"}:
            boundary = ("list_start", "list_end")
            boundary_text = "ordered" if node.name == "ol" else "unordered"
        elif node.name == "li":
            boundary = ("list_item_start", "list_item_end")

        if boundary is not None:
            append(boundary[0], boundary_text)
        for child in node.children:
            visit(child)
        if boundary is not None:
            append(boundary[1], boundary_text)

    for child in element.children:
        visit(child)
    if include_non_link_summaries:
        for summary in _inline_non_link_summaries(element):
            append("text", summary)
    return tuple(segments)


def _reference_elements(element: Tag) -> tuple[Tag, ...]:
    """表示対象要素に含まれるリンクをHTML順で返す。

    Args:
        element: 探索対象のHTML要素。

    Returns:
        自身または子孫の`a[href]`要素。標準的なAntora見出し自己リンクは除く。
    """
    if _is_reference_element(element):
        return (element,)
    return tuple(
        reference
        for reference in element.find_all("a", href=True)
        if isinstance(reference, Tag)
        and not _is_excluded_visible_content(reference, element)
        and not _is_heading_self_link(reference, element)
    )


def _inline_reference(
    element: Tag,
    *,
    ordinal: int,
    table_index: int | None,
    row_index: int | None,
    cell_index: int | None,
) -> InlineReference:
    """`a[href]`要素を表示用リンク情報へ変換する。

    Args:
        element: `a[href]`要素。
        ordinal: 親ブロック内の1始まり出現番号。
        table_index: 本文内の0始まり表番号。
        row_index: 表内の0始まり行番号。
        cell_index: 行内の0始まりセル番号。

    Returns:
        比較対象属性と表示位置を保持するリンク情報。
    """
    return InlineReference(
        kind="attachment" if _is_attachment_reference(element) else "link",
        text=_normalized_element_text(element),
        ordinal=ordinal,
        href=_attribute_value(element, "href"),
        title=_attribute_value(element, "title"),
        target=_attribute_value(element, "target"),
        rel=_attribute_value(element, "rel"),
        download=_attribute_value(element, "download"),
        type=_attribute_value(element, "type"),
        table_index=table_index,
        row_index=row_index,
        cell_index=cell_index,
    )


def _containing_reference_index(
    text: PageElement,
    boundary: Tag,
    reference_indexes: dict[int, int],
) -> int | None:
    """文字列やcheckboxを内包するリンクの表示用インデックスを返す。

    Args:
        text: 判定対象のHTML文字列またはcheckboxノード。
        boundary: 親探索を止める表示対象要素。
        reference_indexes: リンク要素IDから表示用インデックスへの対応。

    Returns:
        リンク内の文字列ならインデックス、通常文字列ならNone。
    """
    parent = text.parent
    while isinstance(parent, Tag):
        reference_index = reference_indexes.get(id(parent))
        if reference_index is not None:
            return reference_index
        if parent is boundary:
            break
        parent = parent.parent
    return None


def _table_position(
    element: Tag,
    table_indexes: dict[int, int],
    table_row_indexes: dict[int, int],
) -> tuple[int | None, int | None]:
    """表行要素の本文内の表番号と行番号を取得する。

    Args:
        element: `tr`要素。
        table_indexes: HTML上の表要素を本文内の表番号へ対応付ける辞書。
        table_row_indexes: HTML上の表要素ごとに次の行番号を保持する辞書。

    Returns:
        表番号と行番号。親`table`がない場合はどちらもNone。
    """
    table = element.find_parent("table")
    if not isinstance(table, Tag):
        return None, None

    table_key = id(table)
    if table_key not in table_indexes:
        table_indexes[table_key] = len(table_indexes)
        table_row_indexes[table_key] = 0

    row_index = table_row_indexes[table_key]
    table_row_indexes[table_key] = row_index + 1
    return table_indexes[table_key], row_index


def _select_body_root(soup: BeautifulSoup, selectors: Iterable[str]) -> Tag:
    """本文領域として扱うHTML要素を選択する。

    Args:
        soup: 解析済みHTML。
        selectors: 本文領域候補のCSSセレクター。

    Returns:
        抽出対象のルート要素。
    """
    for selector in selectors:
        candidate = soup.select_one(selector)
        if isinstance(candidate, Tag):
            return candidate
    if isinstance(soup.body, Tag):
        return soup.body
    return soup


def _remove_noise(root: Tag, selectors: Iterable[str]) -> None:
    """本文領域からナビゲーションなどのノイズ要素を取り除く。

    Args:
        root: 本文抽出のルート要素。
        selectors: 除外するCSSセレクター。
    """
    for selector in selectors:
        for element in root.select(selector):
            element.decompose()


def _has_block_ancestor(element: Tag, root: Tag) -> bool:
    """入れ子になったブロック要素の重複抽出を避ける。

    Args:
        element: 判定対象のHTML要素。
        root: 本文抽出のルート要素。

    Returns:
        elementとrootの間にブロック対象タグが存在する場合はTrue。
    """
    parent = element.parent
    while isinstance(parent, Tag) and parent is not root:
        if _is_block_element(parent):
            # 入れ子リストでは各liを独立ブロックにし、祖先liは許容する。
            if not (element.name == "li" and parent.name == "li"):
                return True
        parent = parent.parent
    return False


def _is_block_element(element: Tag) -> bool:
    """要素が差分対象ブロックとして扱う候補か判定する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        差分対象ブロックの候補であればTrue。
    """
    return (
        element.name in TEXT_BLOCK_TAGS
        or element.name == "tr"
        or _is_media_block(element)
        or _is_reference_element(element)
        or _is_admonition_block(element)
        or _is_supplemental_text_block(element)
        or _is_separator_element(element)
    )


def _is_supplemental_text_block(element: Tag) -> bool:
    """要素が追加の補助本文ブロックか判定する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        脚注定義、説明リスト用語、stem、summary、引用元であればTrue。
    """
    if element.name in {"dt", "summary"}:
        return True
    classes = set(_class_names(element))
    if "stemblock" in classes:
        return True
    if "attribution" in classes:
        quote_block = element.find_parent(class_="quoteblock")
        return isinstance(quote_block, Tag)
    element_id = _attribute_value(element, "id") or ""
    return "footnote" in classes and element_id.startswith("_footnotedef_")


def _block_structure_metadata(
    element: Tag,
) -> tuple[BlockStructureMetadata, ...]:
    """ブロック要素からAsciiDocの意味に対応する構造情報だけを抽出する。

    Args:
        element: ブロック対象のHTML要素。
    Returns:
        固定キーへ正規化した比較用構造メタデータ。
    """
    if element.name == "li":
        list_kind = _list_kind(element)
        if list_kind is None:
            return ()
        return (
            BlockStructureMetadata(
                key="list_kind",
                value=list_kind,
            ),
        )

    if element.name == "pre":
        metadata: list[BlockStructureMetadata] = []
        title = _code_block_title(element)
        language = _code_block_language(element)
        if title:
            metadata.append(BlockStructureMetadata(key="code_title", value=title))
        if language:
            metadata.append(BlockStructureMetadata(key="code_language", value=language))
        return tuple(metadata)

    if element.name == "tr":
        table = element.find_parent("table")
        if not isinstance(table, Tag):
            return ()
        metadata = []
        title = _table_title(table)
        if title:
            metadata.append(BlockStructureMetadata(key="table_title", value=title))
        metadata.append(
            BlockStructureMetadata(
                key="table_column_count",
                value=str(_table_column_count(table)),
            )
        )
        return tuple(metadata)

    return ()


def _table_cell_structure_metadata(
    cell: Tag,
) -> tuple[BlockStructureMetadata, ...]:
    """表セルの種別と結合数を既定値込みで正規化する。

    Args:
        cell: `th`または`td`要素。

    Returns:
        セル種別、行結合数、列結合数の比較用構造メタデータ。
    """
    return (
        BlockStructureMetadata(
            key="cell_role",
            value="header" if cell.name == "th" else "data",
        ),
        BlockStructureMetadata(
            key="cell_rowspan",
            value=str(_positive_integer_attribute(cell, "rowspan")),
        ),
        BlockStructureMetadata(
            key="cell_colspan",
            value=str(_positive_integer_attribute(cell, "colspan")),
        ),
    )


def _list_kind(element: Tag) -> ListKind | None:
    """リスト項目が属する直近リストの種別を返す。

    Args:
        element: ブロック対象のHTML要素。

    Returns:
        `ordered`、`unordered`、またはリスト項目でなければNone。
    """
    if element.name != "li":
        return None
    list_parent = element.find_parent(("ul", "ol"))
    if not isinstance(list_parent, Tag):
        return None
    return "ordered" if list_parent.name == "ol" else "unordered"


def _list_path(element: Tag) -> tuple[int, ...]:
    """リスト項目の祖先から自身までの1始まり兄弟順を返す。

    Args:
        element: ブロック対象のHTML要素。

    Returns:
        各階層の兄弟順。リスト項目でなければ空タプル。
    """
    if element.name != "li":
        return ()
    item_chain = [element]
    item_chain.extend(
        parent
        for parent in element.parents
        if isinstance(parent, Tag) and parent.name == "li"
    )
    path: list[int] = []
    for item in reversed(item_chain):
        list_parent = item.find_parent(("ul", "ol"))
        if not isinstance(list_parent, Tag):
            return ()
        siblings = tuple(list_parent.find_all("li", recursive=False))
        sibling_index = next(
            (index for index, sibling in enumerate(siblings, 1) if sibling is item),
            None,
        )
        if sibling_index is None:
            return ()
        path.append(sibling_index)
    return tuple(path)


def _code_block_title(element: Tag) -> str:
    """標準的なAntoraコードブロックからタイトルを取得する。

    Args:
        element: `pre`要素。

    Returns:
        空白を正規化したタイトル。タイトルがなければ空文字列。
    """
    container = next(
        (
            parent
            for parent in element.parents
            if isinstance(parent, Tag) and "listingblock" in _class_names(parent)
        ),
        None,
    )
    if not isinstance(container, Tag):
        return ""
    title = next(
        (
            child
            for child in container.children
            if isinstance(child, Tag) and "title" in _class_names(child)
        ),
        None,
    )
    return _normalized_structure_title(title) if isinstance(title, Tag) else ""


def _code_block_language(element: Tag) -> str:
    """コード要素から言語識別子だけを正規化して取得する。

    Args:
        element: `pre`要素。

    Returns:
        `data-lang`または`language-*` class由来の小文字言語名。
    """
    code = element.find("code")
    if not isinstance(code, Tag):
        return ""
    data_language = _attribute_value(code, "data-lang")
    if data_language:
        return data_language.strip().lower()
    for class_name in _class_names(code):
        for prefix in ("language-", "lang-"):
            if class_name.startswith(prefix) and len(class_name) > len(prefix):
                return class_name[len(prefix) :].strip().lower()
    return ""


def _table_title(table: Tag) -> str:
    """標準的な表captionから自動付与された表番号を除いたタイトルを返す。

    Args:
        table: `table`要素。

    Returns:
        空白を正規化した表タイトル。タイトルがなければ空文字列。
    """
    caption = table.find("caption", recursive=False)
    if not isinstance(caption, Tag) or "title" not in _class_names(caption):
        return ""
    title = _normalized_structure_title(caption)
    return re.sub(r"^(?:Table|表)\s+\d+\.\s*", "", title, flags=re.IGNORECASE)


def _normalized_structure_title(element: Tag) -> str:
    """構造タイトル自身の除外規則だけを迂回して可視文字列を正規化する。

    Args:
        element: コードまたは表のタイトル要素。

    Returns:
        実行用・非表示の子孫を除いた空白正規化文字列。
    """
    strings: list[str] = []
    for node in element.descendants:
        if not isinstance(node, NavigableString):
            continue
        current = node.parent
        excluded = False
        while isinstance(current, Tag):
            name = current.name.lower() if isinstance(current.name, str) else ""
            aria_hidden = (_attribute_value(current, "aria-hidden") or "").lower()
            if (
                name in EXCLUDED_VISIBLE_TEXT_TAGS
                or current.has_attr("hidden")
                or aria_hidden == "true"
            ):
                excluded = True
                break
            if current is element:
                break
            current = current.parent
        if not excluded:
            strings.append(str(node))
    return " ".join(" ".join(strings).split())


def _table_column_count(table: Tag) -> int:
    """表の意味上の列数をcolgroupまたはセル結合数から取得する。

    Args:
        table: `table`要素。

    Returns:
        1以上の列数。列を特定できない場合は1。
    """
    colgroup = table.find("colgroup", recursive=False)
    if isinstance(colgroup, Tag):
        columns = tuple(colgroup.find_all("col", recursive=False))
        if columns:
            return sum(
                _positive_integer_attribute(column, "span") for column in columns
            )

    row_widths = []
    for row in table.find_all("tr"):
        if not isinstance(row, Tag) or row.find_parent("table") is not table:
            continue
        row_widths.append(
            sum(
                _positive_integer_attribute(cell, "colspan")
                for cell in _table_cell_elements(row)
            )
        )
    return max(row_widths, default=1)


def _positive_integer_attribute(element: Tag, name: str) -> int:
    """HTML属性を1以上の整数へ正規化する。

    Args:
        element: 属性を持つ可能性があるHTML要素。
        name: `rowspan`、`colspan`、`span`のいずれか。

    Returns:
        有効な正整数。欠落または不正値の場合は1。
    """
    value = _attribute_value(element, name)
    try:
        parsed = int(value) if value is not None else 1
    except ValueError:
        return 1
    return parsed if parsed >= 1 else 1


def _is_separator_element(element: Tag) -> bool:
    """要素が本文の水平線または改ページか判定する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        脚注領域外の`hr`または標準的な改ページ指定であればTrue。
    """
    return _separator_kind(element) is not None


def _is_separator_style_candidate(element: Tag) -> bool:
    """要素が改ページCSS selectorへ該当するdivか判定する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        `page-break-after`または`break-after`をstyleへ持つdivであればTrue。
    """
    if element.name != "div":
        return False
    style = (_attribute_value(element, "style") or "").lower()
    return "page-break-after" in style or "break-after" in style


def _separator_kind(element: Tag) -> str | None:
    """区切り要素を比較用の固定種別へ変換する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        `horizontal_rule`、`page_break`、または区切りでなければNone。
    """
    if element.name == "hr":
        footnotes = element.find_parent(id="footnotes")
        return None if isinstance(footnotes, Tag) else "horizontal_rule"
    if element.name != "div":
        return None
    style = _attribute_value(element, "style") or ""
    properties = {}
    for declaration in style.split(";"):
        if ":" not in declaration:
            continue
        name, value = declaration.split(":", 1)
        properties[name.strip().lower()] = value.strip().lower()
    if (
        properties.get("page-break-after") == "always"
        or properties.get("break-after") == "page"
    ):
        return "page_break"
    return None


def _block_kind(element: Tag) -> BlockKind:
    """HTML要素をブロック種別へ変換する。

    Args:
        element: ブロック対象のHTML要素。

    Returns:
        差分計算で使うブロック種別。
    """
    name = element.name
    if _is_separator_element(element):
        return "separator"
    if _is_admonition_block(element):
        return "admonition"
    if _is_media_block(element):
        return "asset"
    if _is_reference_element(element):
        return "reference"
    if name in HEADING_LEVEL_BY_TAG:
        return "heading"
    if name == "li":
        return "list_item"
    if name == "tr":
        return "table_row"
    if name == "pre":
        return "code"
    return "paragraph"


def _heading_level(element: Tag) -> HeadingLevel | None:
    """HTML見出し要素から表示専用の見出しレベルを取得する。

    Args:
        element: ブロック対象のHTML要素。

    Returns:
        `h1`から`h6`までに対応する1から6の値。見出し以外はNone。
    """
    name = element.name
    if not isinstance(name, str):
        return None
    return HEADING_LEVEL_BY_TAG.get(name)


def _heading_anchor_id(element: Tag) -> str | None:
    """HTML見出し要素から比較用のアンカーIDを取得する。

    Args:
        element: ブロック対象のHTML要素。

    Returns:
        `h1`から`h6`までの空でない`id`属性。見出し以外または空の場合はNone。
    """
    if _heading_level(element) is None:
        return None
    value = _attribute_value(element, "id")
    return value or None


def _is_heading_self_link(reference: Tag, heading: Tag) -> bool:
    """リンクがAntoraの標準的な見出し自己リンクか判定する。

    Args:
        reference: 判定対象の`a[href]`要素。
        heading: リンクを含む可能性があるブロック要素。

    Returns:
        見出しIDと同じ参照先を持つ空の`a.anchor`であればTrue。
    """
    anchor_id = _heading_anchor_id(heading)
    return bool(
        anchor_id is not None
        and _is_reference_element(reference)
        and "anchor" in _class_names(reference)
        and _attribute_value(reference, "href") == f"#{anchor_id}"
        and not _normalized_element_text(reference)
    )


def _block_text(element: Tag) -> str:
    """HTML要素から比較用テキストを取得する。

    Args:
        element: ブロック対象のHTML要素。

    Returns:
        正規化済みの比較用テキスト。
    """
    if _is_admonition_block(element):
        return _admonition_text(element)
    if _is_media_block(element):
        return _media_text(element)
    if _is_reference_element(element):
        return _reference_text(element)
    if element.name == "pre":
        return element.get_text("\n").strip()
    if element.name == "tr":
        cells = _table_cell_elements(element)
        if cells:
            return " | ".join(
                _text_with_inline_references(cell) for cell in cells
            ).strip()
    return _text_with_inline_references(element)


def _link_neutral_text(element: Tag) -> str:
    """リンクの有無・リンク先・属性を除いた比較用テキストを取得する。

    Args:
        element: ブロックまたは表セルのHTML要素。

    Returns:
        可視本文とリンク以外の意味情報を保持した正規化文字列。
    """
    if _is_admonition_block(element):
        fragments: list[str] = []
        admonition_type = _admonition_type(element)
        if admonition_type:
            fragments.append(_summary_fragment("type", admonition_type))
        title = _admonition_title(element)
        if title:
            fragments.append(_summary_fragment("title", title))
        content = element.select_one("td.content, .content")
        if isinstance(content, Tag):
            neutral_content = _link_neutral_text(content)
            if neutral_content:
                fragments.append(_summary_fragment("content", neutral_content))
        return _join_summary("admonition", fragments)
    if _is_media_block(element) or element.name == "pre":
        return _block_text(element)
    if _is_reference_element(element):
        return _normalized_element_text(element)
    if element.name == "tr":
        return " | ".join(
            _link_neutral_text(cell) for cell in _table_cell_elements(element)
        ).strip()
    parts = [_normalized_element_text(element), *_inline_non_link_summaries(element)]
    return " ".join(part for part in parts if part).strip()


def _table_cells(element: Tag) -> tuple[str, ...]:
    """表行要素から表示用セル文字列を取得する。

    Args:
        element: `tr`要素。

    Returns:
        行に含まれる`th`または`td`のテキスト列。
    """
    return tuple(
        _text_with_inline_references(cell) for cell in _table_cell_elements(element)
    )


def _table_cell_roles(element: Tag) -> tuple[TableCellRole, ...]:
    """表行要素からセルの見出し/データ区分を取得する。

    Args:
        element: `tr`要素。

    Returns:
        `th`をheader、`td`をdataに正規化した列。
    """
    return tuple(
        "header" if cell.name == "th" else "data"
        for cell in _table_cell_elements(element)
    )


def _table_cell_elements(element: Tag) -> tuple[Tag, ...]:
    """表行要素の直接のセル要素を取得する。

    Args:
        element: `tr`要素。

    Returns:
        `tr`直下の`th`または`td`要素。
    """
    return tuple(element.find_all(["th", "td"], recursive=False))


def _is_media_block(element: Tag) -> bool:
    """画像、動画、埋め込みなどの非テキスト要素か判定する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        非テキスト要素として比較対象にする場合はTrue。
    """
    classes = _class_names(element)
    return element.name in MEDIA_TAGS or bool(
        {"imageblock", "videoblock", "audioblock"} & set(classes)
    )


def _is_reference_element(element: Tag) -> bool:
    """リンクまたは添付ファイルリンクとして比較対象にするか判定する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        `href`属性を持つ`a`要素であればTrue。
    """
    return element.name == "a" and element.has_attr("href")


def _is_admonition_block(element: Tag) -> bool:
    """admonitionブロックとして比較対象にするか判定する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        `admonitionblock`クラスを持つ場合はTrue。
    """
    return "admonitionblock" in _class_names(element)


def _text_with_inline_references(
    element: Tag,
    *,
    include_heading_self_link: bool = False,
) -> str:
    """通常テキストにリンク、インライン画像、アイコンの属性情報を付与する。

    Args:
        element: テキスト抽出対象のHTML要素。
        include_heading_self_link: 差分ID互換用に見出し自己リンクも含める場合はTrue。

    Returns:
        表示文字列と参照属性を連結した比較用テキスト。
    """
    parts = [
        _normalized_element_text(element),
        *_inline_reference_summaries(
            element,
            include_heading_self_link=include_heading_self_link,
        ),
    ]
    return " ".join(part for part in parts if part).strip()


def _inline_reference_summaries(
    element: Tag,
    *,
    include_heading_self_link: bool = False,
) -> tuple[str, ...]:
    """要素内のインライン参照要素を比較用の短い表現へ変換する。

    Args:
        element: 探索対象のHTML要素。
        include_heading_self_link: 差分ID互換用に見出し自己リンクも含める場合はTrue。

    Returns:
        `[link ...]`や`[image ...]`形式の参照情報。
    """
    summaries: list[str] = []
    for child in element.find_all(True):
        if not isinstance(child, Tag) or _is_excluded_visible_content(child, element):
            continue
        if _is_reference_element(child):
            if not include_heading_self_link and _is_heading_self_link(child, element):
                continue
            summaries.append(f"[{_reference_text(child)}]")
            continue
        if _is_media_block(child):
            if _has_matching_ancestor(child, element, _is_media_block):
                continue
            summaries.append(f"[{_media_text(child)}]")
            continue
        if _is_icon_element(child):
            if _has_matching_ancestor(child, element, _is_icon_element):
                continue
            summaries.append(f"[{_icon_text(child)}]")
    return tuple(summaries)


def _inline_non_link_summaries(element: Tag) -> tuple[str, ...]:
    """インライン画像とアイコンの既存表示サマリーを返す。

    Args:
        element: 探索対象のHTML要素。

    Returns:
        リンクサマリーを除く`[image ...]`や`[icon ...]`形式の参照情報。
    """
    summaries: list[str] = []
    for child in element.find_all(True):
        if (
            not isinstance(child, Tag)
            or _is_excluded_visible_content(child, element)
            or _is_reference_element(child)
        ):
            continue
        if _is_media_block(child):
            if _has_matching_ancestor(child, element, _is_media_block):
                continue
            summaries.append(f"[{_media_text(child)}]")
            continue
        if _is_icon_element(child):
            if _has_matching_ancestor(child, element, _is_icon_element):
                continue
            summaries.append(f"[{_icon_text(child)}]")
    return tuple(summaries)


def _image_dependencies(element: Tag) -> tuple[ImageDependency, ...]:
    """要素が所有する画像ファイル参照をDOM順に抽出する。

    Args:
        element: 本文ルートまたは差分対象ブロック要素。

    Returns:
        ファイル内容が未解決の画像依存一覧。
    """
    nodes: list[Tag] = [element]
    nodes.extend(
        node
        for node in element.find_all(("img", "source", "video", "svg", "image"))
        if isinstance(node, Tag) and not _is_excluded_visible_content(node, element)
    )
    dependencies: list[ImageDependency] = []

    def append(source: str | None, attribute: str) -> None:
        """空でない参照値を出現順付きで追加する。"""
        if source is None or not source.strip():
            return
        dependencies.append(
            ImageDependency(
                source=source.strip(),
                attribute=attribute,
                ordinal=len(dependencies) + 1,
            )
        )

    for node in nodes:
        if node.name == "img":
            append(_attribute_value(node, "src"), "src")
            for source in _srcset_sources(_attribute_value(node, "srcset") or ""):
                append(source, "srcset")
            continue
        if node.name == "source" and _has_named_ancestor(node, element, "picture"):
            append(_attribute_value(node, "src"), "source:src")
            for source in _srcset_sources(_attribute_value(node, "srcset") or ""):
                append(source, "source:srcset")
            continue
        if node.name == "video":
            append(_attribute_value(node, "poster"), "poster")
            continue
        if node.name == "svg":
            append(_attribute_value(node, "src"), "src")
            continue
        if node.name == "image":
            append(
                _attribute_value(node, "href") or _attribute_value(node, "xlink:href"),
                "svg:href",
            )
    return tuple(dependencies)


def _srcset_sources(value: str) -> tuple[str, ...]:
    """srcset属性からURL候補を出現順に取り出す。

    Args:
        value: HTMLのsrcset属性値。

    Returns:
        幅・密度descriptorを除いたURL候補。
    """
    sources: list[str] = []
    index = 0
    length = len(value)
    while index < length:
        while index < length and (value[index].isspace() or value[index] == ","):
            index += 1
        if index >= length:
            break

        start = index
        is_data_url = value[start : start + 5].lower() == "data:"
        while index < length and not value[index].isspace():
            if value[index] == "," and not is_data_url:
                break
            index += 1
        source = value[start:index].strip().rstrip(",")
        if source:
            sources.append(source)

        while index < length and value[index] != ",":
            index += 1
        if index < length:
            index += 1
    return tuple(sources)


def _has_named_ancestor(element: Tag, boundary: Tag, name: str) -> bool:
    """指定した境界内に特定タグ名の祖先があるか判定する。

    Args:
        element: 判定対象のHTML要素。
        boundary: 探索を止める親要素。
        name: 探すタグ名。

    Returns:
        境界を含む祖先にタグがあればTrue。
    """
    parent: Tag | None = element.parent if isinstance(element.parent, Tag) else None
    while parent is not None:
        if parent.name == name:
            return True
        if parent is boundary:
            return False
        parent = parent.parent if isinstance(parent.parent, Tag) else None
    return False


def _has_matching_ancestor(
    element: Tag,
    boundary: Tag,
    predicate: Callable[[Tag], bool],
) -> bool:
    """境界要素までの親に条件へ合う要素があるか判定する。

    Args:
        element: 判定対象のHTML要素。
        boundary: 探索を止める親要素。
        predicate: 親要素へ適用する判定関数。

    Returns:
        条件へ合う親要素があればTrue。
    """
    parent = element.parent
    while isinstance(parent, Tag) and parent is not boundary:
        if predicate(parent):
            return True
        parent = parent.parent
    return False


def _reference_text(element: Tag) -> str:
    """リンクまたは添付ファイルリンクを比較用テキストへ変換する。

    Args:
        element: `a`要素。

    Returns:
        リンク種別、表示テキスト、比較対象属性を含む文字列。
    """
    label = "attachment" if _is_attachment_reference(element) else "link"
    fragments: list[str] = []
    text = _normalized_element_text(element)
    if text:
        fragments.append(_summary_fragment("text", text))
    fragments.extend(_attribute_fragments(element, REFERENCE_ATTRIBUTES))
    return _join_summary(label, fragments)


def _is_attachment_reference(element: Tag) -> bool:
    """リンクを添付ファイルリンクとして扱うか判定する。

    Args:
        element: `a`要素。

    Returns:
        download属性、attachmentクラス、または`_attachments/`参照があればTrue。
    """
    href = _attribute_value(element, "href") or ""
    classes = _class_names(element)
    return (
        element.has_attr("download")
        or "attachment" in classes
        or "_attachments/" in href
    )


def _media_text(element: Tag) -> str:
    """画像、動画、埋め込み要素を比較用テキストへ変換する。

    Args:
        element: 非テキスト要素またはAntoraのメディアブロック要素。

    Returns:
        要素種別、比較対象属性、キャプションを含む文字列。
    """
    fragments: list[str] = []
    semantic_class = _semantic_media_class(element)
    if semantic_class:
        fragments.append(_summary_fragment("class", semantic_class))
    fragments.extend(_attribute_fragments(element, MEDIA_ATTRIBUTES))
    fragments.extend(_nested_media_summaries(element))
    caption = _caption_text(element)
    if caption:
        fragments.append(_summary_fragment("caption", caption))
    fallback_text = _normalized_element_text(element)
    if fallback_text and not caption:
        fragments.append(_summary_fragment("text", fallback_text))
    return _join_summary(_media_label(element), fragments)


def _nested_media_summaries(element: Tag) -> tuple[str, ...]:
    """メディアブロック内の実体要素や`source`要素を短く表現する。

    Args:
        element: 探索対象の非テキスト要素。

    Returns:
        子要素の属性情報を表す文字列列。
    """
    summaries: list[str] = []
    for child in element.find_all((*MEDIA_TAGS, "source")):
        if not isinstance(child, Tag):
            continue
        if child.name == "source":
            summaries.append(
                _join_summary("source", _attribute_fragments(child, SOURCE_ATTRIBUTES))
            )
            continue
        if _has_matching_ancestor(child, element, _is_media_block):
            continue
        summaries.append(_media_node_text(child))
    return tuple(summary for summary in summaries if summary)


def _media_node_text(element: Tag) -> str:
    """メディアブロック内の子要素をタグ名ベースで表現する。

    Args:
        element: メディアブロック内の非テキスト要素。

    Returns:
        タグ名、属性、子`source`情報、テキストを含む文字列。
    """
    fragments: list[str] = []
    fragments.extend(_attribute_fragments(element, MEDIA_ATTRIBUTES))
    fragments.extend(_nested_media_summaries(element))
    caption = _caption_text(element)
    if caption:
        fragments.append(_summary_fragment("caption", caption))
    fallback_text = _normalized_element_text(element)
    if fallback_text and not caption:
        fragments.append(_summary_fragment("text", fallback_text))
    return _join_summary(str(element.name or "media"), fragments)


def _media_label(element: Tag) -> AssetKind:
    """メディア要素の表示用ラベルを決める。

    Args:
        element: 非テキスト要素またはAntoraのメディアブロック要素。

    Returns:
        `image`、`video`、`audio`、`embed`、`asset`のいずれか。
    """
    classes = set(_class_names(element))
    if element.name == "figure":
        primary = _primary_media_element(element)
        if primary is not None and primary is not element:
            return _media_label(primary)
    if "imageblock" in classes or element.name in {"picture", "img", "svg"}:
        return "image"
    if "videoblock" in classes or element.name == "video":
        return "video"
    if "audioblock" in classes or element.name == "audio":
        return "audio"
    if element.name in {"iframe", "embed", "object"}:
        return "embed"
    return "asset"


def _media_src(element: Tag) -> str | None:
    """メディア要素の主参照先を取得する。

    Args:
        element: 非テキスト要素またはAntoraのメディアブロック要素。

    Returns:
        主参照先。存在しない場合はNone。
    """
    primary = _primary_media_element(element)
    if primary is None:
        return None
    if primary.name == "object":
        return _attribute_value(primary, "data")
    if primary.name == "svg":
        return _attribute_value(primary, "src")
    return _attribute_value(primary, "src")


def _media_attribute(element: Tag, attribute: str) -> str | None:
    """メディア要素の主要素またはブロックから属性値を取得する。

    Args:
        element: 非テキスト要素またはAntoraのメディアブロック要素。
        attribute: 取得する属性名。

    Returns:
        属性値。存在しない場合はNone。
    """
    primary = _primary_media_element(element)
    if primary is not None:
        primary_value = _attribute_value(primary, attribute)
        if primary_value is not None:
            return primary_value
    return _attribute_value(element, attribute)


def _primary_media_element(element: Tag) -> Tag | None:
    """メディアブロック内で表示や参照解決の基準にする要素を取得する。

    Args:
        element: 非テキスト要素またはAntoraのメディアブロック要素。

    Returns:
        主メディア要素。見つからない場合はNone。
    """
    if element.name in {"img", "svg", "video", "audio", "iframe", "embed", "object"}:
        return element
    primary = element.find(
        ["img", "svg", "video", "audio", "iframe", "embed", "object"]
    )
    if isinstance(primary, Tag):
        return primary
    return None


def _semantic_media_class(element: Tag) -> str:
    """比較に使うメディア系の意味クラスを抽出する。

    Args:
        element: 非テキスト要素またはAntoraのメディアブロック要素。

    Returns:
        比較対象にする意味クラス。存在しない場合は空文字。
    """
    classes = _class_names(element)
    semantic_classes = [
        name for name in classes if name in {"imageblock", "videoblock", "audioblock"}
    ]
    return " ".join(semantic_classes)


def _caption_text(element: Tag) -> str:
    """図表やメディアブロックのキャプションを抽出する。

    Args:
        element: キャプションを持つ可能性がある要素。

    Returns:
        正規化済みキャプション。存在しない場合は空文字。
    """
    caption = element.select_one("figcaption, .title")
    if isinstance(caption, Tag):
        return _text_with_inline_references(caption)
    return ""


def _admonition_text(element: Tag) -> str:
    """admonitionブロックを比較用テキストへ変換する。

    Args:
        element: `admonitionblock`クラスを持つ要素。

    Returns:
        種別、アイコンタイトル、本文を含む文字列。
    """
    fragments: list[str] = []
    admonition_type = _admonition_type(element)
    if admonition_type:
        fragments.append(_summary_fragment("type", admonition_type))
    title = _admonition_title(element)
    if title:
        fragments.append(_summary_fragment("title", title))
    content = _admonition_content(element)
    if content:
        fragments.append(_summary_fragment("content", content))
    return _join_summary("admonition", fragments)


def _admonition_type(element: Tag) -> str:
    """admonition種別をクラス名から抽出する。

    Args:
        element: `admonitionblock`クラスを持つ要素。

    Returns:
        `note`や`warning`などの種別。存在しない場合は空文字。
    """
    for class_name in _class_names(element):
        if class_name != "admonitionblock":
            return class_name
    return ""


def _admonition_title(element: Tag) -> str:
    """admonitionのアイコンタイトルを抽出する。

    Args:
        element: `admonitionblock`クラスを持つ要素。

    Returns:
        アイコンタイトル。存在しない場合は空文字。
    """
    title = element.select_one(".icon .title")
    if isinstance(title, Tag):
        return _normalized_element_text(title)
    return ""


def _admonition_content(element: Tag) -> str:
    """admonition本文を抽出する。

    Args:
        element: `admonitionblock`クラスを持つ要素。

    Returns:
        正規化済み本文。存在しない場合は空文字。
    """
    content = element.select_one("td.content, .content")
    if isinstance(content, Tag):
        return _text_with_inline_references(content)
    return ""


def _is_icon_element(element: Tag) -> bool:
    """インラインアイコンとして比較対象にするか判定する。

    Args:
        element: 判定対象のHTML要素。

    Returns:
        icon系クラスを持つ要素であればTrue。
    """
    classes = _class_names(element)
    return "icon" in classes or any(
        class_name.startswith("fa") or "icon" in class_name for class_name in classes
    )


def _icon_text(element: Tag) -> str:
    """インラインアイコンを比較用テキストへ変換する。

    Args:
        element: icon系クラスを持つ要素。

    Returns:
        クラス、タイトル、アクセシブル名を含む文字列。
    """
    fragments: list[str] = []
    icon_nodes = (
        element,
        *(
            child
            for child in element.find_all(True)
            if isinstance(child, Tag) and _is_icon_element(child)
        ),
    )
    for index, icon_node in enumerate(icon_nodes):
        prefix = "" if index == 0 else f"child{index}_"
        classes = _class_names(icon_node)
        if classes:
            fragments.append(_summary_fragment(f"{prefix}class", " ".join(classes)))
        for attribute in ICON_ATTRIBUTES:
            value = _attribute_value(icon_node, attribute)
            if value is not None:
                fragments.append(_summary_fragment(f"{prefix}{attribute}", value))
    text = _normalized_element_text(element)
    if text:
        fragments.append(_summary_fragment("text", text))
    return _join_summary("icon", fragments)


def _attribute_fragments(element: Tag, attributes: Iterable[str]) -> tuple[str, ...]:
    """指定属性を`key="value"`形式の比較用断片へ変換する。

    Args:
        element: 属性を取得するHTML要素。
        attributes: 比較対象の属性名列。

    Returns:
        存在する属性だけを正規化した文字列列。
    """
    fragments: list[str] = []
    for attribute in attributes:
        if not element.has_attr(attribute):
            continue
        value = _attribute_value(element, attribute)
        fragments.append(_summary_fragment(attribute, value or ""))
    return tuple(fragments)


def _attribute_value(element: Tag, attribute: str) -> str | None:
    """HTML属性値を比較しやすい文字列へ正規化する。

    Args:
        element: 属性を取得するHTML要素。
        attribute: 属性名。

    Returns:
        属性値。属性が存在しない場合はNone。
    """
    if not element.has_attr(attribute):
        return None
    value = element.attrs.get(attribute)
    if isinstance(value, list):
        return " ".join(str(item) for item in value)
    if value is True:
        return attribute
    return str(value)


def _class_names(element: Tag) -> tuple[str, ...]:
    """HTML要素のclass属性を文字列列として取得する。

    Args:
        element: class属性を取得するHTML要素。

    Returns:
        class名の列。class属性がない場合は空タプル。
    """
    value = element.attrs.get("class")
    if isinstance(value, list):
        return tuple(str(item) for item in value)
    if isinstance(value, str):
        return tuple(value.split())
    return ()


def _is_excluded_visible_content(
    node: Tag | NavigableString,
    boundary: Tag,
) -> bool:
    """ノードが非表示、実行用、または構造タイトル配下か判定する。

    Args:
        node: 判定対象の要素または文字列ノード。
        boundary: 祖先探索を止める本文またはブロック要素。

    Returns:
        実行用タグ、非表示内容、専用抽出する構造タイトル配下、または親
        リスト項目から除外する子リスト配下であればTrue。
    """
    current: Tag | None = node if isinstance(node, Tag) else node.parent
    while isinstance(current, Tag):
        name = current.name.lower() if isinstance(current.name, str) else ""
        aria_hidden = (_attribute_value(current, "aria-hidden") or "").lower()
        parent = current.parent if isinstance(current.parent, Tag) else None
        parent_classes = set(_class_names(parent)) if parent is not None else set()
        structural_title = "title" in _class_names(current) and bool(
            {"listingblock", "tableblock"} & parent_classes
        )
        nested_list_content = (
            boundary.name == "li" and current is not boundary and name in {"ul", "ol"}
        )
        if (
            name in EXCLUDED_VISIBLE_TEXT_TAGS
            or current.has_attr("hidden")
            or aria_hidden == "true"
            or structural_title
            or nested_list_content
        ):
            return True
        if current is boundary:
            break
        current = current.parent
    return False


def _normalized_element_text(element: Tag) -> str:
    """要素の表示テキストを空白正規化して取得する。

    Args:
        element: テキストを取得するHTML要素。

    Returns:
        正規化済みテキスト。
    """
    strings = (
        _checkbox_text(node) if isinstance(node, Tag) else str(node)
        for node in element.descendants
        if isinstance(node, (NavigableString, Tag))
        and not _is_excluded_visible_content(node, element)
    )
    return _normalize_summary_value(" ".join(strings))


def _checkbox_text(element: Tag) -> str:
    """HTML checkboxの状態だけを安全な本文記号へ正規化する。

    Args:
        element: チェックボックスか判定するHTML要素。

    Returns:
        checkboxは[x]または[ ]、それ以外は空文字列。
    """
    if element.name != "input" or str(element.get("type", "")).lower() != "checkbox":
        return ""
    return "[x]" if element.has_attr("checked") else "[ ]"


def _summary_fragment(name: str, value: str) -> str:
    """比較用の属性断片を組み立てる。

    Args:
        name: 属性または項目名。
        value: 属性または項目値。

    Returns:
        `name="value"`形式の文字列。
    """
    return f'{name}="{_normalize_summary_value(value)}"'


def _join_summary(label: str, fragments: Iterable[str]) -> str:
    """ラベルと属性断片を1つの比較用文字列へ連結する。

    Args:
        label: 要素種別を表すラベル。
        fragments: 属性断片の列。

    Returns:
        空断片を除外して連結した文字列。
    """
    return " ".join((label, *(fragment for fragment in fragments if fragment))).strip()


def _normalize_summary_value(value: str) -> str:
    """比較用サマリー値の空白と引用符を正規化する。

    Args:
        value: 正規化する文字列。

    Returns:
        改行や連続空白を単一空白にし、二重引用符をエスケープした文字列。
    """
    return " ".join(value.split()).replace("\\", "\\\\").replace('"', '\\"')
