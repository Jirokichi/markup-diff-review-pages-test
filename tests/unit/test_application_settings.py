"""設定ページ、形式選定とサーバー側入力検証を確認する。"""

from pathlib import Path
import subprocess
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
import pytest

from markup_diff_review.git_capability import GitCapability
from markup_diff_review.git_revision_comparison import (
    changed_asciidoc_files,
    prepare_git_revision_comparison,
)
from markup_diff_review.comparison_session import ComparisonSessionStore
from markup_diff_review.settings_repository import ApplicationSettings
from markup_diff_review.server import create_app
from test_server import _asgi_request

SETTINGS_FORM = {
    "detect_heading_number_changes": "off",
    "detect_heading_anchor_id_changes": "off",
    "detect_link_attribute_changes": "on",
    "enable_asciidoc": "on",
    "enable_markdown": "on",
    "return_to": "/?restore_only=1",
}


@pytest.mark.scenario("ADR-SC-051")
def test_adr_sc_051_settings_page_and_format_validation(tmp_path: Path) -> None:
    """ADR-SC-051: 設定を比較前に保存し、無効形式の直接要求を拒否する。"""
    settings_path = tmp_path / "settings.sqlite3"
    app = create_app(
        initial_settings_path=settings_path,
        git_capability=GitCapability(status="available"),
    )
    response = _asgi_request(app, "GET", "/settings")
    assert response.status_code == 200
    soup = BeautifulSoup(response.text, "html.parser")
    html_input = soup.select_one('input[aria-label="HTML"]')
    adoc_input = soup.select_one('input[name="enable_asciidoc"]')
    assert html_input is not None and html_input.has_attr("disabled")
    assert adoc_input is not None and adoc_input.has_attr("checked")
    assert not (tmp_path / "review.sqlite3").exists()
    values = {**SETTINGS_FORM, "enable_asciidoc": "off", "enable_html": "off"}
    response = _asgi_request(app, "POST", "/settings", data=values)
    assert response.status_code == 303
    assert parse_qs(urlsplit(response.headers["location"]).query)["saved"] == ["1"]
    recreated = create_app(initial_settings_path=settings_path)
    assert recreated.state.settings_repository.get() == ApplicationSettings(False, True)
    rejected = _asgi_request(
        app,
        "POST",
        "/comparison-jobs",
        data={
            "request_id": "x" * 24,
            "comparison_mode": "git_asciidoc",
            "adoc_file": "not-read.adoc",
        },
    )
    assert rejected.status_code == 400 and "無効" in rejected.text
    values["enable_markdown"] = "off"
    assert _asgi_request(app, "POST", "/settings", data=values).status_code == 303
    root = _asgi_request(app, "GET", "/")
    assert "HTML（.html）" in root.text
    assert 'value="git_revisions"' not in root.text
    assert "設定で無効" in root.text
    old = app.state.settings_repository.get()
    invalid = _asgi_request(
        app,
        "POST",
        "/settings",
        data={**values, "detect_link_attribute_changes": "invalid"},
    )
    assert invalid.status_code == 400
    assert app.state.settings_repository.get() == old


@pytest.mark.parametrize(
    "target",
    [
        "https://example.invalid/",
        "//example.invalid/",
        "/settings",
        "/?old_site=x&new_site=y",
        "/\\example.invalid/?restore_only=1",
    ],
)
def test_settings_return_link_rejects_external_or_executing_urls(
    tmp_path: Path, target: str
) -> None:
    """tmp_pathで設定を分離し、targetから外部遷移・自動比較を始めない。"""
    app = create_app(initial_settings_path=tmp_path / "settings.sqlite3")
    result = _asgi_request(app, "GET", "/settings", params={"return_to": target})
    link = BeautifulSoup(result.text, "html.parser").select_one("a.settings-link")
    assert link is not None
    assert link["href"] == "/?restore_only=1"


def git(repository: Path, *args: str) -> str:
    """repositoryでargsのGit操作を実行し、検証用stdoutを返す。"""
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Reviewer",
            "-c",
            "user.email=reviewer@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.mark.scenario("ADR-SC-051")
def test_adr_sc_051_preserves_existing_git_result_when_formats_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-SC-051: 形式をOFFにしても既存Git結果・詳細・ZIPを再変換せず利用する。"""
    repository = tmp_path / "repository"
    repository.mkdir()
    git(repository, "init", "-b", "main")
    document = repository / "guide.md"
    document.write_text("# Guide\n\nbefore\n")
    git(repository, "add", ".")
    git(repository, "commit", "-m", "before")
    before = git(repository, "rev-parse", "HEAD")
    document.write_text("# Guide\n\nafter\n")
    git(repository, "commit", "-am", "after")
    app = create_app(
        initial_settings_path=tmp_path / "settings.sqlite3",
        git_capability=GitCapability(status="available"),
    )
    database = str(tmp_path / "review.sqlite3")
    result = _asgi_request(
        app,
        "GET",
        "/",
        params={
            "comparison_mode": "git_revisions",
            "git_repository": str(repository),
            "before_ref": before,
            "after_ref": "HEAD",
            "db_path": database,
        },
    )
    assert result.status_code == 200
    soup = BeautifulSoup(result.text, "html.parser")
    page_link = soup.select_one(".page-table a")
    settings_link = soup.select_one("a.settings-link")
    session_input = soup.select_one('input[name="comparison_session"]')
    assert (
        page_link is not None
        and settings_link is not None
        and session_input is not None
    )
    session = str(session_input["value"])
    return_to = parse_qs(urlsplit(str(settings_link["href"])).query)["return_to"][0]
    values = {**SETTINGS_FORM, "enable_asciidoc": "off", "enable_markdown": "off"}
    assert _asgi_request(app, "POST", "/settings", data=values).status_code == 303

    def unexpected_conversion(*args: object, **kwargs: object) -> None:
        """args・kwargsの再変換要求が発生した場合に検証を失敗させる。"""
        raise AssertionError("既存結果で文書を再変換している")

    monkeypatch.setattr(
        "markup_diff_review.server.prepare_git_revision_comparison",
        unexpected_conversion,
    )
    restored = _asgi_request(app, "GET", "/", query_string=urlsplit(return_to).query)
    assert restored.status_code == 200 and "guide.md.html" in restored.text
    detail = _asgi_request(
        app, "GET", "/page", query_string=urlsplit(str(page_link["href"])).query
    )
    assert detail.status_code == 200 and "after" in detail.text
    package = _asgi_request(
        app,
        "POST",
        "/review-package",
        data={
            "comparison_mode": "git_revisions",
            "comparison_session": session,
            "db_path": database,
            "user": "Reviewer",
        },
    )
    assert package.status_code == 200
    # 検出設定変更と生成HTMLの欠落が重なっても、安全な再比較案内を表示する。
    values["detect_heading_number_changes"] = "on"
    assert _asgi_request(app, "POST", "/settings", data=values).status_code == 303
    stored = app.state.comparison_session_store.get(session)
    assert stored is not None
    (stored.snapshot.head_root / stored.relative_html_paths[0]).unlink()
    missing = _asgi_request(app, "GET", "/", query_string=urlsplit(return_to).query)
    assert missing.status_code == 200
    assert "保持した比較結果を読み取れない" in missing.text


@pytest.mark.scenario("ADR-SC-051")
def test_adr_sc_051_filters_git_revision_document_formats(tmp_path: Path) -> None:
    """ADR-SC-051: Git変更を形式で選定し、無効AsciiDocを変換しない。"""
    repository = tmp_path / "repository"
    repository.mkdir()
    git(repository, "init", "-b", "main")
    for name in ("guide.adoc", "guide.md", "other.markdown", "notes.txt"):
        (repository / name).write_text("before\n")
    git(repository, "add", ".")
    git(repository, "commit", "-m", "before")
    before = git(repository, "rev-parse", "HEAD")
    for name in ("guide.adoc", "guide.md", "other.markdown", "notes.txt"):
        (repository / name).write_text("after\n")
    git(repository, "commit", "-am", "after")
    after = git(repository, "rev-parse", "HEAD")
    for adoc, md in ((True, True), (True, False), (False, True), (False, False)):
        settings = ApplicationSettings(adoc, md)
        changes = changed_asciidoc_files(
            repository, before, after, enabled_suffixes=settings.document_suffixes
        )
        assert {x.source_path for x in changes} == (
            {"guide.adoc"} if adoc else set()
        ) | ({"guide.md", "other.markdown"} if md else set())
    store = ComparisonSessionStore()
    try:
        session = prepare_git_revision_comparison(
            repository,
            before,
            after,
            store,
            enabled_suffixes=ApplicationSettings(False, True).document_suffixes,
        )
        assert len(session.relative_html_paths) == 2
        assert all(
            path.endswith((".md.html", ".markdown.html"))
            for path in session.relative_html_paths
        )
    finally:
        store.close()
