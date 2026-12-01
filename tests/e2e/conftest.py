"""Playwright e2eテスト用のローカルWeb UI起動fixtureを提供する。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
import socket
import threading
import time
from urllib.error import URLError
from urllib.request import urlopen

import pytest
import uvicorn
from fastapi import FastAPI

from markup_diff_review.git_capability import GitCapability
from markup_diff_review.server import create_app


@dataclass(frozen=True, slots=True)
class LiveServer:
    """e2eテストからアクセスするローカルWeb UIの接続情報を表す。"""

    url: str


@pytest.fixture(scope="session")
def browser_context_args(
    browser_context_args: dict[str, object],
) -> dict[str, object]:
    """Playwrightのブラウザコンテキストを再現しやすい条件へ固定する。

    Args:
        browser_context_args: pytest-playwrightが提供する既定のコンテキスト設定。

    Returns:
        e2eテスト全体へ適用するブラウザコンテキスト設定。
    """
    return {
        **browser_context_args,
        "locale": "ja-JP",
        "viewport": {"width": 1366, "height": 900},
    }


@pytest.fixture()
def live_server(tmp_path: Path) -> Iterator[LiveServer]:
    """FastAPIアプリを同一Pythonプロセス内の一時ポートで起動する。

    Args:
        tmp_path: テストごとに全体設定を分離する一時ディレクトリ。

    Yields:
        PlaywrightからアクセスするローカルWeb UIのURL。
    """
    yield from _serve_app(
        create_app(initial_settings_path=tmp_path / "settings.sqlite3")
    )


@pytest.fixture()
def git_unavailable_live_server(tmp_path: Path) -> Iterator[LiveServer]:
    """Git未検出として固定したローカルWeb UIを起動する。

    Args:
        tmp_path: テストごとに全体設定を分離する一時ディレクトリ。

    Yields:
        Git比較を提供しないローカルWeb UIのURL。
    """
    yield from _serve_app(
        create_app(
            git_capability=GitCapability(status="missing"),
            initial_settings_path=tmp_path / "settings.sqlite3",
        )
    )


def _serve_app(app: FastAPI) -> Iterator[LiveServer]:
    """指定したFastAPIアプリを一時ポートで起動する。

    Args:
        app: e2eテスト対象のFastAPIアプリ。

    Yields:
        PlaywrightからアクセスするローカルWeb UIのURL。
    """
    host = "127.0.0.1"
    port = _find_unused_port(host)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        access_log=False,
        lifespan="off",
        log_level="warning",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)

    thread.start()
    base_url = f"http://{host}:{port}"
    _wait_until_ready(base_url)
    try:
        yield LiveServer(url=base_url)
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.fixture()
def e2e_artifact_dir() -> Path:
    """e2eテストが生成するスクリーンショットや一時DBの保存先を返す。

    Args:
        なし。

    Returns:
        e2e成果物を保存するディレクトリ。
    """
    artifact_dir = Path("test-results") / "e2e"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    return artifact_dir


def _find_unused_port(host: str) -> int:
    """OSから一時的に利用可能なTCPポート番号を取得する。

    Args:
        host: bind対象のホスト名。

    Returns:
        利用可能なTCPポート番号。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _wait_until_ready(base_url: str) -> None:
    """ローカルWeb UIがHTTPリクエストを受け付けるまで待機する。

    Args:
        base_url: 待機対象のローカルWeb UI URL。

    Raises:
        RuntimeError: タイムアウトまでにWeb UIが起動しない場合。
    """
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            with urlopen(base_url, timeout=0.2) as response:
                if response.status == 200:
                    return
        # Windows runnerでは接続後の初回応答が0.2秒を超えることがある。
        # 単発の応答タイムアウトも起動失敗と断定せず、全体期限まで再試行する。
        except (TimeoutError, URLError):
            time.sleep(0.1)
    raise RuntimeError(f"Timed out waiting for e2e server: {base_url}")
