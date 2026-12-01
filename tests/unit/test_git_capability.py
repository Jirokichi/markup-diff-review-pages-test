"""システムGitの事前検証を確認するテストである。"""

from collections.abc import Sequence
import subprocess
from typing import Any

import pytest

from markup_diff_review import git_capability
from markup_diff_review.git_capability import (
    GitCapability,
    inspect_git_capability,
    require_git_capability,
)


def _completed_runner(output: bytes) -> Any:
    """指定した標準出力を返すテスト用runnerを作成する。

    Args:
        output: `git --version`の標準出力。

    Returns:
        subprocess.run互換のテスト用関数。
    """

    def runner(
        command: Sequence[str],
        *,
        check: bool,
        capture_output: bool,
        timeout: float,
        creationflags: int,
    ) -> subprocess.CompletedProcess[bytes]:
        """Gitコマンドの固定完了結果を返す。

        Args:
            command: 実行コマンド。
            check: 終了コード検査設定。
            capture_output: 標準出力取得設定。
            timeout: タイムアウト秒数。
            creationflags: OS別の子プロセス作成フラグ。

        Returns:
            固定した標準出力を持つ完了結果。
        """
        assert command == ["git", "--version"]
        assert check is False
        assert capture_output is True
        assert timeout == 5.0
        assert creationflags == git_capability.subprocess_creation_flags()
        return subprocess.CompletedProcess(command, 0, stdout=output, stderr=b"")

    return runner


def _missing_runner(
    *args: object, **kwargs: object
) -> subprocess.CompletedProcess[bytes]:
    """GitがPATHにない状態を再現する。

    Args:
        args: subprocess.run互換の位置引数。
        kwargs: subprocess.run互換のキーワード引数。

    Raises:
        FileNotFoundError: 常にGit未検出を再現する。
    """
    raise FileNotFoundError("git")


@pytest.mark.scenario("ADR-SC-013")
def test_adr_sc_013_detects_supported_missing_and_unsupported_git() -> None:
    """ADR-SC-013: OS固有suffixとGit利用不可の区分を検証する。"""
    windows = inspect_git_capability(
        runner=_completed_runner(b"git version 2.51.0.windows.1\n")
    )
    apple = inspect_git_capability(
        runner=_completed_runner(b"git version 2.39.5 (Apple Git-154)\n")
    )
    unsupported = inspect_git_capability(
        runner=_completed_runner(b"git version 2.29.2\n")
    )
    missing = inspect_git_capability(runner=_missing_runner)
    unparseable = inspect_git_capability(
        runner=_completed_runner(b"unexpected version output\n")
    )

    assert windows == GitCapability(
        status="available",
        version=(2, 51, 0),
        version_text="2.51.0.windows.1",
    )
    assert apple == GitCapability(
        status="available",
        version=(2, 39, 5),
        version_text="2.39.5 (Apple Git-154)",
    )
    assert unsupported.status == "unsupported"
    assert unsupported.version == (2, 29, 2)
    assert "2.30.0以上" in (unsupported.notice_message or "")
    assert missing.status == "missing"
    assert "インストールしてPATHを設定" in (missing.notice_message or "")
    assert unparseable.status == "unavailable"


@pytest.mark.scenario("ADR-SC-013")
def test_adr_sc_013_requires_git_with_actionable_message() -> None:
    """ADR-SC-013: Git直指定を再起動案内付きで拒否することを検証する。"""
    require_git_capability(
        GitCapability(
            status="available",
            version=(2, 30, 0),
            version_text="2.30.0",
        )
    )

    with pytest.raises(RuntimeError, match="PATH.*再起動"):
        require_git_capability(GitCapability(status="missing"))


@pytest.mark.scenario("ADR-SC-013")
def test_adr_sc_013_hides_windows_git_capability_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-013: 起動時Git確認へWindows非表示起動フラグを渡す。"""
    expected_flags = 0x08000000
    recorded_flags: list[int] = []

    def fake_runner(
        command: Sequence[str],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[bytes]:
        """Git確認へ渡された起動フラグを記録する。

        Args:
            command: 実行コマンド。
            kwargs: subprocess.runへ渡すオプション。

        Returns:
            対応版Gitの固定完了結果。
        """
        creationflags = kwargs["creationflags"]
        assert isinstance(creationflags, int)
        recorded_flags.append(creationflags)
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=b"git version 2.51.0.windows.1\n",
            stderr=b"",
        )

    monkeypatch.setattr(
        git_capability,
        "subprocess_creation_flags",
        lambda: expected_flags,
    )

    capability = inspect_git_capability(runner=fake_runner)

    assert capability.available is True
    assert recorded_flags == [expected_flags]
