"""配布形態に応じた利用者データの既定保存先を提供する。"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys

APP_DATA_DIRECTORY_NAME = "Markup Diff Review"
DEFAULT_DB_FILE_NAME = "review.sqlite3"
DEFAULT_SETTINGS_FILE_NAME = "settings.sqlite3"
DEFAULT_LOG_FILE_NAME = "markup-diff-review.log"
ERROR_INSUFFICIENT_BUFFER = 122
APPMODEL_ERROR_NO_PACKAGE = 15700


def default_db_path() -> Path:
    """コメントDBの既定パスを返す。

    Returns:
        MSIX起動時はLOCALAPPDATA配下、それ以外は従来の相対パス。
    """
    return _default_user_data_directory() / DEFAULT_DB_FILE_NAME


def default_settings_path() -> Path:
    """起動ディレクトリに依存しない全体設定DBの固定保存先を返す。

    Args:
        なし。

    Returns:
        OSの利用者専用領域内のsettings.sqlite3。

    Raises:
        RuntimeError: WindowsのLOCALAPPDATAを解決できない場合。
    """
    # exe・MSIX・ソース起動で同じ全体設定を利用する。
    if sys.platform == "win32":
        directory = os.environ.get("LOCALAPPDATA")
        if not directory:
            raise RuntimeError("全体設定の保存先LOCALAPPDATAを解決できない。")
        root = Path(directory) / APP_DATA_DIRECTORY_NAME
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / APP_DATA_DIRECTORY_NAME
    else:
        directory = os.environ.get("XDG_CONFIG_HOME", "")
        config_root = (
            Path(directory)
            if directory and Path(directory).is_absolute()
            else Path.home() / ".config"
        )
        root = config_root / "markup-diff-review"
    return root / DEFAULT_SETTINGS_FILE_NAME


def default_log_path() -> Path:
    """ログファイルの既定パスを返す。

    Returns:
        MSIX起動時はLOCALAPPDATA配下、それ以外は従来の相対パス。
    """
    return _default_user_data_directory() / DEFAULT_LOG_FILE_NAME


def is_msix_packaged() -> bool:
    """現在のWindowsプロセスがパッケージIdentityを持つか返す。

    Returns:
        MSIX等のパッケージプロセスであればTrue。
    """
    if sys.platform != "win32":
        return False
    status = _get_current_package_full_name_status()
    return status in {0, ERROR_INSUFFICIENT_BUFFER}


def _default_user_data_directory() -> Path:
    """配布形態に応じた利用者データディレクトリを返す。

    Raises:
        RuntimeError: MSIX起動時にLOCALAPPDATAを解決できない場合。

    Returns:
        MSIXでは利用者専用ディレクトリ、それ以外ではカレントディレクトリ。
    """
    if not is_msix_packaged():
        return Path()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("MSIXの利用者データ保存先LOCALAPPDATAを解決できない。")
    return Path(local_app_data) / APP_DATA_DIRECTORY_NAME


def _get_current_package_full_name_status() -> int:
    """GetCurrentPackageFullNameの初回呼び出し結果を返す。

    Returns:
        Win32 APIの終了コード。APIを利用できない場合は非パッケージ扱いの値。
    """
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        get_package_name = kernel32.GetCurrentPackageFullName
        package_name_length = ctypes.c_uint32(0)
        return int(get_package_name(ctypes.byref(package_name_length), None))
    except (AttributeError, OSError):
        return APPMODEL_ERROR_NO_PACKAGE
