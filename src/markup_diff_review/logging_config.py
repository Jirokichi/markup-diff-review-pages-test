"""Markup Diff Reviewのログ設定を集約する。"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from markup_diff_review.storage_paths import default_log_path

DEFAULT_LOG_FILE = default_log_path()


def get_logger(name: str) -> logging.Logger:
    """モジュール用loggerを返す。

    Args:
        name: logger名。通常は呼び出し元モジュールの`__name__`。

    Returns:
        指定名のlogger。
    """
    return logging.getLogger(name)


def configure_file_logging(log_file: Path) -> Path:
    """ファイルログ出力を設定する。

    Args:
        log_file: ログファイルの出力先。

    Returns:
        絶対パス化したログファイル。
    """
    resolved_log_file = log_file.expanduser().resolve()
    resolved_log_file.parent.mkdir(parents=True, exist_ok=True)
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    for handler in tuple(root_logger.handlers):
        if getattr(handler, "_adr_file_handler", False):
            root_logger.removeHandler(handler)
            handler.close()
    file_handler = RotatingFileHandler(
        resolved_log_file,
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler._adr_file_handler = True  # type: ignore[attr-defined]
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] %(message)s",
        )
    )
    root_logger.addHandler(file_handler)
    for logger_name in (
        "markup_diff_review",
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
    ):
        logging.getLogger(logger_name).setLevel(logging.INFO)
    get_logger(__name__).info("File logging configured path=%s", resolved_log_file)
    return resolved_log_file
