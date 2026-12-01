"""Markdownの変換・Git比較・既存AsciiDocとの共通契約を検証する。"""

from pathlib import Path
import subprocess
from typing import Any

from bs4 import BeautifulSoup
import pytest
import typer
from typer.testing import CliRunner

from markup_diff_review import cli as cli_module
from markup_diff_review import git_revision_comparison as revision_module
from markup_diff_review.asciidoctor_runtime import AsciidoctorRuntimeError
from markup_diff_review.build_exe import build_pyinstaller_args
from markup_diff_review.comparison_session import ComparisonSessionStore
from markup_diff_review.differ import diff_blocks
from markup_diff_review.document_conversion import convert_document
from markup_diff_review.extractor import extract_blocks
from markup_diff_review.git_comparison import prepare_git_comparison
from markup_diff_review.git_revision_comparison import prepare_git_revision_comparison
from markup_diff_review.review_package_original import package_original_html
from markup_diff_review.server import _blocks_from_path


@pytest.mark.scenario("ADR-SC-046")
def test_adr_sc_046_converts_markdown_and_detects_semantics(tmp_path: Path) -> None:
    """ADR-SC-046: 拡張構文と共通のチェック状態・取り消し線差分を検出する。

    Args:
        tmp_path: 文書と生成HTMLの一時配置先。
    """
    source = tmp_path / "guide.md"
    original = (
        "# Guide\n\n- [ ] 作業\n\n通常文\n\n"
        "|列|値|\n|---|---|\n|項目|old|\n\n"
        "本文[^note]\n\n[^note]: old footnote\n\n"
        "$x=1$\n\n$$\ny=1\n$$\n\n"
        "```mermaid\ngraph LR; A-->B\n```\n\n"
        "<script>alert('escaped')</script>\n"
    )
    source.write_text(original, encoding="utf-8")
    before = tmp_path / "before.html"
    convert_document(source, base_dir=tmp_path, output_file=before)
    source.write_text(
        original.replace("[ ]", "[x]")
        .replace("通常文", "~~通常文~~")
        .replace("old", "new")
        .replace("x=1", "x=2")
        .replace("y=1", "y=2")
        .replace("A-->B", "A-->C"),
        encoding="utf-8",
    )
    after = tmp_path / "after.html"
    convert_document(source, base_dir=tmp_path, output_file=after)
    old_blocks = extract_blocks(before.read_text(encoding="utf-8"))
    new_blocks = extract_blocks(after.read_text(encoding="utf-8"))
    changes = diff_blocks("guide.md.html", old_blocks, new_blocks)
    new_text = [block.text for change in changes for block in change.new_blocks]
    assert any("[x] 作業" in text for text in new_text)
    assert any("new footnote" in text for text in new_text)
    assert any("y=2" in text for text in new_text)
    assert any("x=2" in text for text in new_text)
    assert any("A-->C" in text for text in new_text)
    assert any(change.new_blocks[0].kind == "table_row" for change in changes)
    strike = next(block for block in new_blocks if block.text == "通常文")
    assert any(
        s.kind == "strikethrough_start" for s in strike.inline_comparison_segments
    )
    rendered = BeautifulSoup(after.read_text(encoding="utf-8"), "html.parser")
    assert rendered.select_one("script") is None
    assert "<script>" in rendered.get_text()
    # 同じ契約を生成済みHTMLとAsciiDocのinteractive checklistへ適用する。
    old = extract_blocks('<body><ul><li><input type="checkbox">作業</li></ul></body>')
    new = extract_blocks(
        '<body><ul><li><input type="checkbox" checked>作業</li></ul></body>'
    )
    assert diff_blocks("checklist.html", old, new)
    assert new[0].display_text == "[x] 作業"
    packaged = package_original_html(
        after.read_text(encoding="utf-8"),
        site_root=tmp_path,
        page_path="after.html",
        files={},
    )
    offline = BeautifulSoup(packaged, "html.parser")
    assert offline.select_one("input, script") is None
    mark = offline.select_one('.adr-static-checkbox[aria-label="完了"]')
    assert mark is not None and mark.get_text() == "[x]"
    # チェック状態がない既存本文の抽出・比較キーは維持する。
    plain = extract_blocks("<body><p>通常の <strong>本文</strong> である。</p></body>")
    assert plain[0].text == "通常の 本文 である。"


@pytest.mark.scenario("ADR-SC-046")
def test_adr_sc_046_validates_paths_and_preserves_references(tmp_path: Path) -> None:
    """ADR-SC-046: 参照・見出しID・空文書と安全な入出力パスを確認する。

    Args:
        tmp_path: スナップショット内外のテスト配置先。
    """
    root = tmp_path / "snapshot"
    root.mkdir()
    source = root / "guide.markdown"
    source.write_text(
        "# 同じ見出し\n\n# 同じ見出し\n\n"
        "[next](next%20page.md?view=1#anchor)\n\n"
        "[remote](https://example.com/guide.md)\n\n"
        "![図](images/diagram.svg)\n",
        encoding="utf-8-sig",
    )
    output = root / "guide.markdown.html"
    convert_document(source, base_dir=root, output_file=output)
    soup = BeautifulSoup(output.read_text(encoding="utf-8"), "html.parser")
    assert [heading["id"] for heading in soup.select("h1")] == [
        "同じ見出し",
        "同じ見出し-1",
    ]
    next_link = soup.find("a", string="next")
    remote_link = soup.find("a", string="remote")
    image = soup.find("img")
    assert next_link is not None and remote_link is not None and image is not None
    assert next_link["href"] == "next%20page.md.html?view=1#anchor"
    assert remote_link["href"] == "https://example.com/guide.md"
    assert image["src"] == "images/diagram.svg"
    with pytest.raises(AsciidoctorRuntimeError, match="領域の外部"):
        convert_document(source, base_dir=root, output_file=tmp_path / "escaped.html")
    outside = tmp_path / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    with pytest.raises(AsciidoctorRuntimeError, match="領域の外部"):
        convert_document(outside, base_dir=root, output_file=output)
    source.write_text("", encoding="utf-8")
    convert_document(source, base_dir=root, output_file=output)
    assert extract_blocks(output.read_text(encoding="utf-8")) == ()
    args = build_pyinstaller_args(Path(__file__).parents[2])
    assert {
        args[i + 1] for i, arg in enumerate(args) if arg == "--collect-submodules"
    } >= {"markdown_it", "mdit_py_plugins"}


@pytest.mark.scenario("ADR-SC-046")
def test_adr_sc_046_compares_head_and_mixed_revisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-SC-046: 混在文書の追加・変更・削除とHEAD対作業内容を比較する。

    Args:
        tmp_path: Gitリポジトリ配置先。
        monkeypatch: Markdown単独比較でNode診断を禁止する差し替え。
    """
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.name", "Markdown Test")
    _git(tmp_path, "config", "user.email", "markdown@example.com")
    for name in ("guide.adoc", "guide.md", "guide.markdown", "removed.md"):
        (tmp_path / name).write_text("Old paragraph.\n", encoding="utf-8")
    image_markup = "\n![Diagram](diagram.svg)\n"
    (tmp_path / "guide.md").write_text(
        "Old paragraph.\n" + image_markup, encoding="utf-8"
    )
    image = tmp_path / "diagram.svg"
    image.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><text>Old</text></svg>',
        encoding="utf-8",
    )
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "before")
    before = _git(tmp_path, "rev-parse", "HEAD")
    for name in ("guide.adoc", "guide.md", "guide.markdown"):
        (tmp_path / name).write_text("New paragraph.\n", encoding="utf-8")
    (tmp_path / "guide.md").write_text(
        "New paragraph.\n" + image_markup, encoding="utf-8"
    )
    (tmp_path / "removed.md").unlink()
    (tmp_path / "added.md").write_text("Added paragraph.\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "after")
    after = _git(tmp_path, "rev-parse", "HEAD")
    store = ComparisonSessionStore()
    try:
        session = prepare_git_revision_comparison(tmp_path, before, after, store)
        assert set(session.relative_html_paths) == {
            "guide.html",
            "guide.md.html",
            "guide.markdown.html",
            "removed.md.html",
            "added.md.html",
        }
        assert not (session.snapshot.current_root / "removed.md.html").exists()
        assert not (session.snapshot.head_root / "added.md.html").exists()
        assert all(report.status == "success" for report in session.conversion_reports)
        source = tmp_path / "guide.md"
        source.write_text("Working paragraph.\n" + image_markup, encoding="utf-8")
        image.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg"><text>New</text></svg>',
            encoding="utf-8",
        )
        single = prepare_git_comparison(source, store)
        assert single.relative_html_path == "guide.md.html"
        assert (
            "New paragraph."
            in (single.snapshot.head_root / single.relative_html_path).read_text()
        )
        assert (
            "Working paragraph."
            in (single.snapshot.current_root / single.relative_html_path).read_text()
        )
        # 文書の相対画像を各Gitスナップショットから解決し、内容差分を検出する。
        image_hashes = []
        for root in (single.snapshot.head_root, single.snapshot.current_root):
            blocks = _blocks_from_path(
                root / single.relative_html_path,
                site_root=root,
                page_path=single.relative_html_path,
            )
            dependency = next(
                dependency
                for block in blocks
                for dependency in block.image_dependencies
                if dependency.source == "diagram.svg"
            )
            assert dependency.binary_sha256 is not None
            image_hashes.append(dependency.binary_sha256)
        assert image_hashes[0] != image_hashes[1]
        _git(tmp_path, "add", ".")
        _git(tmp_path, "commit", "-m", "markdown only")

        def forbid_node(**_kwargs: Any) -> None:
            """Markdown単独比較でNode.jsが呼ばれた場合に失敗させる。

            Args:
                _kwargs: ランタイム診断引数。
            """
            pytest.fail("Markdownだけの比較でNode.js診断を呼んだ")

        monkeypatch.setattr(revision_module, "inspect_runtime", forbid_node)
        markdown_only = prepare_git_revision_comparison(tmp_path, after, "HEAD", store)
        assert markdown_only.relative_html_paths == ("guide.md.html",)
    finally:
        store.close()


@pytest.mark.scenario("ADR-SC-046")
@pytest.mark.parametrize("option", ["--document-file", "--adoc-file"])
def test_adr_sc_046_cli_accepts_document_file_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    """ADR-SC-046: 新しい文書入力と旧CLI aliasでMarkdownを指定できる。

    Args:
        tmp_path: Markdown入力配置先。
        monkeypatch: Webサービス起動引数の記録用差し替え。
        option: 新旧のCLIオプション。
    """
    calls: list[dict[str, Any]] = []

    def record_server(**kwargs: Any) -> None:
        """サーバー起動引数を記録する。

        Args:
            kwargs: CLIから渡された引数。
        """
        calls.append(kwargs)

    monkeypatch.setattr(cli_module, "run_server", record_server)
    app = typer.Typer(add_completion=False)
    app.command()(cli_module.main)
    source = tmp_path / "guide.md"
    source.write_text("# Guide\n", encoding="utf-8")
    result = CliRunner().invoke(app, [option, str(source)])
    assert result.exit_code == 0, result.output
    assert calls[0]["adoc_file"] == source


def _git(repository: Path, *arguments: str) -> str:
    """外部接続なしのテストGit操作を実行する。

    Args:
        repository: テストリポジトリのルート。
        arguments: Gitに渡す引数列。
    """
    result = subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()
