"""WebサービスのOS非依存な単一起動制御を検証する。"""

import multiprocessing
from pathlib import Path
from typing import Any

import pytest

from markup_diff_review import single_instance
from markup_diff_review.single_instance import (
    WebServiceAlreadyRunningError,
    WebServiceInstanceLock,
)


def _hold_web_service_lock(
    lock_path: str,
    ready_event: Any,
    release_event: Any,
) -> None:
    """別プロセスでロックを保持し、親プロセスの解放指示を待つ。

    Args:
        lock_path: 取得するロックファイルパス。
        ready_event: ロック取得完了を親へ通知するイベント。
        release_event: 親からの解放指示を受け取るイベント。
    """
    lock = WebServiceInstanceLock(Path(lock_path))
    lock.acquire()
    try:
        ready_event.set()
        release_event.wait(timeout=10)
    finally:
        lock.release()


@pytest.mark.scenario("ADR-SC-023")
def test_adr_sc_023_allows_only_one_web_service_process(tmp_path: Path) -> None:
    """ADR-SC-023: 別プロセスが保持するWebサービスロックを取得できない。"""
    lock_path = tmp_path / "web-service.lock"
    process_context = multiprocessing.get_context("spawn")
    ready_event = process_context.Event()
    release_event = process_context.Event()
    holder = process_context.Process(
        target=_hold_web_service_lock,
        args=(str(lock_path), ready_event, release_event),
    )
    second = WebServiceInstanceLock(lock_path)

    holder.start()
    try:
        assert ready_event.wait(timeout=10)
        with pytest.raises(WebServiceAlreadyRunningError):
            second.acquire()
    finally:
        release_event.set()
        holder.join(timeout=10)
        if holder.is_alive():
            holder.terminate()
            holder.join(timeout=5)

    assert holder.exitcode == 0
    second.acquire()
    second.release()


@pytest.mark.scenario("ADR-SC-023")
def test_adr_sc_023_releases_lock_after_failure(tmp_path: Path) -> None:
    """ADR-SC-023: Webサービスの例外終了後にロックを再取得できる。"""
    lock_path = tmp_path / "web-service.lock"

    with pytest.raises(RuntimeError, match="server failed"):
        with WebServiceInstanceLock(lock_path):
            raise RuntimeError("server failed")

    recovered = WebServiceInstanceLock(lock_path)
    recovered.acquire()
    recovered.release()
    assert lock_path.exists()


@pytest.mark.scenario("ADR-SC-023")
def test_adr_sc_023_uses_per_user_lock_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-023: OSごとに同一利用者で安定したロックパスを選択する。"""
    monkeypatch.setattr(single_instance.sys, "platform", "linux")
    monkeypatch.setattr(single_instance.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(single_instance.os, "getuid", lambda: 1001, raising=False)

    first_user_path = single_instance.default_web_service_lock_path()
    monkeypatch.setattr(single_instance.os, "getuid", lambda: 1002, raising=False)
    second_user_path = single_instance.default_web_service_lock_path()

    assert first_user_path == tmp_path / "markup-diff-review-web-service-1001.lock"
    assert second_user_path == tmp_path / "markup-diff-review-web-service-1002.lock"

    local_app_data = tmp_path / "local-app-data"
    monkeypatch.setattr(single_instance.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))

    assert single_instance.default_web_service_lock_path() == (
        local_app_data / "Markup Diff Review" / single_instance.LOCK_FILE_NAME
    )
