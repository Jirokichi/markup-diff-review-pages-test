"""全体設定のテストを実際の利用者データから分離する。"""

from pathlib import Path
import pytest
from markup_diff_review import settings_repository


@pytest.fixture(autouse=True)
def isolated_application_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tmp_pathへ設定を分離し、monkeypatchで各テストの既定保存先を固定する。"""
    monkeypatch.setattr(
        settings_repository,
        "default_settings_path",
        lambda: tmp_path / "settings.sqlite3",
    )
