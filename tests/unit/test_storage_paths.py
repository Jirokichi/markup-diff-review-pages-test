"""配布形態別の既定保存先を検証するテストである。"""

from pathlib import Path

import pytest

from markup_diff_review import storage_paths


@pytest.mark.scenario("ADR-SC-041")
def test_adr_sc_041_uses_local_app_data_for_msix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-041: MSIXではDBとログをLOCALAPPDATAへ保存する。"""
    monkeypatch.setattr(storage_paths.sys, "platform", "win32")
    monkeypatch.setattr(
        storage_paths,
        "_get_current_package_full_name_status",
        lambda: storage_paths.ERROR_INSUFFICIENT_BUFFER,
    )
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    expected_directory = tmp_path / storage_paths.APP_DATA_DIRECTORY_NAME
    assert storage_paths.is_msix_packaged() is True
    assert storage_paths.default_db_path() == expected_directory / "review.sqlite3"
    assert storage_paths.default_log_path() == (
        expected_directory / "markup-diff-review.log"
    )


@pytest.mark.scenario("ADR-SC-041")
def test_adr_sc_041_keeps_relative_defaults_outside_msix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-041: 未パッケージ実行では従来の相対既定値を維持する。"""
    monkeypatch.setattr(storage_paths.sys, "platform", "win32")
    monkeypatch.setattr(
        storage_paths,
        "_get_current_package_full_name_status",
        lambda: storage_paths.APPMODEL_ERROR_NO_PACKAGE,
    )

    assert storage_paths.is_msix_packaged() is False
    assert storage_paths.default_db_path() == Path("review.sqlite3")
    assert storage_paths.default_log_path() == Path("markup-diff-review.log")


@pytest.mark.scenario("ADR-SC-041")
def test_adr_sc_041_requires_local_app_data_for_msix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-041: MSIXでLOCALAPPDATAを解決できない場合は書き込みを開始しない。"""
    monkeypatch.setattr(storage_paths.sys, "platform", "win32")
    monkeypatch.setattr(
        storage_paths,
        "_get_current_package_full_name_status",
        lambda: storage_paths.ERROR_INSUFFICIENT_BUFFER,
    )
    monkeypatch.delenv("LOCALAPPDATA", raising=False)

    with pytest.raises(RuntimeError, match="LOCALAPPDATA"):
        storage_paths.default_db_path()
