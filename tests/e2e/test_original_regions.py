"""元画面の範囲表示・差分移動とダウンロードしたZIPの契約を検証する。"""

from pathlib import Path
from collections.abc import Callable
from typing import Protocol
import zipfile

import pytest
from playwright.sync_api import FrameLocator, Locator, Page, expect


class _LiveServer(Protocol):
    """ローカルWeb UIの接続先を持つfixtureの契約である。"""

    url: str


def _document(side: str) -> str:
    """追加・削除・連続編集を分離した元文書を返す。

    Args:
        side: 変更前はold、変更後はnew。
    """
    added = (
        "<div><p>利用OSS一覧を自動生成する。</p></div>"
        "<div><p>公式リンクと確認した版を記録する。</p></div>"
        "<div><pre>uv run python bin/update_oss_inventory.py\n"
        "uv run python bin/update_oss_inventory.py --check</pre></div>"
        if side == "new"
        else ""
    )
    deleted = (
        "<div><p>旧形式の一覧を手作業で更新する。</p></div>"
        "<div><p>旧手順のリンクを確認する。</p></div>"
        "<div><pre>python old_inventory.py</pre></div>"
        if side == "old"
        else ""
    )
    phrases = (
        ("手作業で更新する", "一覧に直接記載する", "目視で確認する")
        if side == "old"
        else ("スクリプトで生成する", "metadataで管理する", "テストを実行する")
    )
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
    <style>
      body {{ margin: 32px; font: 18px/1.8 sans-serif; }}
      h1, h2 {{ color: #9b3228; line-height: 1.4; }}
      h2 {{ margin: 32px 0; }} p, pre {{ margin: 24px 0; }}
      pre {{ padding: 12px; background: #f4f5f6; font-size: 13px; }}
      .tail {{ height: 600px; }}
    </style></head><body><article class="doc">
      <h1>文書を更新する</h1><p>レビュー手順を確認する。</p>
      <h2>利用OSS一覧の追加</h2>{added}
      <h2>旧手順の削除</h2>{deleted}
      <h2>更新方法の変更</h2>
      <div><p>利用OSS一覧は、{phrases[0]}。</p></div>
      <div><p>公式リンクは、{phrases[1]}。</p></div>
      <div><p>更新後は、{phrases[2]}。</p></div>
      <h2>変更のない次の節</h2><p>画面画像も確認する。</p>
      <div class="tail"></div>
    </article></body></html>"""


def _open_compare(
    page: Page,
    live_server: _LiveServer,
    tmp_path: Path,
    document: Callable[[str], str] = _document,
    *,
    include_unchanged: bool = False,
) -> None:
    """固定文書を比較し元画面を開く。

    Args:
        page: 操作するブラウザページ。
        live_server: ローカルWeb UI接続先。
        tmp_path: 文書とコメントDBの保存先。
        document: 比較する元HTMLを生成する関数。
        include_unchanged: 差分0件のページを状態フィルターに含めるか。
    """
    for side in ("old", "new"):
        site = tmp_path / side
        site.mkdir()
        html = document(side)
        # 実サイトと同じローカルCSS参照を使い、ZIPのsrcdocでも配布資産を検証する。
        if "<style>" in html:
            before, rest = html.split("<style>", 1)
            css, after = rest.split("</style>", 1)
            (site / "site.css").write_text(css, encoding="utf-8")
            html = before + '<link rel="stylesheet" href="site.css">' + after
        (site / "review.html").write_text(html, encoding="utf-8")
    page.emulate_media(reduced_motion="reduce")
    page.goto(live_server.url)
    page.get_by_label("変更前サイト").fill(str(tmp_path / "old"))
    page.get_by_label("変更後サイト").fill(str(tmp_path / "new"))
    page.get_by_label("コメントDB").fill(str(tmp_path / "review.sqlite3"))
    page.get_by_label("担当者").fill("範囲表示レビュー")
    page.get_by_role("button", name="比較", exact=True).click()
    expect(page.get_by_role("heading", name="ページ一覧")).to_be_visible(timeout=30_000)
    if include_unchanged:
        page.get_by_role("checkbox", name="unchanged", exact=True).check()
        page.get_by_role("button", name="適用", exact=True).click()
    page.get_by_role("link", name="review.html", exact=True).click()
    page.get_by_role("link", name="元画面比較", exact=True).click()


def _frame(page: Page, side: str) -> FrameLocator:
    """前後の元画面iframeを返す。

    Args:
        page: 元画面比較のページ。
        side: oldまたはnew。
    """
    title = "変更前の元画面" if side == "old" else "変更後の元画面"
    return page.frame_locator(f'iframe[title="{title}"]')


def _assert_regions(page: Page) -> None:
    """段落枠の不在と3ブロックを含む範囲を両側で確認する。

    Args:
        page: 通常UIまたは展開したZIPの元画面比較。
    """
    for side, status in (("old", "deleted"), ("new", "added")):
        frame = _frame(page, side)
        expect(frame.locator(".adr-original-region")).to_have_count(2)
        for state in (status, "changed"):
            region = frame.locator(f'[data-adr-region-status="{state}"]')
            expect(region).to_have_count(1)
            expect(region).to_have_attribute("data-adr-region-count", "3")
            expect(region.locator(".adr-original-region-label")).to_have_count(1)
        body = frame.locator('[data-adr-diff-status="changed"]').first
        # キーボードフォーカス用の枠だけは残すため、非フォーカス要素を確認する。
        assert body.evaluate("e => getComputedStyle(e).boxShadow") == "none"
        expect(frame.locator(".adr-original-inline-diff").first).to_be_attached()
        expect(
            frame.get_by_role("heading", name="変更のない次の節")
        ).not_to_have_attribute("data-adr-diff-status", "changed")


def _capture(page: Page, directory: Path, mode: str, state: str) -> None:
    """利用者固有パスを含まないADR-UI-004の画面証跡を保存する。

    Args:
        page: 撮影する比較画面。
        directory: e2e成果物フォルダー。
        mode: onlineまたはzip。
        state: added、deletedまたはchanged。
    """
    screenshots = directory / "screenshots"
    screenshots.mkdir(parents=True, exist_ok=True)
    viewport = page.viewport_size
    assert viewport is not None
    name = (
        f"adr-sc-049-adr-ui-004-grouped-{mode}-{state}-chromium-"
        f"{viewport['width']}x{viewport['height']}.png"
    )
    # 既存の表示切替で比較領域を広げ、帯の全範囲とコードまで画面証跡へ残す。
    toggle = page.get_by_role("button", name="変更理由・コメントを表示する")
    visible = toggle.get_attribute("aria-pressed") == "true"
    if visible:
        toggle.click()
    # コメント保存後の再読込でも、iframeの範囲描画を待ってから証跡を撮影する。
    frame = _frame(page, "old" if state == "deleted" else "new")
    expect(frame.locator(f'[data-adr-region-status="{state}"]')).to_be_visible()
    page.screenshot(path=str(screenshots / name))
    if visible:
        toggle.click()


def _single_difference_document(side: str, status: str) -> str:
    """画面外にある1件の差分、または差分0件の文書を返す。

    Args:
        side: oldまたはnew。
        status: changed、added、deleted、unchangedの比較ケース。
    """
    contents = {
        "changed": "変更前のレビュー本文" if side == "old" else "変更後のレビュー本文",
        "added": "追加したレビュー本文" if side == "new" else "",
        "deleted": "削除したレビュー本文" if side == "old" else "",
        "unchanged": "変更のないレビュー本文",
    }
    difference = f"<p>{contents[status]}</p>" if contents[status] else ""
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
    <style>
      body {{ margin: 32px; font: 18px/1.8 sans-serif; }}
      .lead {{ padding-bottom: 1200px; }}
      .tail {{ padding-bottom: 1600px; }}
    </style></head><body><article class="doc">
      <h1>元画面の差分移動</h1>
      <p class="lead">変更のない前半の本文</p>
      {difference}
      <p class="tail">変更のない後半の本文</p>
    </article></body></html>"""


def _toolbar_document(side: str) -> str:
    """短い位置、長い6階層、位置変更、追加削除を12差分へ分ける。

    Args:
        side: 変更前はold、変更後はnew。
    """
    sections: list[str] = []
    for index in range(12):
        if index == 1:
            headings = "".join(
                f"<h{level}>{('階' if level % 2 == 0 else 'A') * 200}</h{level}>"
                for level in range(2, 7)
            )
        else:
            headings = f"<h2>確認項目{index + 1}</h2>"
        if index == 2:
            # 連続した複数の見出し変更を同じ差分へまとめ、両側の全位置を確認する。
            headings = f"<h2>{side}の見出し</h2><p>{side}の節本文</p>"
            headings += f"<h3>{side}の子見出し</h3>"
        content = f"<p>{side}のレビュー本文{index + 1}</p>"
        if (index == 3 and side == "old") or (index == 4 and side == "new"):
            content = ""
        sections.append(headings + content + f"<p>変更のない区切り{index + 1}</p>")
    return (
        '<!doctype html><html lang="ja"><head><meta charset="utf-8">'
        "<style>body { margin: 24px; font: 16px/1.6 sans-serif; } "
        "h1,h2,h3,h4,h5,h6 { overflow-wrap: anywhere; }</style></head>"
        '<body><article class="doc"><h1>操作位置を維持する比較</h1>'
        + "".join(sections)
        + "</article></body></html>"
    )


def _toolbar_metrics(page: Page) -> dict[str, float]:
    """操作位置と描画領域を計測し、選択内容による移動を検出する。

    Args:
        page: 通常UIまたは展開したZIPの元画面比較。
    """
    return page.evaluate("""() => {
      const toolbar = document.querySelector('.original-highlight-toolbar').getBoundingClientRect();
      const frames = document.querySelector('.original-compare-layout').getBoundingClientRect();
      const result = {height:toolbar.height, top:toolbar.top,
        frameTop:frames.top, frameHeight:frames.height};
      document.querySelectorAll('.original-toolbar-primary button').forEach((button, index) => {
        const box = button.getBoundingClientRect();
        result['buttonX' + index] = box.x;
        result['buttonY' + index] = box.y;
      });
      return result;
    }""")


@pytest.mark.e2e
@pytest.mark.scenario("ADR-SC-045")
@pytest.mark.screen("ADR-UI-004")
@pytest.mark.parametrize("width", [1366, 760])
def test_adr_sc_045_keeps_original_toolbar_stable_online_and_in_zip(
    page: Page,
    live_server: _LiveServer,
    tmp_path: Path,
    e2e_artifact_dir: Path,
    browser_name: str,
    width: int,
) -> None:
    """ADR-SC-045: 長い選択位置と桁数変更でも操作群と描画領域を固定する。

    Args:
        page: 操作するChromiumページ。
        live_server: 通常Web UIの接続先。
        tmp_path: 固定文書とZIPの一時保存先。
        e2e_artifact_dir: 画面証跡の保存先。
        browser_name: 証跡へ記録するブラウザー名。
        width: 1366または760の表示幅。
    """
    page.set_viewport_size({"width": width, "height": 900})
    _open_compare(page, live_server, tmp_path, _toolbar_document)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    external_requests: list[str] = []
    screenshots = e2e_artifact_dir / "screenshots"
    screenshots.mkdir(parents=True, exist_ok=True)
    for mode in ("online", "zip"):
        if mode == "zip":
            page.get_by_role("link", name="ページ一覧", exact=True).click()
            with page.expect_download() as download:
                page.get_by_role("button", name="閲覧専用ZIPを出力").click()
            archive_path = tmp_path / "toolbar.zip"
            download.value.save_as(archive_path)
            exported = tmp_path / "toolbar-exported"
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(exported)
            page.on(
                "request",
                lambda request: (
                    external_requests.append(request.url)
                    if request.url.startswith("http")
                    else None
                ),
            )
            page.goto((exported / "index.html").as_uri())
            page.get_by_role("link", name="review.html", exact=True).click()
            page.get_by_role("link", name="元画面比較", exact=True).click()
            expect(page.locator("form")).to_have_count(0)

        position = page.locator("[data-original-navigation-position]")
        first = page.get_by_role("button", name="先頭", exact=True)
        next_button = page.get_by_role("button", name="次へ", exact=True)
        location_open = page.get_by_role("button", name="選択位置の詳細")
        dialog = page.get_by_role("dialog", name="選択位置の詳細")
        toggle = page.get_by_role("button", name="変更理由・コメントを表示する")
        expect(position).to_contain_text("1 /")
        total = int(position.inner_text().split("/")[1])
        assert total >= 10
        if mode == "online":
            page.get_by_label("コメントを追加").fill("入力途中のコメントを保持する")

        visible_height = 0.0
        for hidden in (False, True):
            if hidden:
                toggle.click()
            first.click()
            baseline = _toolbar_metrics(page)
            if not hidden:
                visible_height = baseline["frameHeight"]
            else:
                assert baseline["frameHeight"] > visible_height + 250
            labels: list[str] = []
            for index in range(1, total + 1):
                if index > 1:
                    next_button.click()
                expect(position).to_have_text(f"{index} / {total}")
                metrics = _toolbar_metrics(page)
                assert all(
                    abs(metrics[key] - value) < 1 for key, value in baseline.items()
                )
                label = page.locator("[data-original-navigation-location]").inner_text()
                labels.append(label)
                assert label in (location_open.get_attribute("aria-label") or "")
                if index not in (2, 3):
                    continue
                # EnterとEscapeの標準操作でも開閉後の親画面と操作位置を維持する。
                location_open.focus()
                location_open.press("Enter")
                expect(dialog).to_be_visible()
                expect(dialog).to_contain_text("review.html")
                if index == 2:
                    expect(dialog).to_contain_text("階" * 200)
                    expect(dialog).to_contain_text("A" * 200)
                ranges = dialog.locator("details.diff-location-range")
                if ranges.count():
                    ranges.first.locator("summary").focus()
                    ranges.first.locator("summary").press("Enter")
                    expect(ranges.first.locator("ol")).to_be_visible()
                if (
                    dialog.locator(".diff-location-technical").get_attribute("open")
                    is None
                ):
                    dialog.get_by_text("差分ID", exact=True).click()
                expect(dialog.locator("[data-original-navigation-id]")).to_be_visible()
                if hidden and index == 2:
                    page.screenshot(
                        path=str(
                            screenshots
                            / f"adr-sc-045-adr-ui-004-location-dialog-{mode}-{browser_name}-{width}x900.png"
                        )
                    )
                page.keyboard.press("Escape")
                expect(dialog).not_to_be_visible()
                expect(location_open).to_be_focused()
                assert _toolbar_metrics(page) == metrics
                location_open.click()
                dialog.get_by_role("button", name="閉じる", exact=True).click()
                expect(location_open).to_be_focused()
                if hidden and index == 2:
                    page.screenshot(
                        path=str(
                            screenshots
                            / f"adr-sc-045-adr-ui-004-long-location-{mode}-{browser_name}-{width}x900.png"
                        )
                    )
            assert len(set(labels)) >= 10
            assert page.evaluate(
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
            )

        # ハイライトの切替と画面の高さ変更でも操作位置を保持し、残り高さを配分する。
        baseline = _toolbar_metrics(page)
        highlight = page.get_by_role("button", name="差分ハイライトを表示する")
        highlight.click()
        assert _toolbar_metrics(page) == baseline
        highlight.click()
        page.set_viewport_size({"width": width, "height": 1000})
        assert _toolbar_metrics(page)["frameHeight"] > baseline["frameHeight"] + 90
        page.set_viewport_size({"width": width, "height": 900})
        assert _toolbar_metrics(page) == baseline
        if mode == "online":
            toggle.click()
            expect(page.get_by_label("コメントを追加")).to_have_value(
                "入力途中のコメントを保持する"
            )
            toggle.click()
        page.reload()
        expect(position).to_have_text(f"{total} / {total}")
        expect(toggle).to_have_attribute("aria-pressed", "false")
        page.get_by_role("link", name="差分詳細", exact=True).click()
        page.get_by_role("link", name="元画面比較", exact=True).click()
        expect(position).to_have_text(f"{total} / {total}")
        expect(toggle).to_have_attribute("aria-pressed", "false")
        # lazy iframeの本文が描画されてから、白紙ではない比較証跡を保存する。
        expect(
            _frame(page, "old").get_by_role("heading", name="操作位置を維持する比較")
        ).to_be_visible()
        page.screenshot(
            path=str(
                screenshots
                / f"adr-sc-045-adr-ui-004-stable-toolbar-{mode}-{browser_name}-{width}x900.png"
            )
        )
    assert external_requests == []
    assert errors == []


def _assert_target_at_scroll_margin(target: Locator) -> None:
    """差分要素または位置ガイドの先頭と上端余白が一致することを確認する。

    Args:
        target: iframe内の実在差分要素または欠落側のガイド。
    """
    metrics = target.evaluate("""e => ({
      top: e.getBoundingClientRect().top,
      margin: parseFloat(e.ownerDocument.defaultView.getComputedStyle(e).scrollMarginTop)
    })""")
    assert abs(metrics["top"] - metrics["margin"]) < 1


@pytest.mark.e2e
@pytest.mark.scenario("ADR-SC-032")
@pytest.mark.screen("ADR-UI-004")
@pytest.mark.parametrize("status", ["changed", "added", "deleted", "unchanged"])
def test_adr_sc_032_revisits_single_original_difference_online_and_in_zip(
    page: Page,
    live_server: _LiveServer,
    tmp_path: Path,
    e2e_artifact_dir: Path,
    status: str,
) -> None:
    """ADR-SC-032: 差分1件の先頭移動・再移動と0件の無効状態を両経路で確認する。

    Args:
        page: 操作するChromiumページ。
        live_server: 通常Web UIの接続先。
        tmp_path: 比較文書と展開するZIPの保存先。
        e2e_artifact_dir: 画面証跡の保存先。
        status: 変更、追加、削除、または差分0件のケース。
    """
    page.set_viewport_size({"width": 760, "height": 900})
    _open_compare(
        page,
        live_server,
        tmp_path,
        lambda side: _single_difference_document(side, status),
        include_unchanged=status == "unchanged",
    )
    requests: list[str] = []
    for mode in ("online", "zip"):
        if mode == "zip":
            page.get_by_role("link", name="ページ一覧", exact=True).click()
            with page.expect_download() as download:
                page.get_by_role("button", name="閲覧専用ZIPを出力").click()
            archive_path = tmp_path / "review.zip"
            download.value.save_as(archive_path)
            exported = tmp_path / "exported"
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(exported)
            page.on(
                "request",
                lambda r: requests.append(r.url) if r.url.startswith("http") else None,
            )
            page.goto((exported / "index.html").as_uri())
            page.get_by_role("link", name="review.html", exact=True).click()
            page.get_by_role("link", name="元画面比較", exact=True).click()
            expect(page.locator("form")).to_have_count(0)

        first = page.get_by_role("button", name="先頭", exact=True)
        for name in ("前へ", "次へ"):
            expect(page.get_by_role("button", name=name, exact=True)).to_be_disabled()
        if status == "unchanged":
            # live通知はJS実行後にだけ設定されるため、静的HTMLだけの確認にしない。
            expect(page.locator("[data-original-navigation-live]")).to_have_text(
                "表示対象の差分はない。"
            )
            expect(first).to_be_disabled()
            expect(page.get_by_role("button", name="選択位置の詳細")).to_be_disabled()
            expect(page.locator("[data-original-navigation-position]")).to_have_text(
                "0 / 0"
            )
            continue

        expect(first).to_be_enabled()
        expect(page.get_by_role("button", name="選択位置の詳細")).to_be_enabled()
        expect(page.locator("[data-original-navigation-position]")).to_have_text(
            "1 / 1"
        )
        targets = [
            _frame(page, side).locator('[data-adr-diff-target="1"]').first
            for side in ("old", "new")
        ]
        for side, target in zip(("old", "new"), targets, strict=True):
            expect(target).to_be_attached()
            # CSS適用前の座標やブラウザーの復帰位置を初期状態と混同しない。
            expect(_frame(page, side).locator("html")).to_have_attribute(
                "data-adr-parent-bound", "true"
            )
            expect(_frame(page, side).locator(".lead")).to_have_css(
                "padding-bottom", "1200px"
            )
            target.evaluate("""e => e.ownerDocument.defaultView.scrollTo({
              top: 0, behavior: 'instant'
            })""")
            metrics = target.evaluate("""e => ({
              top: e.getBoundingClientRect().top,
              height: e.ownerDocument.defaultView.innerHeight
            })""")
            assert metrics["top"] > metrics["height"]
        parent_scroll = page.evaluate("window.scrollY")
        for attempt in range(2):
            if attempt:
                # 初期選択と同じ番号のまま、両iframeを手動で先頭へ戻す。
                for target in targets:
                    target.evaluate("""e => e.ownerDocument.defaultView.scrollTo({
                      top: 0, behavior: 'instant'
                    })""")
            first.click()
            for target in targets:
                _assert_target_at_scroll_margin(target)
                expect(target).to_have_attribute("data-adr-diff-selected", "true")
            expect(targets[0] if status == "deleted" else targets[1]).to_be_focused()
            assert page.evaluate("window.scrollY") == parent_scroll
            assert page.url.endswith("#diff-target-1")
            expect(first).to_be_enabled()

        if status == "changed":
            screenshots = e2e_artifact_dir / "screenshots"
            screenshots.mkdir(parents=True, exist_ok=True)
            page.screenshot(
                path=str(
                    screenshots
                    / f"adr-sc-032-adr-ui-004-single-diff-{mode}-chromium-760x900.png"
                )
            )
    assert requests == []


@pytest.mark.e2e
@pytest.mark.scenario("ADR-SC-049")
@pytest.mark.screen("ADR-UI-004")
def test_adr_sc_049_groups_original_regions_online_and_in_downloaded_zip(
    page: Page, live_server: _LiveServer, tmp_path: Path, e2e_artifact_dir: Path
) -> None:
    """ADR-SC-049: 連続差分の範囲、操作、ZIPのJS実行後表示を確認する。"""
    _open_compare(page, live_server, tmp_path)
    _assert_regions(page)
    expect(page.locator("[data-original-navigation-position]")).to_have_text("1 / 3")
    page.get_by_label("コメントを追加", exact=True).fill("範囲単位の確認コメント")
    page.get_by_role("button", name="コメントを保存").click()
    expect(page.get_by_text("範囲単位の確認コメント", exact=True).first).to_be_visible()
    # 再読込後のiframeへ接続してから、先頭選択中の再移動も確認する。
    _assert_regions(page)
    page.get_by_role("button", name="先頭", exact=True).click()
    for state in ("added", "deleted", "changed"):
        if state != "added":
            page.get_by_role("button", name="次へ", exact=True).click()
        _capture(page, e2e_artifact_dir, "online", state)
    changed = _frame(page, "new").locator('[data-adr-diff-status="changed"]').nth(1)
    changed.press("Enter")
    expect(page.locator("[data-original-navigation-position]")).to_have_text("3 / 3")
    page.set_viewport_size({"width": 760, "height": 900})
    _capture(page, e2e_artifact_dir, "online", "changed")
    page.set_viewport_size({"width": 1366, "height": 900})
    page.get_by_role("link", name="ページ一覧", exact=True).click()
    with page.expect_download() as download:
        page.get_by_role("button", name="閲覧専用ZIPを出力").click()
    archive_path = tmp_path / "review.zip"
    download.value.save_as(archive_path)
    exported = tmp_path / "exported"
    with zipfile.ZipFile(archive_path) as archive:
        archive.extractall(exported)
    requests: list[str] = []
    page.on(
        "request",
        lambda r: requests.append(r.url) if r.url.startswith("http") else None,
    )
    page.goto((exported / "index.html").as_uri())
    page.get_by_role("link", name="review.html", exact=True).click()
    page.get_by_role("link", name="元画面比較", exact=True).click()
    _assert_regions(page)
    expect(page.get_by_text("範囲単位の確認コメント", exact=True)).to_be_visible()
    expect(page.locator("form")).to_have_count(0)
    page.get_by_role("button", name="先頭", exact=True).click()
    for state in ("added", "deleted", "changed"):
        if state != "added":
            page.get_by_role("button", name="次へ", exact=True).click()
        frame = _frame(page, "old" if state == "deleted" else "new")
        selected = frame.locator('[data-adr-region-selected="true"]')
        expect(selected).to_have_count(1)
        expect(selected.locator(".adr-original-region-selected-label")).to_be_visible()
        _capture(page, e2e_artifact_dir, "zip", state)
    toggle = page.get_by_role("button", name="差分ハイライトを表示する")
    toggle.click()
    expect(_frame(page, "new").locator(".adr-original-region-layer")).to_be_hidden()
    toggle.click()
    expect(_frame(page, "new").locator(".adr-original-region-layer")).to_be_visible()
    page.get_by_role("link", name="この差分の詳細を開く").click()
    assert page.url.endswith("#diff-target-3")
    page.get_by_role("link", name="元画面比較", exact=True).click()
    expect(page.locator("[data-original-navigation-position]")).to_have_text("3 / 3")
    assert requests == []


@pytest.mark.e2e
@pytest.mark.scenario("ADR-SC-049")
def test_adr_sc_049_splits_unrelated_content_and_structural_boundaries(
    page: Page, live_server: _LiveServer, tmp_path: Path
) -> None:
    """ADR-SC-049: 中間本文・構造境界を巻き込まず、位置変化へ追従する。"""
    _open_compare(page, live_server, tmp_path)
    frame = _frame(page, "new")
    region = frame.locator('[data-adr-region-status="added"]')
    expect(region).to_have_attribute("data-adr-region-count", "3")
    # 実際の表示位置の変化を発生させ、ResizeObserver経由の再配置を検証する。
    first = frame.locator('[data-adr-diff-status="added"]').first
    first.evaluate("e => e.parentElement.style.paddingTop = '80px'")
    page.evaluate("""async () => {
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    }""")
    metrics = region.evaluate("""e => {
      const source = e.ownerDocument.querySelector('[data-adr-diff-status="added"]');
      return [e.getBoundingClientRect().top, source.getBoundingClientRect().top];
    }""")
    assert abs(metrics[0] - metrics[1]) < 1
    first.evaluate("""e => {
      const p = e.ownerDocument.createElement('p');
      p.textContent = '変更のない中間本文';
      e.parentElement.after(p);
    }""")
    expect(region).to_have_count(2)
    expect(region.nth(0)).to_have_attribute("data-adr-region-count", "1")
    expect(region.nth(1)).to_have_attribute("data-adr-region-count", "2")
    # 同じIDでもリスト内外の構造境界を跨いで結合しない。
    frame.locator('[data-adr-diff-status="added"]').nth(1).evaluate("""e => {
      const list = e.ownerDocument.createElement('ul');
      const li = e.ownerDocument.createElement('li');
      e.parentElement.replaceWith(list); list.append(li); li.append(e);
    }""")
    page.set_viewport_size({"width": 1200, "height": 900})
    expect(region).to_have_count(3)
    # ラベルを置けない余白でも、強制配色では状態を帯の形から判別できる。
    page.emulate_media(forced_colors="active")
    assert region.first.evaluate("e => getComputedStyle(e).borderLeftStyle") == "solid"
    changed_region = frame.locator('[data-adr-region-status="changed"]')
    assert (
        changed_region.evaluate("e => getComputedStyle(e).borderLeftStyle") == "double"
    )
    removed = _frame(page, "old").locator('[data-adr-region-status="deleted"]')
    assert removed.evaluate("e => getComputedStyle(e).borderLeftStyle") == "dashed"


def _structural_document(side: str) -> str:
    """子リストと連続する2表を含む変更文書を返す。

    Args:
        side: oldまたはnew。
    """
    text = "従来の方法" if side == "old" else "更新した方法"
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
    <style>body {{ margin:32px; font:18px/1.8 sans-serif; }}
    table {{ margin:32px 0; border-collapse:collapse; }}
    td {{ padding:12px; border:1px solid #ccc; }}</style>
    </head><body><article class="doc"><h1>構造境界の確認</h1>
    <ul><li>{text}<div class="ulist"><ul><li>変更のない子項目</li></ul></div></li></ul>
    <p>表を確認する。</p>
    <table><tbody><tr><td>{text}の表A</td><td>固定値</td></tr></tbody></table>
    <table><tbody><tr><td>{text}の表B</td><td>固定値</td></tr></tbody></table>
    </article></body></html>"""


@pytest.mark.e2e
@pytest.mark.scenario("ADR-SC-049")
def test_adr_sc_049_preserves_nested_lists_and_separate_tables(
    page: Page, live_server: _LiveServer, tmp_path: Path
) -> None:
    """ADR-SC-049: 親項目の範囲から子項目を外し、別表の範囲を分ける。"""
    _open_compare(page, live_server, tmp_path, _structural_document)
    for side in ("old", "new"):
        frame = _frame(page, side)
        expect(frame.locator(".adr-original-region")).to_have_count(3)
        parent = frame.locator('li[data-adr-diff-status="changed"]')
        bounds = parent.evaluate("""e => {
          const index = e.dataset.adrDiffTarget;
          const region = e.ownerDocument.querySelector(`[data-adr-region-target="${index}"]`);
          return [region.getBoundingClientRect().bottom, e.querySelector('ul').getBoundingClientRect().top];
        }""")
        assert abs(bounds[0] - bounds[1]) < 1
        expect(frame.get_by_text("変更のない子項目", exact=True)).not_to_have_attribute(
            "data-adr-diff-status", "changed"
        )
        expect(frame.locator("table")).to_have_count(2)
        expect(frame.locator("td")).to_have_count(4)
        expect(frame.locator('[data-adr-table-cell-status="changed"]')).to_have_count(2)
