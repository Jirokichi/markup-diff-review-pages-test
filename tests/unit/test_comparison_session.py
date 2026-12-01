"""Git管理AsciiDoc比較セッションの破棄規則を検証する。"""

from __future__ import annotations

from pathlib import Path

import pytest

from markup_diff_review import comparison_session
from markup_diff_review.comparison_session import ComparisonSessionStore
from markup_diff_review.git_asciidoc import GitComparisonSnapshot


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_expires_limits_and_closes_sessions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-010: 最大数、TTL、明示終了で一時セッションを破棄する。"""
    now = 100.0
    monkeypatch.setattr(comparison_session, "monotonic", lambda: now)
    store = ComparisonSessionStore(max_sessions=1, ttl_seconds=10)
    first = _snapshot(tmp_path / "first")
    first_session = store.create(
        first,
        source_file=tmp_path / "first.adoc",
        relative_html_path="first.html",
    )
    second = _snapshot(tmp_path / "second")
    second_session = store.create(
        second,
        source_file=tmp_path / "second.adoc",
        relative_html_path="second.html",
    )
    assert not first.temporary_root.exists()
    assert store.get(first_session.session_id) is None
    assert store.get(second_session.session_id) is not None

    now = 111.0
    assert store.get(second_session.session_id) is None
    assert not second.temporary_root.exists()

    third = _snapshot(tmp_path / "third")
    store.create(
        third,
        source_file=tmp_path / "third.adoc",
        relative_html_path="third.html",
    )
    store.close()
    assert not third.temporary_root.exists()


def _snapshot(root: Path) -> GitComparisonSnapshot:
    """セッションストア用の最小スナップショットを作る。

    Args:
        root: 一時ルート。

    Returns:
        テスト用スナップショット。
    """
    head_root = root / "head"
    current_root = root / "current"
    head_root.mkdir(parents=True)
    current_root.mkdir()
    return GitComparisonSnapshot(
        temporary_root=root,
        head_root=head_root,
        current_root=current_root,
        repository_root=root,
        relative_source=Path("guide.adoc"),
        head_commit="a" * 40,
        source_exists_at_head=True,
    )
