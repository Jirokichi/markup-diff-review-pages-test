"""AsciiDocとMarkdownの形式判定、HTML名、変換器選択を集約する。"""

from pathlib import Path, PurePath

from markup_diff_review.asciidoctor_runtime import ConversionResult, convert_asciidoc
from markup_diff_review.markdown_renderer import convert_markdown

DOCUMENT_SUFFIXES = frozenset((".adoc", ".md", ".markdown"))


def document_html_path(source_path: PurePath) -> Path:
    """既存AsciiDoc識別を保ち、Markdownの同名出力を分離する。

    Args:
        source_path: 対応文書の絶対または相対パス。

    Returns:
        AsciiDocは拡張子置換、Markdownは拡張子保持のHTMLパス。
    """
    path = Path(source_path)
    return (
        path.with_suffix(".html")
        if path.suffix.lower() == ".adoc"
        else path.with_name(path.name + ".html")
    )


def convert_document(
    source_file: Path, *, base_dir: Path, output_file: Path
) -> ConversionResult:
    """入力形式に適したローカル変換器で比較用HTMLを生成する。

    Args:
        source_file: スナップショット内の文書ファイル。
        base_dir: 入出力を許可するスナップショットルート。
        output_file: スナップショット内のHTML出力先。
    """
    converter = (
        convert_asciidoc if source_file.suffix.lower() == ".adoc" else convert_markdown
    )
    return converter(source_file, base_dir=base_dir, output_file=output_file)
