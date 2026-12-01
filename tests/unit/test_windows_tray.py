"""WindowsトレイとUvicornの停止順序・障害時の後始末を検証する。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
import socket
import struct
import threading
import time
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
import pytest
from starlette.responses import Response

from markup_diff_review import windows_tray


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> Any:
    """monkeypatchでサーバー・トレイを接続し、実スレッドの状態を記録する。"""
    state = SimpleNamespace(
        ready=threading.Event(),
        finished=threading.Event(),
        release=threading.Event(),
        browser_called=threading.Event(),
        tick=threading.Event(),
        urls=[],
        logs=[],
        failure=None,
        mode="normal",
        behavior=lambda icon: None,
    )

    class Server:
        """停止フラグとテスト用ゲートで動くサーバーである。"""

        def __init__(self, config: Any) -> None:
            """configと起動・停止フラグを保持する。

            Args:
                config: Uvicorn設定。
            """
            self.started = False
            self.should_exit = False
            self.force_exit = False
            state.server = self

        def run(self) -> None:
            """障害または正常停止を再現し、終了を必ず通知する。"""
            state.worker = threading.current_thread()
            try:
                if state.failure is not None:
                    raise state.failure
                if state.mode != "early":
                    self.started = True
                    state.ready.set()
                while not (
                    self.force_exit if state.mode == "force" else self.should_exit
                ):
                    state.tick.wait(0.001)
                if state.mode in {"hold", "never"}:
                    assert state.release.wait(2)
            finally:
                state.finished.set()

        async def serve(self) -> None:
            """実行中のloopと所有スレッドを記録して同じ停止条件を使う。"""
            state.loop = asyncio.get_running_loop()
            state.loop_thread = threading.current_thread()
            self.run()

    class Icon:
        """トレイcallbackを実行し、監視スレッドからの停止を待つ。"""

        def __init__(self, **callbacks: Any) -> None:
            """callbacksを公開し、停止時のサーバー状態を記録する。

            Args:
                callbacks: title、open_web_ui、open_log、request_exit。
            """
            self.callbacks = callbacks
            self.stopped = threading.Event()
            self.stop_states: list[bool] = []
            state.icon = self

        def run(self, *, setup: Any) -> None:
            """setup後に指定操作を実行し、アイコン停止要求を待つ。

            Args:
                setup: サーバーと監視スレッドの開始callback。
            """
            if state.mode == "initialization":
                raise OSError("tray initialization")
            setup()
            state.behavior(self)
            assert self.stopped.wait(2)

        def stop(self) -> None:
            """停止要求時にサーバー終了済みであるかを記録する。"""
            self.stop_states.append(state.finished.is_set())
            self.stopped.set()

    def browser(url: str) -> bool:
        """urlと呼出時の起動状態を記録する。

        Args:
            url: 開くローカルWeb UI。
        """
        assert state.server.started
        state.urls.append(url)
        state.browser_called.set()
        return True

    monkeypatch.setattr(windows_tray.uvicorn, "Config", lambda *args, **kwargs: None)
    monkeypatch.setattr(windows_tray.uvicorn, "Server", Server)
    monkeypatch.setattr(windows_tray, "Win32Tray", Icon)
    monkeypatch.setattr(windows_tray, "SERVER_POLL_SECONDS", 0.001)
    monkeypatch.setattr(windows_tray.webbrowser, "open", browser)
    monkeypatch.setattr(
        windows_tray, "_open_log_file", lambda path: state.logs.append(path)
    )
    return state


def _run(*, auto: bool = True) -> None:
    """autoのブラウザ設定で本物のトレイ・サーバー制御を起動する。

    Args:
        auto: 自動ブラウザ起動の有効状態。
    """
    windows_tray.run_windows_tray_server(
        object(),
        host="127.0.0.1",
        port=8765,
        local_url="http://127.0.0.1:8765",
        log_file=Path("日本語 空白 𠮷/レビュー.log"),
        open_browser=auto,
    )


@pytest.mark.scenario("ADR-SC-024")
def test_adr_sc_024_detects_windows_packaged_gui_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-024: WindowsコンソールなしPyInstaller成果物だけを判定する。"""
    monkeypatch.setattr(windows_tray.sys, "platform", "win32")
    monkeypatch.setattr(windows_tray.sys, "frozen", True, raising=False)
    monkeypatch.setattr(windows_tray.sys, "stdout", None)
    assert windows_tray.should_use_windows_tray()
    monkeypatch.setattr(windows_tray.sys, "stdout", SimpleNamespace())
    assert not windows_tray.should_use_windows_tray()
    monkeypatch.setattr(windows_tray.sys, "stdout", None)
    monkeypatch.setattr(windows_tray.sys, "frozen", False, raising=False)
    assert not windows_tray.should_use_windows_tray()
    monkeypatch.setattr(windows_tray.sys, "frozen", True, raising=False)
    monkeypatch.setattr(windows_tray.sys, "platform", "darwin")
    assert not windows_tray.should_use_windows_tray()


@pytest.mark.scenario("ADR-SC-024")
def test_adr_sc_024_packaged_runtime_check_loads_tray_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-024: 配布物の自己診断をWin32 API・静的ICOの検査へ委譲する。"""
    checked = []
    monkeypatch.setattr(
        windows_tray, "verify_native_tray", lambda: checked.append(True)
    )
    windows_tray.verify_windows_tray_dependencies()
    assert checked == [True]


@pytest.mark.scenario("ADR-SC-024")
@pytest.mark.parametrize("auto", [True, False])
def test_adr_sc_024_runs_server_with_tray_menu_and_graceful_exit(
    harness: Any, auto: bool
) -> None:
    """ADR-SC-024: 自動起動設定autoと手動メニュー・Unicodeログを維持する。"""

    def operate(icon: Any) -> None:
        """iconの既定動作・ログ・終了を実行する。

        Args:
            icon: サーバー制御へ接続したトレイ。
        """
        assert harness.ready.wait(1)
        if auto:
            assert harness.browser_called.wait(1)
        icon.callbacks["open_web_ui"]()
        icon.callbacks["open_log"]()
        icon.callbacks["request_exit"]()

    harness.behavior = operate
    _run(auto=auto)
    assert harness.urls == ["http://127.0.0.1:8765"] * (2 if auto else 1)
    assert harness.logs == [Path("日本語 空白 𠮷/レビュー.log")]
    assert harness.icon.callbacks["title"] == windows_tray.TRAY_TITLE
    assert all(harness.icon.stop_states)
    assert not harness.server.force_exit
    assert not harness.worker.is_alive()


@pytest.mark.scenario("ADR-SC-024")
@pytest.mark.parametrize("failure", [RuntimeError("server failed"), SystemExit(1)])
def test_adr_sc_024_stops_tray_when_server_fails(
    harness: Any, failure: BaseException
) -> None:
    """ADR-SC-024: 起動時のfailureで停止し、SystemExitも呼出元の例外へ変換する。"""
    harness.failure = failure
    with pytest.raises(RuntimeError):
        _run()
    assert all(harness.icon.stop_states)
    assert harness.urls == []
    assert not harness.worker.is_alive()


@pytest.mark.scenario("ADR-SC-024")
@pytest.mark.parametrize("mode", ["hold", "early", "actions_fail"])
def test_adr_sc_024_exit_waits_for_server_and_handles_failures(
    harness: Any,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """ADR-SC-024: 停止中のアイコン保持・終了連打・起動直後と操作失敗modeを確認する。"""
    harness.mode = mode
    if mode == "actions_fail":

        def fail(*args: Any) -> None:
            """argsの外部アプリ起動に失敗する。

            Args:
                args: ブラウザURLまたはログパス。
            """
            raise OSError("association failed")

        monkeypatch.setattr(windows_tray.webbrowser, "open", fail)
        monkeypatch.setattr(windows_tray, "_open_log_file", fail)

    def operate(icon: Any) -> None:
        """iconから終了を繰り返し要求し、完了前に消去されないことを確認する。

        Args:
            icon: サーバー制御へ接続したトレイ。
        """
        if mode != "early":
            assert harness.ready.wait(1)
        if mode == "actions_fail":
            icon.callbacks["open_web_ui"]()
            icon.callbacks["open_log"]()
            assert not harness.finished.is_set()
        icon.callbacks["request_exit"]()
        icon.callbacks["request_exit"]()
        if mode == "hold":
            assert not icon.stopped.wait(0.02)
            harness.release.set()

    harness.behavior = operate
    _run(auto=False)
    assert all(harness.icon.stop_states)
    assert harness.finished.is_set() and not harness.worker.is_alive()
    assert harness.urls == []


@pytest.mark.scenario("ADR-SC-024")
@pytest.mark.parametrize("mode", ["force", "never", "partial", "initialization"])
def test_adr_sc_024_shutdown_timeout_and_partial_start(
    harness: Any,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """ADR-SC-024: 停止期限超過と初期化・監視開始の途中失敗modeで後始末する。"""
    harness.mode = mode
    harness.behavior = lambda icon: icon.callbacks["request_exit"]()
    monkeypatch.setattr(windows_tray, "SERVER_SHUTDOWN_TIMEOUT_SECONDS", 0.02)
    # force成功の検証ではWindowsの実スレッドが再スケジュールされる余裕を取る。
    # never等の期限超過ケースは短い上限を維持し、停止不能を必ず検出する。
    monkeypatch.setattr(
        windows_tray,
        "FORCED_SHUTDOWN_TIMEOUT_SECONDS",
        1.0 if mode == "force" else 0.02,
    )
    if mode == "partial":
        start = threading.Thread.start

        def start_or_fail(thread: threading.Thread) -> None:
            """監視threadだけ開始失敗とし、開始済みworkerの後始末を検証する。

            Args:
                thread: 開始しようとするスレッド。
            """
            if thread.name.endswith("server-monitor"):
                raise RuntimeError("monitor start failed")
            start(thread)

        monkeypatch.setattr(threading.Thread, "start", start_or_fail)
    try:
        if mode == "force":
            _run(auto=False)
            assert harness.server.force_exit and all(harness.icon.stop_states)
        else:
            with pytest.raises((OSError, RuntimeError)):
                _run(auto=False)
        if mode == "initialization":
            assert not hasattr(harness, "worker")
    finally:
        harness.release.set()
        if hasattr(harness, "worker"):
            harness.worker.join(1)
            assert not harness.worker.is_alive()


@pytest.mark.scenario("ADR-SC-024")
def test_adr_sc_024_owns_selector_loop_and_closes_it(harness: Any) -> None:
    """ADR-SC-024: harnessの停止後、専用Selectorと所有スレッドを解放する。

    Args:
        harness: サーバーとトレイの操作・スレッドを記録するfixture。
    """
    policy = asyncio.get_event_loop_policy()
    harness.behavior = lambda icon: icon.callbacks["request_exit"]()
    _run(auto=False)
    assert isinstance(harness.loop, asyncio.SelectorEventLoop)
    assert harness.loop.is_closed()
    assert harness.loop_thread is harness.worker
    assert harness.loop_thread is not threading.current_thread()
    assert asyncio.get_event_loop_policy() is policy
    assert not harness.server.force_exit


@pytest.mark.scenario("ADR-SC-024")
def test_adr_sc_024_real_server_exits_after_connection_reset(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """ADR-SC-024: 実HTTPのRSTと未完了接続後もlifespan・loopを正常終了する。

    Args:
        monkeypatch: トレイだけを置換し、Windowsのshutdown例外条件を注入する。
        tmp_path: テスト用ログパスの親ディレクトリ。
    """
    state = SimpleNamespace(shutdown=threading.Event(), port=None, inject=True)
    real_server = windows_tray.uvicorn.Server
    real_shutdown = socket.socket.shutdown

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """appの実行loopとアプリケーション終了完了を記録する。"""
        state.loop = asyncio.get_running_loop()
        state.worker = threading.current_thread()
        yield
        state.shutdown.set()

    app = FastAPI(lifespan=lifespan)

    @app.get("/")
    async def index() -> Response:
        """送信途中でクライアントが切断できる実HTTPレスポンスを返す。"""
        return Response(b"x" * 131072, media_type="application/octet-stream")

    def create_server(config: Any) -> Any:
        """configから実Uvicornを生成し、割当ポートと停止状態を参照可能にする。"""
        state.server = real_server(config)
        return state.server

    def reset_on_server_shutdown(sock: socket.socket, how: int) -> None:
        """sockのshutdown時、Windowsの受理済み接続だけに10054を注入する。"""
        if (
            windows_tray.sys.platform == "win32"
            and state.inject
            and sock.fileno() != -1
            and sock.getsockname()[1] == state.port
        ):
            raise ConnectionResetError(10054, "injected connection reset")
        real_shutdown(sock, how)

    class ControlTray:
        """実UvicornへHTTPを送り、GUI以外の本体停止処理を実行する。"""

        def __init__(self, **callbacks: Any) -> None:
            """callbacksを保持し、監視スレッドからの停止を待てるようにする。"""
            self.callbacks = callbacks
            self.stopped = threading.Event()

        def run(self, *, setup: Any) -> None:
            """setup後にRSTを8回送り、開いた接続を残して終了を要求する。"""
            setup()
            deadline = time.monotonic() + 3
            while not state.server.started:
                assert time.monotonic() < deadline, "Uvicorn did not start"
                self.stopped.wait(0.01)
            state.port = state.server.servers[0].sockets[0].getsockname()[1]
            address = ("127.0.0.1", state.port)
            for _ in range(8):
                with socket.create_connection(address, timeout=2) as client:
                    client.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
                    assert client.recv(1024).startswith(b"HTTP/1.1 200")
                    # Windowsのlingerはushort 2個、POSIXはint 2個である。
                    client.setsockopt(
                        socket.SOL_SOCKET,
                        socket.SO_LINGER,
                        struct.pack(
                            "hh" if windows_tray.sys.platform == "win32" else "ii",
                            1,
                            0,
                        ),
                    )
            with socket.create_connection(address, timeout=2) as idle:
                idle.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n")
                self.callbacks["request_exit"]()
                assert self.stopped.wait(4), "tray did not stop"

        def stop(self) -> None:
            """アプリケーション終了後だけトレイが停止することを確認する。"""
            assert state.shutdown.is_set()
            self.stopped.set()

    monkeypatch.setattr(windows_tray.uvicorn, "Server", create_server)
    monkeypatch.setattr(windows_tray, "Win32Tray", ControlTray)
    monkeypatch.setattr(socket.socket, "shutdown", reset_on_server_shutdown)
    monkeypatch.setattr(windows_tray, "SERVER_SHUTDOWN_TIMEOUT_SECONDS", 2)
    monkeypatch.setattr(windows_tray, "FORCED_SHUTDOWN_TIMEOUT_SECONDS", 0.5)
    try:
        windows_tray.run_windows_tray_server(
            app,
            host="127.0.0.1",
            port=0,
            local_url="http://127.0.0.1",
            log_file=tmp_path / "reset.log",
            open_browser=False,
        )
        assert state.shutdown.is_set()
        assert state.loop.is_closed()
        assert not state.worker.is_alive()
        assert not state.server.force_exit
    finally:
        # 旧Proactor経路への回帰で失敗しても、検証用ワーカーを残さない。
        state.inject = False
        if hasattr(state, "loop") and not state.loop.is_closed():

            def cancel_tasks() -> None:
                """回帰失敗時だけ、専用loop内の待機タスクを中止する。"""
                for task in asyncio.all_tasks():
                    task.cancel()

            state.loop.call_soon_threadsafe(cancel_tasks)
            state.worker.join(2)
