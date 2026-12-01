"""Markup Diff ReviewのCLI起動を検証するテストである。"""

import logging
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from typing import Any

import pytest
import typer
from click import unstyle
from typer.testing import CliRunner

from markup_diff_review import __version__
from markup_diff_review import cli as cli_module
from markup_diff_review.git_capability import GitCapability
from markup_diff_review.single_instance import WebServiceInstanceLock


@pytest.mark.scenario("ADR-SC-006")
def test_adr_sc_006_cli_starts_server_without_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-006: CLI引数なしでローカルWeb UI起動へ進むことを検証する。"""
    calls: list[dict[str, Any]] = []

    def fake_run_server(**kwargs: Any) -> None:
        """テスト用にサーバー起動引数を記録する。

        Args:
            kwargs: run_serverへ渡されたキーワード引数。
        """
        calls.append(kwargs)

    monkeypatch.setattr(cli_module, "run_server", fake_run_server)
    runner = CliRunner()

    result = runner.invoke(_cli_app(), [])

    assert result.exit_code == 0
    assert calls == [
        {
            "old_site": None,
            "new_site": None,
            "host": "127.0.0.1",
            "port": 8765,
            "db_path": Path("review.sqlite3"),
            "user": "Reviewer",
            "log_file": Path("markup-diff-review.log"),
            "open_browser": True,
            "adoc_file": None,
            "git_repository": None,
            "before_ref": None,
            "after_ref": None,
        }
    ]


@pytest.mark.scenario("ADR-SC-006")
def test_adr_sc_006_cli_accepts_old_and_new_site_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-006: CLI引数ありでold/newパスを受け取れることを検証する。"""
    old_site = tmp_path / "old-site"
    new_site = tmp_path / "new-site"
    db_path = tmp_path / "review.sqlite3"
    old_site.mkdir()
    new_site.mkdir()
    calls: list[dict[str, Any]] = []

    def fake_run_server(**kwargs: Any) -> None:
        """テスト用にサーバー起動引数を記録する。

        Args:
            kwargs: run_serverへ渡されたキーワード引数。
        """
        calls.append(kwargs)

    monkeypatch.setattr(cli_module, "run_server", fake_run_server)
    runner = CliRunner()

    result = runner.invoke(
        _cli_app(),
        [
            str(old_site),
            str(new_site),
            "--host",
            "0.0.0.0",
            "--port",
            "9876",
            "--db",
            str(db_path),
            "--user",
            "Alice",
            "--log-file",
            str(tmp_path / "review.log"),
            "--no-open-browser",
        ],
    )

    assert result.exit_code == 0
    assert calls == [
        {
            "old_site": old_site,
            "new_site": new_site,
            "host": "0.0.0.0",
            "port": 9876,
            "db_path": db_path,
            "user": "Alice",
            "log_file": tmp_path / "review.log",
            "open_browser": False,
            "adoc_file": None,
            "git_repository": None,
            "before_ref": None,
            "after_ref": None,
        }
    ]


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_cli_accepts_adoc_file_and_rejects_mixed_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-010: CLIはAsciiDoc単独入力を受理し、サイト入力との混在を拒否する。"""
    source = tmp_path / "guide.adoc"
    source.write_text("= Guide\n", encoding="utf-8")
    calls: list[dict[str, Any]] = []

    def fake_run_server(**kwargs: Any) -> None:
        """テスト用にサーバー起動引数を記録する。

        Args:
            kwargs: run_serverへ渡されたキーワード引数。
        """
        calls.append(kwargs)

    monkeypatch.setattr(cli_module, "run_server", fake_run_server)
    runner = CliRunner()

    accepted = runner.invoke(_cli_app(), ["--adoc-file", str(source)])
    assert accepted.exit_code == 0
    assert calls[0]["adoc_file"] == source
    assert calls[0]["old_site"] is None
    assert calls[0]["new_site"] is None

    rejected = runner.invoke(
        _cli_app(),
        [str(tmp_path / "old"), str(tmp_path / "new"), "--adoc-file", str(source)],
    )
    assert rejected.exit_code != 0
    assert "cannot be combined" in rejected.output


@pytest.mark.scenario("ADR-SC-012")
def test_adr_sc_012_cli_accepts_git_revisions_and_rejects_mixed_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-012: CLIはGit 3入力を一組で受理し、他方式との混在を拒否する。"""
    repository = tmp_path / "repository"
    repository.mkdir()
    calls: list[dict[str, Any]] = []

    def fake_run_server(**kwargs: Any) -> None:
        """テスト用にサーバー起動引数を記録する。

        Args:
            kwargs: run_serverへ渡されたキーワード引数。
        """
        calls.append(kwargs)

    monkeypatch.setattr(cli_module, "run_server", fake_run_server)
    runner = CliRunner()
    revision_args = [
        "--git-repository",
        str(repository),
        "--before-ref",
        "release/v1",
        "--after-ref",
        "HEAD",
    ]

    accepted = runner.invoke(_cli_app(), revision_args)
    assert accepted.exit_code == 0
    assert calls[0]["git_repository"] == repository
    assert calls[0]["before_ref"] == "release/v1"
    assert calls[0]["after_ref"] == "HEAD"
    assert calls[0]["adoc_file"] is None

    smoke_calls: list[tuple[Path, str, str, Path]] = []

    def fake_smoke(
        repository_path: Path,
        before_ref: str,
        after_ref: str,
        *,
        db_path: Path,
    ) -> None:
        """配布成果物smokeのCLI引数を記録する。

        Args:
            repository_path: Gitリポジトリ。
            before_ref: 比較元リビジョン。
            after_ref: 比較先リビジョン。
            db_path: コメントDB。
        """
        smoke_calls.append((repository_path, before_ref, after_ref, db_path))

    monkeypatch.setattr(
        cli_module,
        "_run_git_revision_comparison_smoke",
        fake_smoke,
    )
    smoke_db = tmp_path / "smoke.sqlite3"
    smoke = runner.invoke(
        _cli_app(), [*revision_args, "--smoke-revisions", "--db", str(smoke_db)]
    )
    assert smoke.exit_code == 0
    assert smoke_calls == [(repository, "release/v1", "HEAD", smoke_db)]

    incomplete = runner.invoke(
        _cli_app(), ["--git-repository", str(repository), "--before-ref", "main"]
    )
    assert incomplete.exit_code != 0

    mixed = runner.invoke(
        _cli_app(),
        [str(tmp_path / "old"), str(tmp_path / "new"), *revision_args],
    )
    assert mixed.exit_code != 0


@pytest.mark.scenario("ADR-SC-013")
def test_adr_sc_013_cli_rejects_git_sources_without_supported_git(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-013: CLIはGit方式だけを事前検証で拒否する。"""
    calls: list[dict[str, Any]] = []

    def fake_run_server(**kwargs: Any) -> None:
        """生成済みサイトと引数なしのサーバー起動を記録する。

        Args:
            kwargs: run_serverへ渡されたキーワード引数。
        """
        calls.append(kwargs)

    monkeypatch.setattr(cli_module, "run_server", fake_run_server)
    monkeypatch.setattr(
        cli_module,
        "inspect_git_capability",
        lambda: GitCapability(status="missing"),
    )
    runner = CliRunner()

    without_arguments = runner.invoke(_cli_app(), [])
    generated_sites = runner.invoke(
        _cli_app(),
        [str(tmp_path / "old"), str(tmp_path / "new")],
    )
    git_asciidoc = runner.invoke(
        _cli_app(), ["--adoc-file", str(tmp_path / "guide.adoc")]
    )
    git_revisions = runner.invoke(
        _cli_app(),
        [
            "--git-repository",
            str(tmp_path / "repository"),
            "--before-ref",
            "before",
            "--after-ref",
            "after",
        ],
    )
    check_git = runner.invoke(_cli_app(), ["--check-git"])

    assert without_arguments.exit_code == 0
    assert generated_sites.exit_code == 0
    assert len(calls) == 2
    for result in (git_asciidoc, git_revisions, check_git):
        assert result.exit_code != 0
        assert "Gitを使用する比較を利用できません" in result.output
        assert "PATH" in result.output


@pytest.mark.scenario("ADR-SC-006")
def test_adr_sc_006_console_script_exposes_help() -> None:
    """ADR-SC-006: console scriptがTyperアプリとして起動できることを検証する。"""
    result = subprocess.run(
        [_console_script(), "--help"],
        capture_output=True,
        check=False,
        encoding="utf-8",
        env=_non_utf8_console_script_env(),
        text=True,
        timeout=10,
    )

    # GitHub ActionsではRichのANSI装飾がオプション名の途中へ入る場合があるため、
    # 利用者に表示される文字列へ正規化してhelp契約を検証する。
    help_text = unstyle(result.stdout)
    assert result.returncode == 0
    assert "ローカルWeb UI起動" in help_text
    assert "--host" in help_text


@pytest.mark.scenario("ADR-SC-006")
def test_adr_sc_006_run_server_binds_configured_host_and_logs_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-006: bind設定と起動ログのアプリケーションバージョンを検証する。"""
    opened_urls: list[str] = []
    uvicorn_calls: list[dict[str, Any]] = []

    def fake_open(url: str) -> bool:
        """テスト用にブラウザ起動URLを記録する。

        Args:
            url: webbrowser.openへ渡されたURL。

        Returns:
            ブラウザ起動成功を表すTrue。
        """
        opened_urls.append(url)
        return True

    def fake_uvicorn_run(*args: Any, **kwargs: Any) -> None:
        """テスト用にuvicorn起動引数を記録する。

        Args:
            args: uvicorn.runへ渡された位置引数。
            kwargs: uvicorn.runへ渡されたキーワード引数。
        """
        uvicorn_calls.append({"args": args, "kwargs": kwargs})

    monkeypatch.setattr(cli_module.webbrowser, "open", fake_open)
    monkeypatch.setattr(cli_module.uvicorn, "run", fake_uvicorn_run)
    monkeypatch.setattr(
        cli_module,
        "WebServiceInstanceLock",
        lambda: WebServiceInstanceLock(tmp_path / "web-service.lock"),
    )

    cli_module.run_server(
        old_site=None,
        new_site=None,
        host="0.0.0.0",
        port=8765,
        db_path=Path("review.sqlite3"),
        user="Reviewer",
        log_file=tmp_path / "markup-diff-review.log",
        open_browser=True,
    )

    assert (tmp_path / "markup-diff-review.log").exists()
    for handler in logging.getLogger().handlers:
        handler.flush()
    log_text = (tmp_path / "markup-diff-review.log").read_text(encoding="utf-8")
    assert f"Starting Markup Diff Review server version={__version__}" in log_text
    assert opened_urls == ["http://127.0.0.1:8765"]
    assert uvicorn_calls[0]["kwargs"]["host"] == "0.0.0.0"
    assert uvicorn_calls[0]["kwargs"]["port"] == 8765
    assert uvicorn_calls[0]["kwargs"]["log_config"] is None


@pytest.mark.scenario("ADR-SC-023")
def test_adr_sc_023_run_server_holds_lock_before_browser_and_uvicorn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-023: ブラウザとUvicornの全ライフサイクルでロックを保持する。"""
    events: list[str] = []

    class FakeInstanceLock:
        """サーバー起動順を記録するテスト用ロックである。"""

        path = tmp_path / "web-service.lock"

        def acquire(self) -> None:
            """ロック取得を記録する。"""
            events.append("lock-acquired")

        def release(self) -> None:
            """ロック解放を記録する。"""
            events.append("lock-released")

    def fake_open(url: str) -> bool:
        """ブラウザ起動を記録する。

        Args:
            url: 起動対象URL。

        Returns:
            ブラウザ起動成功を表すTrue。
        """
        events.append("browser-opened")
        return True

    def fake_create_app(**kwargs: Any) -> object:
        """FastAPIアプリ作成を記録する。

        Args:
            kwargs: create_appへ渡された引数。

        Returns:
            Uvicornへ渡すテスト用オブジェクト。
        """
        events.append("app-created")
        return object()

    def fake_uvicorn_run(*args: Any, **kwargs: Any) -> None:
        """Uvicorn実行を記録する。

        Args:
            args: uvicorn.runへ渡された位置引数。
            kwargs: uvicorn.runへ渡されたキーワード引数。
        """
        events.append("uvicorn-running")

    monkeypatch.setattr(cli_module, "WebServiceInstanceLock", FakeInstanceLock)
    monkeypatch.setattr(cli_module.webbrowser, "open", fake_open)
    monkeypatch.setattr(cli_module, "create_app", fake_create_app)
    monkeypatch.setattr(cli_module.uvicorn, "run", fake_uvicorn_run)

    cli_module.run_server(
        old_site=None,
        new_site=None,
        host="127.0.0.1",
        port=8765,
        db_path=tmp_path / "review.sqlite3",
        user="Reviewer",
        log_file=tmp_path / "markup-diff-review.log",
        open_browser=True,
    )

    assert events == [
        "lock-acquired",
        "app-created",
        "browser-opened",
        "uvicorn-running",
        "lock-released",
    ]


@pytest.mark.scenario("ADR-SC-024")
def test_adr_sc_024_windows_gui_routes_server_through_tray(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-024: Windows GUI exeはロック保持中にトレイ経路を実行する。"""
    events: list[str] = []
    tray_calls: list[dict[str, Any]] = []
    app = object()

    class FakeInstanceLock:
        """Windows GUI経路のロック所有順序を記録する。"""

        path = tmp_path / "web-service.lock"

        def acquire(self) -> None:
            """ロック取得を記録する。"""
            events.append("lock-acquired")

        def release(self) -> None:
            """ロック解放を記録する。"""
            events.append("lock-released")

    def fake_tray(server_app: object, **kwargs: Any) -> None:
        """タスクトレイ経路への委譲内容を記録する。

        Args:
            server_app: Uvicornへ渡すASGIアプリケーション。
            kwargs: タスクトレイ起動引数。
        """
        events.append("tray-running")
        tray_calls.append({"app": server_app, **kwargs})

    def fail_if_called(*args: Any, **kwargs: Any) -> None:
        """非トレイ経路が実行された場合に失敗させる。

        Args:
            args: 呼び出し位置引数。
            kwargs: 呼び出しキーワード引数。
        """
        raise AssertionError("Windows GUI exeでコンソール経路を実行してはならない")

    monkeypatch.setattr(cli_module, "WebServiceInstanceLock", FakeInstanceLock)
    monkeypatch.setattr(cli_module, "create_app", lambda **kwargs: app)
    monkeypatch.setattr(cli_module, "should_use_windows_tray", lambda: True)
    monkeypatch.setattr(cli_module, "run_windows_tray_server", fake_tray)
    monkeypatch.setattr(cli_module.webbrowser, "open", fail_if_called)
    monkeypatch.setattr(cli_module.uvicorn, "run", fail_if_called)
    log_file = tmp_path / "markup-diff-review.log"

    cli_module.run_server(
        old_site=None,
        new_site=None,
        host="0.0.0.0",
        port=9876,
        db_path=tmp_path / "review.sqlite3",
        user="Reviewer",
        log_file=log_file,
        open_browser=True,
    )

    assert events == ["lock-acquired", "tray-running", "lock-released"]
    assert tray_calls == [
        {
            "app": app,
            "host": "0.0.0.0",
            "port": 9876,
            "local_url": "http://127.0.0.1:9876",
            "log_file": log_file.resolve(),
            "open_browser": True,
        }
    ]


@pytest.mark.scenario("ADR-SC-024")
def test_adr_sc_024_packaged_runtime_cli_checks_tray_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-024: Windows GUI成果物のruntime自己診断でトレイ依存を検査する。"""
    calls: list[str] = []
    monkeypatch.setattr(
        cli_module,
        "inspect_runtime",
        lambda: SimpleNamespace(
            node_version="24.22.1",
            asciidoctor_version="4.0.6",
        ),
    )
    monkeypatch.setattr(cli_module, "should_use_windows_tray", lambda: True)
    monkeypatch.setattr(
        cli_module,
        "verify_windows_tray_dependencies",
        lambda: calls.append("tray-checked"),
    )

    result = CliRunner().invoke(_cli_app(), ["--check-runtime"])

    assert result.exit_code == 0
    assert calls == ["tray-checked"]


@pytest.mark.scenario("ADR-SC-023")
def test_adr_sc_023_cli_reports_existing_web_service_and_exits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-023: コンソールの後続起動を通知してサーバー開始前に終了する。"""

    class RunningInstanceLock:
        """既存Webサービスとの競合を再現するテスト用ロックである。"""

        path = tmp_path / "web-service.lock"

        def acquire(self) -> None:
            """既存インスタンスを表す例外を送出する。

            Raises:
                WebServiceAlreadyRunningError: 常に既存起動を再現する。
            """
            raise cli_module.WebServiceAlreadyRunningError(str(self.path))

        def release(self) -> None:
            """競合時に呼ばれない解放処理である。"""
            raise AssertionError("競合したロックを解放してはならない")

    def fail_if_started(*args: Any, **kwargs: Any) -> None:
        """後続Webサービス処理が始まった場合に失敗させる。

        Args:
            args: 呼び出し位置引数。
            kwargs: 呼び出しキーワード引数。
        """
        raise AssertionError("後続Webサービスを開始してはならない")

    monkeypatch.setattr(cli_module, "WebServiceInstanceLock", RunningInstanceLock)
    monkeypatch.setattr(cli_module.webbrowser, "open", fail_if_started)
    monkeypatch.setattr(cli_module.uvicorn, "run", fail_if_started)
    log_file = tmp_path / "second-start.log"

    result = CliRunner().invoke(
        _cli_app(),
        ["--log-file", str(log_file)],
    )

    assert result.exit_code == cli_module.ALREADY_RUNNING_EXIT_CODE
    assert cli_module.ALREADY_RUNNING_MESSAGE in result.output
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert "Web service startup blocked" in log_file.read_text(encoding="utf-8")


@pytest.mark.scenario("ADR-SC-023")
def test_adr_sc_023_windows_gui_shows_existing_service_dialog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-023: 標準エラーがないWindows GUIではダイアログを表示する。"""
    import ctypes

    calls: list[tuple[object, str, str, int]] = []

    class FakeUser32:
        """Win32メッセージボックス呼び出しを記録する。"""

        @staticmethod
        def MessageBoxW(
            owner: object,
            message: str,
            title: str,
            flags: int,
        ) -> int:
            """ダイアログ引数を記録して成功を返す。

            Args:
                owner: 親ウィンドウ。
                message: ダイアログ本文。
                title: ダイアログタイトル。
                flags: Win32メッセージボックスフラグ。

            Returns:
                OKボタンを表す1。
            """
            calls.append((owner, message, title, flags))
            return 1

    def fake_win_dll(name: str, *, use_last_error: bool) -> FakeUser32:
        """テスト用User32 APIを返す。

        Args:
            name: 読み込むDLL名。
            use_last_error: Win32最終エラーを保持する場合はTrue。

        Returns:
            テスト用User32 API。
        """
        assert name == "user32"
        assert use_last_error is True
        return FakeUser32()

    monkeypatch.setattr(cli_module.sys, "stderr", None)
    monkeypatch.setattr(cli_module.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", fake_win_dll, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)

    cli_module._notify_already_running()

    assert calls == [
        (
            None,
            cli_module.ALREADY_RUNNING_MESSAGE,
            "Markup Diff Review",
            0x00000030,
        )
    ]


@pytest.mark.scenario("ADR-SC-023")
@pytest.mark.parametrize(
    "diagnostic_mode",
    ("runtime", "git", "smoke-adoc", "smoke-revisions"),
)
def test_adr_sc_023_diagnostic_cli_skips_web_service_lock(
    diagnostic_mode: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-023: Webサーバーを起動しない単発CLIはロックを取得しない。"""

    def fail_run_server(**kwargs: Any) -> None:
        """単発CLIがサーバー起動へ進んだ場合に失敗させる。

        Args:
            kwargs: run_serverへ渡された引数。
        """
        raise AssertionError("単発CLIはWebサービスを起動してはならない")

    monkeypatch.setattr(cli_module, "run_server", fail_run_server)
    monkeypatch.setattr(
        cli_module,
        "inspect_runtime",
        lambda: SimpleNamespace(node_version="24.22.1", asciidoctor_version="4.0.6"),
    )
    monkeypatch.setattr(
        cli_module,
        "_require_git_for_cli",
        lambda: GitCapability(
            status="available",
            version=(2, 30, 0),
            version_text="2.30.0",
        ),
    )
    monkeypatch.setattr(cli_module, "_run_git_comparison_smoke", lambda *a, **k: None)
    monkeypatch.setattr(
        cli_module,
        "_run_git_revision_comparison_smoke",
        lambda *a, **k: None,
    )
    arguments = {
        "runtime": ["--check-runtime"],
        "git": ["--check-git"],
        "smoke-adoc": ["--smoke-adoc", str(tmp_path / "guide.adoc")],
        "smoke-revisions": [
            "--git-repository",
            str(tmp_path / "repository"),
            "--before-ref",
            "before",
            "--after-ref",
            "after",
            "--smoke-revisions",
        ],
    }

    result = CliRunner().invoke(_cli_app(), arguments[diagnostic_mode])

    assert result.exit_code == 0


@pytest.mark.scenario("ADR-SC-008")
def test_adr_sc_008_skips_console_message_without_stdout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-008: GUI exeで標準出力が無い場合は起動メッセージ表示をスキップする。"""
    monkeypatch.setattr(cli_module.sys, "stdout", None)

    cli_module._echo_if_console("Markup Diff Review is running")


@pytest.mark.scenario("ADR-SC-008")
def test_adr_sc_008_logs_unhandled_startup_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-008: GUI exeの未処理起動失敗をログファイルへ記録することを検証する。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli_module, "_has_file_logging", lambda: False)

    try:
        raise RuntimeError("startup boom")
    except RuntimeError:
        cli_module._log_unhandled_startup_error()

    for handler in logging.getLogger().handlers:
        handler.flush()
    log_text = (tmp_path / "markup-diff-review.log").read_text(encoding="utf-8")
    assert "Markup Diff Review startup failed" in log_text
    assert "RuntimeError: startup boom" in log_text


def _cli_app() -> typer.Typer:
    """テスト用の単一コマンドTyperアプリを作成する。

    Args:
        なし。

    Returns:
        main関数を登録したTyperアプリ。
    """
    app = typer.Typer(add_completion=False)
    app.command()(cli_module.main)
    return app


def _console_script() -> str:
    """テスト環境にインストールされたconsole scriptのパスを返す。

    Args:
        なし。

    Returns:
        `markup-diff-review`実行ファイルのパス。
    """
    command = shutil.which("markup-diff-review")
    assert command is not None
    return command


def _non_utf8_console_script_env() -> dict[str, str]:
    """非UTF-8環境でconsole scriptを起動する環境変数を返す。

    Args:
        なし。

    Returns:
        subprocess.runへ渡す環境変数。
    """
    env = os.environ.copy()
    env["PYTHONUTF8"] = "0"
    env["PYTHONIOENCODING"] = "ascii"
    return env
