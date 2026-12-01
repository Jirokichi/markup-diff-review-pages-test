"""見出し先頭の章・節番号を表示から独立した比較情報へ変換する。"""

from __future__ import annotations

from dataclasses import replace
import re

from markup_diff_review.models import ContentBlock

# 単階層には末尾ドットを必須にし、年や数字だけの見出しを番号として扱わない。
_NUMBER_PREFIX = re.compile(r"^(?P<number>[0-9]+(?:\.[0-9]+)+\.?|[0-9]+\.)\s+(?=\S)")


def heading_number_prefix(text: str) -> str | None:
    """空白と空でない本文が続く先頭の章・節番号を取得する。

    Args:
        text: 正規化した見出しの可視本文。

    Returns:
        対象形式に一致する番号。対象外ではNone。
    """
    match = _NUMBER_PREFIX.match(text)
    return match.group("number") if match is not None else None


def heading_number_neutral_text(block: ContentBlock, text: str) -> str:
    """抽出済み番号に一致する先頭部分だけを指定文字列から除く。

    Args:
        block: 対象番号を保持する抽出済み見出し。
        text: 正規本文、リンク中立本文、または表示本文。

    Returns:
        番号と区切り空白を除いた文字列。対象外では元の文字列。
    """
    if block.heading_number is None:
        return text
    match = _NUMBER_PREFIX.match(text)
    if match is None or match.group("number") != block.heading_number:
        return text
    return text[match.end() :]


def without_heading_number(block: ContentBlock) -> ContentBlock:
    """番号なし比較情報を適用した一時ブロックを作る。

    Args:
        block: 番号なし比較情報を保持する本文ブロック。

    Returns:
        比較用本文とインライン列だけを置き換え、表示値を保持したブロック。
    """
    if block.number_neutral_text is None:
        return block
    return replace(
        block,
        text=block.number_neutral_text,
        link_neutral_text=block.number_link_neutral_text,
        inline_comparison_segments=(
            block.number_neutral_inline_segments
            if block.number_neutral_inline_segments is not None
            else block.inline_comparison_segments
        ),
    )
