"""Git管理AsciiDocの比較スナップショットを検証する。"""

from __future__ import annotations

import io
from pathlib import Path
import subprocess
import tarfile

import pytest

from markup_diff_review import git_asciidoc
from markup_diff_review.asciidoctor_runtime import (
    AsciidoctorRuntimeError,
    ConversionDiagnostic,
    ConversionResult,
    ConversionStatus,
)
from markup_diff_review.comparison_session import ComparisonSessionStore
from markup_diff_review.git_comparison import prepare_git_comparison
from markup_diff_review.git_asciidoc import (
    GitAsciidocError,
    create_git_comparison_snapshot,
)


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_detects_repository_and_creates_snapshots(tmp_path: Path) -> None:
    """ADR-SC-010: HEAD版と現在版を同じGitリポジトリから複製する。"""
    repository = _git_repository(tmp_path)
    source = repository / "docs" / "guide.adoc"
    source.parent.mkdir()
    source.write_text("= HEAD\n", encoding="utf-8")
    _git(repository, "add", "docs/guide.adoc")
    _git(repository, "commit", "-m", "initial")
    source.write_text("= Current\n", encoding="utf-8")

    snapshot = create_git_comparison_snapshot(source)
    try:
        assert snapshot.repository_root == repository.resolve()
        assert snapshot.relative_source == Path("docs/guide.adoc")
        assert snapshot.source_exists_at_head is True
        assert (snapshot.head_root / snapshot.relative_source).read_text() == "= HEAD\n"
        assert (snapshot.current_root / snapshot.relative_source).read_text() == (
            "= Current\n"
        )
    finally:
        snapshot.close()

    untracked_source = repository / "docs" / "new-guide.adoc"
    untracked_source.write_text("= Added\n", encoding="utf-8")
    added_snapshot = create_git_comparison_snapshot(untracked_source)
    try:
        assert added_snapshot.source_exists_at_head is False
        assert not (added_snapshot.head_root / added_snapshot.relative_source).exists()
        assert (
            added_snapshot.current_root / added_snapshot.relative_source
        ).read_text() == "= Added\n"
    finally:
        added_snapshot.close()


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_includes_staged_unstaged_and_untracked_files(
    tmp_path: Path,
) -> None:
    """ADR-SC-010: 現在版へstaged・unstaged・非ignore未追跡を含める。"""
    repository = _git_repository(tmp_path)
    source = repository / "guide.adoc"
    staged = repository / "staged.adoc"
    unstaged = repository / "unstaged.adoc"
    source.write_text("= Guide\n", encoding="utf-8")
    staged.write_text("old staged\n", encoding="utf-8")
    unstaged.write_text("old unstaged\n", encoding="utf-8")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "initial")
    staged.write_text("new staged\n", encoding="utf-8")
    _git(repository, "add", "staged.adoc")
    unstaged.write_text("new unstaged\n", encoding="utf-8")
    (repository / "untracked.adoc").write_text("untracked\n", encoding="utf-8")

    snapshot = create_git_comparison_snapshot(source)
    try:
        assert (snapshot.current_root / "staged.adoc").read_text() == "new staged\n"
        assert (snapshot.current_root / "unstaged.adoc").read_text() == (
            "new unstaged\n"
        )
        assert (snapshot.current_root / "untracked.adoc").read_text() == ("untracked\n")
        assert not (snapshot.head_root / "untracked.adoc").exists()
    finally:
        snapshot.close()


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_rejects_ignored_outside_and_unsafe_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-010: ignore、リポジトリ外参照、危険なtarパスを拒否する。"""
    repository = _git_repository(tmp_path)
    tracked = repository / "guide.adoc"
    tracked.write_text("= Guide\n", encoding="utf-8")
    (repository / ".gitignore").write_text("ignored.adoc\n", encoding="utf-8")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "initial")
    ignored = repository / "ignored.adoc"
    ignored.write_text("ignored\n", encoding="utf-8")
    with pytest.raises(GitAsciidocError, match="ignore"):
        create_git_comparison_snapshot(ignored)

    outside = tmp_path / "outside.adoc"
    outside.write_text("outside\n", encoding="utf-8")
    link = repository / "outside-link.adoc"
    link.symlink_to(outside)
    with pytest.raises(GitAsciidocError, match="Gitリポジトリ"):
        create_git_comparison_snapshot(link)

    unsafe_archive = _tar_bytes("../escape.adoc", b"escape")

    def fake_run_git(
        repository_root: Path,
        *arguments: str,
    ) -> subprocess.CompletedProcess[bytes]:
        """危険なGit archive応答を返す。

        Args:
            repository_root: テストでは使用しないGitルート。
            arguments: テストでは使用しないGit引数。

        Returns:
            危険なtarを標準出力に持つ完了結果。
        """
        return subprocess.CompletedProcess(arguments, 0, unsafe_archive, b"")

    monkeypatch.setattr(git_asciidoc, "_run_git", fake_run_git)
    with pytest.raises(GitAsciidocError, match="外部"):
        git_asciidoc._extract_head_archive(repository, tmp_path / "archive")


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_hides_windows_git_comparison_processes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-010: Git共通実行へWindows非表示起動フラグを渡す。"""
    expected_flags = 0x08000000
    recorded: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(
        command: tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[bytes]:
        """Gitコマンドとsubprocess設定を記録する。

        Args:
            command: 実行するGitコマンド。
            kwargs: subprocess.runへ渡すオプション。

        Returns:
            成功した固定完了結果。
        """
        recorded.append((command, dict(kwargs)))
        return subprocess.CompletedProcess(command, 0, b"output\n", b"")

    monkeypatch.setattr(git_asciidoc.subprocess, "run", fake_run)
    monkeypatch.setattr(
        git_asciidoc,
        "subprocess_creation_flags",
        lambda: expected_flags,
    )

    result = git_asciidoc._run_git(tmp_path, "status", "--porcelain=v1")

    assert result.stdout == b"output\n"
    assert recorded == [
        (
            ("git", "-C", str(tmp_path), "status", "--porcelain=v1"),
            {
                "check": False,
                "capture_output": True,
                "creationflags": expected_flags,
            },
        )
    ]


@pytest.mark.scenario("ADR-SC-034")
@pytest.mark.parametrize(
    ("head_status", "current_status"),
    (
        ("degraded", "success"),
        ("success", "degraded"),
        ("degraded", "degraded"),
    ),
)
def test_adr_sc_034_preserves_degraded_side_path_and_diagnostics(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    head_status: ConversionStatus,
    current_status: ConversionStatus,
) -> None:
    """ADR-SC-034: 片側または両側のdegraded情報をセッションとログへ残す。"""
    repository = _git_repository(tmp_path)
    source = repository / "docs" / "guide.adoc"
    source.parent.mkdir()
    source.write_text("= Before\n", encoding="utf-8")
    _git(repository, "add", "docs/guide.adoc")
    _git(repository, "commit", "-m", "initial")
    source.write_text("= After\n", encoding="utf-8")
    store = ComparisonSessionStore()

    def fake_converter(
        source_file: Path,
        *,
        base_dir: Path,
        output_file: Path,
    ) -> ConversionResult:
        """比較側に対応する状態と診断を持つHTMLを生成する。

        Args:
            source_file: 変換元AsciiDoc。
            base_dir: HEAD版または現在版の一時ルート。
            output_file: HTML出力先。

        Returns:
            比較側に対応するテスト用変換結果。
        """
        status = head_status if base_dir.name == "head" else current_status
        diagnostics = (
            (
                ConversionDiagnostic(
                    severity="ERROR",
                    text=f"{base_dir.name} recoverable error",
                ),
            )
            if status == "degraded"
            else ()
        )
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(
            f"<html><body>{source_file.read_text(encoding='utf-8')}</body></html>",
            encoding="utf-8",
        )
        return ConversionResult(
            output_file=output_file,
            status=status,
            diagnostics=diagnostics,
        )

    try:
        with caplog.at_level("INFO"):
            session = prepare_git_comparison(
                source,
                store,
                converter=fake_converter,
            )
        assert [report.status for report in session.conversion_reports] == [
            head_status,
            current_status,
        ]
        assert [report.side for report in session.conversion_reports] == [
            "before",
            "after",
        ]
        assert all(
            report.source_path == "docs/guide.adoc"
            for report in session.conversion_reports
        )
        assert "side=HEAD版 source=docs/guide.adoc" in caplog.text
        assert "side=現在版 source=docs/guide.adoc" in caplog.text
        assert "severity=ERROR" in caplog.text
    finally:
        store.close()


@pytest.mark.scenario("ADR-SC-034")
def test_adr_sc_034_discards_single_document_snapshot_when_one_side_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-034: 単一文書の片側failedでセッションと一時結果を破棄する。"""
    repository = _git_repository(tmp_path)
    source = repository / "guide.adoc"
    source.write_text("= Before\n", encoding="utf-8")
    _git(repository, "add", "guide.adoc")
    _git(repository, "commit", "-m", "initial")
    source.write_text("= After\n", encoding="utf-8")
    temporary_root = tmp_path / "single-snapshot"
    temporary_root.mkdir()
    monkeypatch.setattr(
        git_asciidoc.tempfile,
        "mkdtemp",
        lambda **kwargs: str(temporary_root),
    )
    store = ComparisonSessionStore()

    def failing_converter(
        source_file: Path,
        *,
        base_dir: Path,
        output_file: Path,
    ) -> ConversionResult:
        """HEAD版を生成した後、現在版の変換を失敗させる。

        Args:
            source_file: 変換元AsciiDoc。
            base_dir: HEAD版または現在版の一時ルート。
            output_file: HTML出力先。

        Returns:
            HEAD版のテスト用変換結果。

        Raises:
            AsciidoctorRuntimeError: 現在版を変換する場合。
        """
        if base_dir.name == "current":
            raise AsciidoctorRuntimeError("fatal conversion")
        output_file.write_text("<html><body>before</body></html>", encoding="utf-8")
        return ConversionResult(output_file=output_file)

    with pytest.raises(AsciidoctorRuntimeError, match="現在版.*fatal"):
        prepare_git_comparison(source, store, converter=failing_converter)

    assert not store._sessions
    assert not temporary_root.exists()


def _git_repository(tmp_path: Path) -> Path:
    """テスト用Gitリポジトリを初期化する。

    Args:
        tmp_path: pytestの一時ディレクトリ。

    Returns:
        初期化済みリポジトリルート。
    """
    repository = tmp_path / "repository"
    repository.mkdir()
    _git(repository, "init")
    _git(repository, "config", "user.email", "test@example.com")
    _git(repository, "config", "user.name", "Test User")
    return repository


def _git(repository: Path, *arguments: str) -> None:
    """テスト用Gitコマンドを実行する。

    Args:
        repository: Gitリポジトリルート。
        arguments: gitへ渡す引数。
    """
    subprocess.run(
        ("git", "-C", str(repository), *arguments),
        check=True,
        capture_output=True,
    )


def _tar_bytes(name: str, content: bytes) -> bytes:
    """指定名の単一ファイルを持つtarバイト列を作る。

    Args:
        name: tarメンバー名。
        content: ファイル内容。

    Returns:
        tar形式のバイト列。
    """
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        member = tarfile.TarInfo(name)
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))
    return output.getvalue()
