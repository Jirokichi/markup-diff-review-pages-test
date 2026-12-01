"""HTML一覧比較シナリオを検証するテストである。"""

from pathlib import Path

import pytest

from markup_diff_review.scanner import scan_sites


@pytest.mark.scenario("ADR-SC-001")
def test_adr_sc_001_matches_html_paths_by_relative_path(tmp_path: Path) -> None:
    """ADR-SC-001: old/new配下のHTMLを相対パスで突き合わせられることを検証する。"""
    old_site = tmp_path / "old-site"
    new_site = tmp_path / "new-site"
    (old_site / "component").mkdir(parents=True)
    (new_site / "component").mkdir(parents=True)
    (old_site / "component" / "common.html").write_text("<html>old</html>")
    (new_site / "component" / "common.html").write_text("<html>new</html>")
    (old_site / "component" / "deleted.html").write_text("<html>old only</html>")
    (new_site / "component" / "added.html").write_text("<html>new only</html>")
    (new_site / "component" / "ignored.txt").write_text("not html")

    pages = scan_sites(old_site, new_site)

    assert [(page.relative_path, page.presence) for page in pages] == [
        ("component/added.html", "added"),
        ("component/common.html", "common"),
        ("component/deleted.html", "deleted"),
    ]
    added_page, common_page, deleted_page = pages
    assert added_page.old_path is None
    assert added_page.new_path == new_site / "component" / "added.html"
    assert common_page.old_path == old_site / "component" / "common.html"
    assert common_page.new_path == new_site / "component" / "common.html"
    assert deleted_page.old_path == old_site / "component" / "deleted.html"
    assert deleted_page.new_path is None
