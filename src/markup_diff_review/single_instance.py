"""Webサービスを同一OSユーザーにつき1プロセスへ制限する。"""

from __future__ import annotations

import errno
import os
from pathlib import Path
import sys
import tempfile
from types import TracebackType
from typing import BinaryIO

LOCK_FILE_NAME = "markup-diff-review-web-service.lock"
_LOCK_CONTENTION_ERRNOS = frozenset((errno.EACCES, errno.EAGAIN, errno.EDEADLK))
_WINDOWS_LOCK_CONTENTION_CODES = frozenset((33, 36))


class WebServiceAlreadyRunningError(RuntimeError):
    """既存Webサービスが排他ロックを保持していることを表す。"""


class WebServiceInstanceLock:
    """Webサービスのライフサイクル中にOS標準の排他ロックを保持する。"""

    def __init__(self, path: Path | None = None) -> None:
        """ロックファイルパスを初期化する。

        Args:
            path: テストなどで既定値を置き換えるロックファイルパス。
        """
        self.path = path or default_web_service_lock_path()
        self._handle: BinaryIO | None = None

    def acquire(self) -> None:
        """非ブロッキング排他ロックを取得する。

        Args:
            なし。

        Raises:
            RuntimeError: 同じインスタンスでロックを二重取得した場合。
            WebServiceAlreadyRunningError: 別プロセスがロックを保持している場合。
            OSError: ロック競合以外のファイル操作に失敗した場合。
        """
        if self._handle is not None:
            raise RuntimeError("Webサービス単一起動ロックは取得済みである。")

        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        handle = os.fdopen(descriptor, "r+b", buffering=0)
        try:
            _lock_file(handle)
        except OSError as exc:
            handle.close()
            if _is_lock_contention(exc):
                raise WebServiceAlreadyRunningError(str(self.path)) from None
            raise
        self._handle = handle

    def release(self) -> None:
        """保持中の排他ロックとファイルハンドルを解放する。

        Args:
            なし。
        """
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            _unlock_file(handle)
        finally:
            handle.close()

    def __enter__(self) -> WebServiceInstanceLock:
        """コンテキスト開始時に排他ロックを取得する。

        Returns:
            ロックを取得した自身。
        """
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """コンテキスト終了時に排他ロックを解放する。

        Args:
            exc_type: 発生した例外型。例外がなければNone。
            exc_value: 発生した例外。例外がなければNone。
            traceback: 発生した例外のtraceback。例外がなければNone。
        """
        self.release()


def default_web_service_lock_path() -> Path:
    """同一OSユーザーで共有するWebサービスロックパスを返す。

    Returns:
        WindowsではLOCALAPPDATA配下、POSIXではユーザーID付き一時パス。
    """
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base_directory = (
            Path(local_app_data) if local_app_data else Path(tempfile.gettempdir())
        )
        return base_directory / "Markup Diff Review" / LOCK_FILE_NAME

    get_user_id = getattr(os, "getuid", None)
    user_suffix = f"-{get_user_id()}" if callable(get_user_id) else ""
    lock_name = f"markup-diff-review-web-service{user_suffix}.lock"
    return Path(tempfile.gettempdir()) / lock_name


def _lock_file(handle: BinaryIO) -> None:
    """実行OSの非ブロッキング排他ロックを取得する。

    Args:
        handle: ロック対象のバイナリファイルハンドル。

    Raises:
        OSError: ロック競合またはOSファイルロックに失敗した場合。
    """
    if os.name == "nt":
        import msvcrt

        # msvcrt.lockingは1バイト以上の領域を必要とする。
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return

    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(handle: BinaryIO) -> None:
    """実行OSの排他ロックを解放する。

    Args:
        handle: ロックを保持するバイナリファイルハンドル。
    """
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _is_lock_contention(exc: OSError) -> bool:
    """OSエラーが既存プロセスとのロック競合か判定する。

    Args:
        exc: ファイルロックAPIが送出したOSエラー。

    Returns:
        ロック競合として扱う場合はTrue。
    """
    return (
        exc.errno in _LOCK_CONTENTION_ERRNOS
        or getattr(exc, "winerror", None) in _WINDOWS_LOCK_CONTENTION_CODES
    )
