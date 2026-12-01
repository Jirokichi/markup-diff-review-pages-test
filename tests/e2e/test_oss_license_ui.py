"""OSS通知画面の操作と外部通信なしの表示をブラウザーで確認する。"""

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from playwright.sync_api import Page, expect


@pytest.mark.e2e
@pytest.mark.scenario("ADR-SC-048")
@pytest.mark.screen("ADR-UI-007")
def test_adr_sc_048_e2e_opens_local_licenses(
    page: Page,
    live_server: Any,
    e2e_artifact_dir: Path,
    browser_name: str,
) -> None:
    """ADR-SC-048: 入口、Timsortを含む通知本文と外部通信なしを確認する。

    Args:
        page: Playwrightのブラウザーページ。
        live_server: ローカルWeb UIの接続情報。
        e2e_artifact_dir: スクリーンショットの保存先。
        browser_name: 実行ブラウザー名。
    """
    requests = []
    errors = []
    page.on("request", lambda request: requests.append(request.url))
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(live_server.url)
    # 入力画面の右上に一つだけ入口があり、狭幅でも主入力と重ならない。
    header = page.get_by_role("banner")
    license_link = header.get_by_role("link", name="OSSライセンス", exact=True)
    expect(page.get_by_role("link", name="OSSライセンス", exact=True)).to_have_count(1)
    for width in (1366, 760, 390):
        page.set_viewport_size({"width": width, "height": 900})
        expect(license_link).to_be_visible()
        bounds = license_link.bounding_box()
        heading_bounds = header.get_by_role("heading").bounding_box()
        assert bounds is not None and heading_bounds is not None
        assert bounds["width"] >= 44 and bounds["height"] >= 44
        assert bounds["x"] > width / 2
        assert bounds["x"] >= heading_bounds["x"] + heading_bounds["width"]
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.set_viewport_size({"width": 1366, "height": 900})
    tooltip = license_link.locator(".oss-license-tooltip")
    license_link.hover()
    expect(tooltip).to_be_visible()
    page.mouse.move(0, 0)
    expect(tooltip).to_be_hidden()
    # 追加した設定入口の次に、OSS入口へキーボードで移動できる。
    page.get_by_role("link", name="設定", exact=True).focus()
    page.keyboard.press("Tab")
    expect(license_link).to_be_focused()
    expect(tooltip).to_be_visible()
    page.keyboard.press("Enter")
    expect(
        page.get_by_role("heading", name="OSSライセンス", exact=True)
    ).to_be_visible()
    panel = page.get_by_role("region", name="OSSライセンス", exact=True)
    expect(panel).to_be_visible()
    # Windows配布用Python本体の付属通知もローカル画面で確認できる。
    cpython = panel.locator("details").filter(
        has=page.get_by_text("CPython (Windows配布)", exact=True)
    )
    cpython.locator("summary").click()
    expect(cpython.locator("pre").first).to_contain_text(
        "PYTHON SOFTWARE FOUNDATION LICENSE"
    )
    cpython.locator("summary").click()
    # libxml2共通通知と別のMIT通知が、原文のまま表示されることを確認する。
    libxml2 = panel.locator("details").filter(
        has=page.get_by_text("libxml2 (lxml Windows)", exact=True)
    )
    libxml2.locator("summary").click()
    timsort = libxml2.locator("pre").filter(has_text="Christopher Swenson")
    original = (
        Path(__file__).resolve().parents[2]
        / "src/markup_diff_review/licenses/runtime/lxml-native/libxml2/04-timsort.h"
    ).read_text(encoding="utf-8")
    expect(timsort).to_have_text(original)
    timsort.scroll_into_view_if_needed()
    directory = e2e_artifact_dir / "screenshots"
    directory.mkdir(exist_ok=True)
    page.screenshot(
        path=str(
            directory
            / f"adr-sc-048-adr-ui-007-libxml2-timsort-{browser_name}-1366x900.png"
        )
    )
    libxml2.locator("summary").click()
    page.get_by_text("fastapi", exact=True).click()
    fastapi = panel.locator("details").filter(
        has=page.get_by_text("fastapi", exact=True)
    )
    expect(fastapi.locator("pre")).to_be_visible()
    expect(fastapi.locator("pre")).to_contain_text("Permission is hereby granted")
    expect(fastapi.get_by_role("link", name="fastapiの公式情報")).to_have_attribute(
        "rel", "noopener noreferrer"
    )
    for width in (1366, 760):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        directory = e2e_artifact_dir / "screenshots"
        directory.mkdir(exist_ok=True)
        page.screenshot(
            path=str(
                directory
                / f"adr-sc-048-adr-ui-007-oss-licenses-{browser_name}-{width}x900.png"
            ),
            full_page=True,
        )
    assert requests and all(
        url.startswith(live_server.url + "/") or url == live_server.url
        for url in requests
    )
    assert not errors
    page.get_by_role("link", name="比較画面へ", exact=True).click()
    expect(page.get_by_role("heading", name="レビュー対象", exact=True)).to_be_visible()


@pytest.mark.e2e
@pytest.mark.scenario("ADR-SC-048")
@pytest.mark.screen("ADR-UI-002")
@pytest.mark.parametrize("entry", ["query", "job"])
def test_adr_sc_048_e2e_returns_to_existing_result(
    page: Page,
    live_server: Any,
    tmp_path: Path,
    e2e_artifact_dir: Path,
    browser_name: str,
    entry: str,
) -> None:
    """ADR-SC-048: 元HTMLが変更されてもOSS画面から同じ比較結果へ戻る。

    Args:
        page: Chromiumのブラウザーページ。
        live_server: ローカルWeb UIの接続情報。
        tmp_path: 比較対象HTMLとDBの保存先。
        e2e_artifact_dir: スクリーンショットの保存先。
        browser_name: 実行ブラウザー名。
        entry: 従来URLまたはフォームから比較する入口。
    """
    old_site, new_site = tmp_path / "old", tmp_path / "new"
    old_site.mkdir()
    new_site.mkdir()
    old_html = '<article class="doc"><h1>Guide</h1><p>Before</p></article>'
    (old_site / "guide.html").write_text(old_html, encoding="utf-8")
    (new_site / "guide.html").write_text(
        old_html.replace("Before", "After"), encoding="utf-8"
    )
    values = {
        "old_site": str(old_site),
        "new_site": str(new_site),
        "db_path": str(tmp_path / "review.sqlite3"),
    }
    if entry == "query":
        page.goto(f"{live_server.url}/?{urlencode(values)}")
    else:
        page.goto(live_server.url)
        page.get_by_label("変更前サイト").fill(values["old_site"])
        page.get_by_label("変更後サイト").fill(values["new_site"])
        page.get_by_label("コメントDB", exact=True).fill(values["db_path"])
        page.get_by_role("button", name="比較", exact=True).click()
    row = page.get_by_role("row").filter(
        has=page.get_by_role("link", name="guide.html", exact=True)
    )
    expect(row).to_contain_text("modified", timeout=30_000)
    original_row = row.inner_text()
    license_link = page.get_by_role("link", name="OSSライセンス", exact=True)
    license_url = license_link.get_attribute("href")
    assert license_url is not None
    return_url = parse_qs(urlparse(license_url).query)["return_to"][0]
    assert "comparison_job" in parse_qs(urlparse(return_url).query)
    license_link.click()
    expect(
        page.get_by_role("heading", name="OSSライセンス", exact=True)
    ).to_be_visible()
    # 再計算なら変更なしになる入力へ変えて、保持した結果の再利用を検証する。
    (new_site / "guide.html").write_text(old_html, encoding="utf-8")
    page.get_by_role("link", name="比較画面へ", exact=True).click()
    expect(page).to_have_url(f"{live_server.url}{return_url}")
    expect(row).to_have_text(original_row, use_inner_text=True)
    directory = e2e_artifact_dir / "screenshots"
    directory.mkdir(exist_ok=True)
    # 入力欄の絶対パスを含めず、復帰後の一覧だけを画面証跡にする。
    page.locator("section").filter(
        has=page.get_by_role("heading", name="ページ一覧", exact=True)
    ).screenshot(
        path=str(
            directory
            / f"adr-sc-048-adr-ui-002-result-retained-{entry}-{browser_name}-1366x900.png"
        )
    )
