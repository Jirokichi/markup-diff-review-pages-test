"""Windows GUI exeのトレイ操作とUvicornの起動・正常終了を統合する。"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any
import webbrowser

import uvicorn

from markup_diff_review.logging_config import get_logger
from markup_diff_review.win32_tray import Win32Tray, verify_native_tray

TRAY_TITLE = "Markup Diff Review"
SERVER_POLL_SECONDS = 0.05
SERVER_SHUTDOWN_TIMEOUT_SECONDS = 10.0
FORCED_SHUTDOWN_TIMEOUT_SECONDS = 2.0
LOGGER = get_logger(__name__)


def should_use_windows_tray() -> bool:
    """現在の実行形態がWindowsのコンソールなしPyInstaller成果物か返す。"""
    return (
        sys.platform == "win32"
        and bool(getattr(sys, "frozen", False))
        and sys.stdout is None
    )


def verify_windows_tray_dependencies() -> None:
    """配布物のWin32 APIと静的ICOを常駐せず自己診断する。"""
    verify_native_tray()


def run_windows_tray_server(
    app: Any,
    *,
    host: str,
    port: int,
    local_url: str,
    log_file: Path,
    open_browser: bool,
) -> None:
    """Uvicornをワーカースレッドで動かし、トレイから正常終了する。

    Args:
        app: Uvicornで提供するASGIアプリケーション。
        host: Web UIをbindするホスト。
        port: Web UIをbindするポート番号。
        local_url: 利用者のブラウザで開くローカルURL。
        log_file: トレイメニューから開く設定済みログファイル。
        open_browser: サーバー準備完了後にブラウザを自動で開く場合はTrue。
    """
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None))
    server_finished = threading.Event()
    exit_requested = threading.Event()
    server_errors: list[BaseException] = []

    def open_web_ui() -> None:
        """既定ブラウザでWeb UIを開き、起動失敗はログへ記録する。"""
        try:
            LOGGER.info("Opening browser from Windows tray url=%s", local_url)
            webbrowser.open(local_url)
        except Exception:
            LOGGER.exception(
                "Failed to open browser from Windows tray url=%s", local_url
            )

    def open_log() -> None:
        """関連付けアプリでログを開き、失敗時もWebサービスを継続する。"""
        try:
            LOGGER.info("Opening log file from Windows tray path=%s", log_file)
            _open_log_file(log_file)
        except Exception:
            LOGGER.exception(
                "Failed to open log file from Windows tray path=%s", log_file
            )

    def request_exit() -> None:
        """冪等な停止要求を記録し、サーバー終了までアイコンを保つ。"""
        if not exit_requested.is_set():
            LOGGER.info("Windows tray exit requested")
            exit_requested.set()
        server.should_exit = True

    icon = Win32Tray(
        title=TRAY_TITLE,
        open_web_ui=open_web_ui,
        open_log=open_log,
        request_exit=request_exit,
    )

    def serve() -> None:
        """Uvicornの起動失敗・異常終了を監視側と呼出元へ通知する。"""
        try:
            # Proactorの接続リセットによるdetach漏れと終了待ちを避ける。
            # 専用loopをこのスレッドだけで所有し、global policyは変更しない。
            with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                LOGGER.info("Windows tray web server event loop=SelectorEventLoop")
                runner.run(server.serve())
        except BaseException as exc:
            server_errors.append(exc)
        finally:
            # Runnerによるloop・generator・executorの解放後にだけ停止を通知する。
            server_finished.set()

    def monitor_server() -> None:
        """準備後のブラウザ起動と、停止期限・アイコン終了を監視する。"""
        browser_handled = False
        shutdown_started: float | None = None
        try:
            while not server_finished.wait(SERVER_POLL_SECONDS):
                if server.started and not browser_handled:
                    browser_handled = True
                    LOGGER.info("Windows tray web server started url=%s", local_url)
                    if open_browser and not exit_requested.is_set():
                        open_web_ui()
                if not exit_requested.is_set():
                    continue
                if shutdown_started is None:
                    shutdown_started = time.monotonic()
                elapsed = time.monotonic() - shutdown_started
                if elapsed >= SERVER_SHUTDOWN_TIMEOUT_SECONDS:
                    if not server.force_exit:
                        LOGGER.warning("Forcing Windows tray web server shutdown")
                        server.force_exit = True
                    if elapsed >= (
                        SERVER_SHUTDOWN_TIMEOUT_SECONDS
                        + FORCED_SHUTDOWN_TIMEOUT_SECONDS
                    ):
                        server_errors.append(
                            RuntimeError(
                                "WindowsタスクトレイのWebサーバーを終了できない。"
                            )
                        )
                        break
        except BaseException as exc:
            server_errors.append(exc)
        finally:
            if server_finished.is_set():
                LOGGER.info("Windows tray web server stopped")
            else:
                LOGGER.error("Windows tray monitor stopped before web server exit")
            icon.stop()

    server_thread = threading.Thread(
        target=serve,
        name="markup-diff-review-server",
        daemon=True,
    )
    monitor_thread = threading.Thread(
        target=monitor_server,
        name="markup-diff-review-server-monitor",
        daemon=True,
    )

    def setup_tray() -> None:
        """トレイ初期化成功後にだけサーバーと監視スレッドを開始する。"""
        server_thread.start()
        monitor_thread.start()

    LOGGER.info("Windows tray icon starting")
    try:
        icon.run(setup=setup_tray)
    finally:
        # 監視スレッド開始の途中失敗でも、開始済みサーバーを必ず回収する。
        request_exit()
        if server_thread.ident is not None:
            server_thread.join(SERVER_SHUTDOWN_TIMEOUT_SECONDS)
            if server_thread.is_alive():
                server.force_exit = True
                server_thread.join(FORCED_SHUTDOWN_TIMEOUT_SECONDS)
        if monitor_thread.ident is not None:
            monitor_thread.join(FORCED_SHUTDOWN_TIMEOUT_SECONDS)
        icon.stop()
        LOGGER.info("Windows tray icon stopped")

    if server_thread.is_alive():
        raise RuntimeError("WindowsタスクトレイのWebサーバーを終了できない。")
    if server_errors:
        error = server_errors[0]
        if isinstance(error, Exception):
            raise error
        raise RuntimeError(
            "WindowsタスクトレイのWebサーバー起動に失敗した。"
        ) from error


def _open_log_file(log_file: Path) -> None:
    """Windowsの関連付けアプリケーションでログファイルを開く。

    Args:
        log_file: 開くログファイル。UnicodeのままOSへ渡す。
    """
    start_file = getattr(os, "startfile", None)
    if not callable(start_file):
        raise OSError("Windowsのファイル起動APIを利用できない。")
    start_file(str(log_file))
