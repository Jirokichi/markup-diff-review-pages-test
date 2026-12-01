"""Markdownを外部取得・コード実行なしで比較用standalone HTMLへ変換する。"""

from __future__ import annotations

from html import escape
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

from markup_diff_review.asciidoctor_runtime import (
    AsciidoctorRuntimeError,
    ConversionResult,
    _require_within,
)
from markup_diff_review.comparison_job import current_job_context

MARKDOWN_SUFFIXES = frozenset((".md", ".markdown"))
STYLESHEET = """
body { font-family: sans-serif; margin: 2rem; line-height: 1.6; }
article { max-width: 72rem; margin: auto; overflow-wrap: anywhere; }
pre { overflow-x: auto; padding: 1rem; background: #f4f4f4; }
table { border-collapse: collapse; } th, td { border: 1px solid #aaa; padding: .5rem; }
img { max-width: 100%; } blockquote { border-left: 3px solid #aaa; padding-left: 1rem; }
.stemblock { white-space: pre-wrap; font-family: monospace; }
"""


def convert_markdown(
    source_file: Path, *, base_dir: Path, output_file: Path
) -> ConversionResult:
    """CommonMarkと指定拡張をHTMLへ変換し、共通の変換結果を返す。

    Args:
        source_file: .mdまたは.markdownのスナップショット内ファイル。
        base_dir: 入出力パスを許可するスナップショットルート。
        output_file: 元拡張子を保持したHTML出力先。

    Raises:
        AsciidoctorRuntimeError: 入出力検証、読み取り、変換、書き出し失敗。
    """
    job_context = current_job_context()
    if job_context is not None:
        job_context.raise_if_cancelled()
    try:
        base = base_dir.resolve(strict=True)
        source = source_file.resolve(strict=True)
        output = output_file.resolve(strict=False)
        _require_within(base, source, "Markdown入力")
        _require_within(base, output, "HTML出力")
        if source.suffix.lower() not in MARKDOWN_SUFFIXES:
            raise AsciidoctorRuntimeError(
                "変換対象は.mdまたは.markdownファイルとする。"
            )
        # raw HTMLは文字列として表示し、図や数式のコードを実行しない。
        parser = (
            MarkdownIt("commonmark", {"html": False})
            .enable(("table", "strikethrough"))
            .use(tasklists_plugin)
            .use(footnote_plugin)
            .use(dollarmath_plugin, allow_labels=False)
        )
        body = BeautifulSoup(
            parser.render(source.read_text(encoding="utf-8-sig")), "html.parser"
        )
        _prepare_references(body)
        for formula in body.select("div.math.block"):
            # 既存の数式ソース抽出契約へ接続する。
            formula["class"] = "stemblock"
        footnotes = body.select_one("section.footnotes")
        if footnotes is not None:
            footnotes["id"] = "footnotes"
            separator = body.select_one("hr.footnotes-sep")
            if separator is not None:
                footnotes.insert(0, separator.extract())
        _prepare_heading_ids(body)
        heading = body.find(re.compile(r"^h[1-6]$"))
        title = (
            heading.get_text(" ", strip=True) if heading is not None else source.name
        )
        html = (
            '<!doctype html><html lang="ja"><head><meta charset="utf-8">'
            f"<title>{escape(title)}</title><style>{STYLESHEET}</style></head>"
            f'<body><article class="doc">{body}</article></body></html>'
        )
        if job_context is not None:
            job_context.raise_if_cancelled()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(html, encoding="utf-8")
    except (OSError, UnicodeError, ValueError) as exc:
        # 一時パスや文書本文を含む例外メッセージを画面へ渡さない。
        raise AsciidoctorRuntimeError(
            "Markdownの読み取り・変換・書き出しに失敗した。"
        ) from exc
    return ConversionResult(output_file=output)


def _prepare_references(body: BeautifulSoup) -> None:
    """相対Markdownリンクを拡張子保持HTML名へ変換する。

    Args:
        body: ローカル変換した本文DOM。画像や外部URLは取得しない。
    """
    for anchor in body.select("a[href]"):
        href = str(anchor["href"])
        parts = urlsplit(href)
        if parts.scheme or parts.netloc or parts.path.startswith("/"):
            continue
        if Path(unquote(parts.path)).suffix.lower() in MARKDOWN_SUFFIXES:
            anchor["href"] = urlunsplit(parts._replace(path=parts.path + ".html"))


def _prepare_heading_ids(body: BeautifulSoup) -> None:
    """文書内で衝突しない見出しIDを安定した本文順で生成する。

    Args:
        body: 見出しIDを追加する本文DOM。
    """
    used_ids = {str(element["id"]) for element in body.select("[id]")}
    for heading in body.find_all(re.compile(r"^h[1-6]$")):
        slug = re.sub(r"[^\w\s-]", "", heading.get_text(" ", strip=True).lower())
        slug = re.sub(r"\s+", "-", slug).strip("-") or "section"
        identifier = slug
        index = 1
        while identifier in used_ids:
            identifier = f"{slug}-{index}"
            index += 1
        heading["id"] = identifier
        used_ids.add(identifier)
