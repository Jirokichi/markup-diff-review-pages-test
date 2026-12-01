"""Playwright e2eテスト基盤の起動待機を検証する。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_e2e_conftest() -> ModuleType:
    """e2e fixtureをpytestのimport pathに依存せず読み込む。

    Args:
        なし。

    Returns:
        読み込んだe2e conftestモジュール。

    Raises:
        RuntimeError: モジュール仕様またはloaderを作成できない場合。
    """
    module_path = PROJECT_ROOT / "tests/e2e/conftest.py"
    module_name = "markup_diff_review_test_e2e_conftest"
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"e2e conftestを読み込めない: {module_path}")
    module = importlib.util.module_from_spec(spec)
    # dataclassが型情報を解決できるよう、実行前にモジュールを登録する。
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_wait_until_ready_retries_response_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP接続後の応答タイムアウトを起動期限内で再試行する。"""
    e2e_conftest = _load_e2e_conftest()
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = 200
    attempts = 0

    def fake_urlopen(url: str, *, timeout: float) -> MagicMock:
        """初回だけWindows CIで発生した応答タイムアウトを再現する。

        Args:
            url: 起動確認対象のURL。
            timeout: HTTP応答の待機秒数。

        Returns:
            2回目の起動確認で成功するHTTP応答。

        Raises:
            TimeoutError: 初回の起動確認を再現する場合。
        """
        nonlocal attempts
        del url, timeout
        attempts += 1
        if attempts == 1:
            raise TimeoutError("simulated slow response")
        return response

    monkeypatch.setattr(e2e_conftest, "urlopen", fake_urlopen)
    monkeypatch.setattr(e2e_conftest.time, "sleep", lambda _seconds: None)

    e2e_conftest._wait_until_ready("http://127.0.0.1:8000")

    assert attempts == 2
