"""ログ設定モジュールを検証するテストである。"""

import logging
from pathlib import Path

import pytest

from markup_diff_review.logging_config import configure_file_logging, get_logger


@pytest.mark.scenario("ADR-SC-006")
def test_adr_sc_006_configures_file_logging_from_custom_module(
    tmp_path: Path,
) -> None:
    """ADR-SC-006: 専用モジュールからファイルログを設定できることを検証する。"""
    log_file = tmp_path / "markup-diff-review.log"

    resolved_log_file = configure_file_logging(log_file)
    get_logger("markup_diff_review.tests.logging_config").info("logging test")
    for handler in logging.getLogger().handlers:
        handler.flush()

    assert resolved_log_file == log_file.resolve()
    assert log_file.exists()
    assert "logging test" in log_file.read_text(encoding="utf-8")
