"""閲覧専用レビュー用パッケージの元画面安全化を検証する。"""

from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup, Tag
import pytest

from markup_diff_review.review_package_original import (
    build_original_srcdoc,
    package_original_html,
)


@pytest.mark.scenario("ADR-SC-037")
def test_adr_sc_037_sanitizes_original_html_and_copies_local_assets(
    tmp_path: Path,
) -> None:
    """ADR-SC-037: 元HTMLの能動要素を除きサイト内資産だけを同梱する。"""
    site_root = tmp_path / "site"
    page_path = Path("guide") / "index.html"
    (site_root / "guide" / "images").mkdir(parents=True)
    (site_root / "guide" / "images" / "diagram.png").write_bytes(b"diagram")
    (site_root / page_path).write_text("placeholder", encoding="utf-8")
    outside_image = tmp_path / "outside.png"
    outside_image.write_bytes(b"private")
    source = """
    <!doctype html><html><head>
      <meta http-equiv="refresh" content="0; url=https://example.invalid/">
      <script src="https://example.invalid/app.js"></script>
    </head><body onload="alert(1)">
      <iframe src="https://example.invalid/frame"></iframe>
      <object data="https://example.invalid/object"></object>
      <form action="https://example.invalid/submit"><input name="secret"></form>
      <a id="external" href="https://example.invalid/page">external</a>
      <a id="fragment" href="#section">fragment</a>
      <img id="local" src="images/diagram.png" onerror="alert(1)">
      <img id="outside" src="../../outside.png">
    </body></html>
    """
    files: dict[str, bytes] = {}

    packaged = package_original_html(
        source,
        site_root=site_root,
        page_path=page_path.as_posix(),
        files=files,
    )

    soup = BeautifulSoup(packaged, "lxml")
    assert soup.find("script") is None
    assert soup.find("iframe") is None
    assert soup.find("object") is None
    assert soup.find("form") is None
    assert soup.find("input") is None
    assert soup.body is not None
    assert "onload" not in soup.body.attrs
    external_link = soup.find(id="external")
    fragment_link = soup.find(id="fragment")
    assert isinstance(external_link, Tag)
    assert isinstance(fragment_link, Tag)
    assert external_link.get("href") is None
    assert fragment_link["href"] == "#section"
    local_image = soup.find(id="local")
    assert isinstance(local_image, Tag)
    assert str(local_image["src"]).startswith("../../assets/original/")
    assert "onerror" not in local_image.attrs
    outside = soup.find(id="outside")
    assert isinstance(outside, Tag)
    assert outside.get("src") is None
    policies = soup.find_all("meta", attrs={"http-equiv": "Content-Security-Policy"})
    assert len(policies) == 1
    assert "script-src 'none'" in policies[0]["content"]
    assert list(files.values()) == [b"diagram"]
    assert all(path.startswith("assets/original/") for path in files)


@pytest.mark.scenario("ADR-SC-037")
def test_adr_sc_037_sanitizes_css_and_deduplicates_assets(tmp_path: Path) -> None:
    """ADR-SC-037: CSS外部参照を除き同一ローカル資産を重複排除する。"""
    site_root = tmp_path / "site"
    page_path = Path("guide") / "index.html"
    (site_root / "guide" / "styles").mkdir(parents=True)
    (site_root / "guide" / "images").mkdir()
    (site_root / page_path).write_text("placeholder", encoding="utf-8")
    (site_root / "guide" / "images" / "background.png").write_bytes(
        b"shared-background"
    )
    stylesheet = (
        '@import url("https://example.invalid/import.css");\n'
        '@import/**/"https://example.invalid/comment-import.css";\n'
        '@import"https://example.invalid/compact-import.css";\n'
        '.local { background: url("../images/background.png"); }\n'
        '.external { background: url("https://example.invalid/tracker.png"); }\n'
    )
    for name in ("site.css", "duplicate.css"):
        (site_root / "guide" / "styles" / name).write_text(
            stylesheet,
            encoding="utf-8",
        )
    source = """
    <html><head>
      <link rel="stylesheet" href="styles/site.css">
      <link rel="stylesheet" href="styles/duplicate.css">
      <link rel="preconnect" href="https://example.invalid">
    </head><body><p>CSS review</p></body></html>
    """
    files: dict[str, bytes] = {}

    packaged = package_original_html(
        source,
        site_root=site_root,
        page_path=page_path.as_posix(),
        files=files,
    )

    soup = BeautifulSoup(packaged, "lxml")
    stylesheets = soup.find_all("link", rel="stylesheet")
    assert len(stylesheets) == 2
    assert stylesheets[0]["href"] == stylesheets[1]["href"]
    assert soup.find("link", rel="preconnect") is None
    css_paths = [path for path in files if path.endswith(".css")]
    image_paths = [path for path in files if path.endswith(".png")]
    assert len(css_paths) == 1
    assert len(image_paths) == 1
    packaged_css = files[css_paths[0]].decode("utf-8")
    assert "@import" not in packaged_css
    assert "example.invalid" not in packaged_css
    assert f'url("{Path(image_paths[0]).name}")' in packaged_css


@pytest.mark.scenario("ADR-SC-037")
def test_adr_sc_037_sanitizes_svg_and_preserves_local_references(
    tmp_path: Path,
) -> None:
    """ADR-SC-037: SVGの能動要素を除きローカル参照とfragmentを保つ。"""
    site_root = tmp_path / "site"
    page_path = Path("guide") / "index.html"
    image_directory = site_root / "guide" / "images"
    image_directory.mkdir(parents=True)
    (site_root / page_path).write_text("placeholder", encoding="utf-8")
    (image_directory / "diagram.png").write_bytes(b"diagram")
    (image_directory / "sprite.svg").write_text(
        """
        <svg xmlns="http://www.w3.org/2000/svg"
             xmlns:xlink="http://www.w3.org/1999/xlink"
             onload="alert(1)">
          <script>fetch("https://example.invalid/script")</script>
          <style>
            @import/**/"https://example.invalid/import.css";
            .external { fill: url("https://example.invalid/fill.svg"); }
          </style>
          <image id="local" href="diagram.png" onerror="alert(1)" />
          <image id="external" xlink:href="https://example.invalid/image.png" />
          <use href="#local" />
        </svg>
        """,
        encoding="utf-8",
    )
    source = """
    <html><body>
      <svg>
        <image id="inline" href="images/diagram.png"
               xlink:href="images/diagram.png"></image>
      </svg>
      <img id="sprite" src="images/sprite.svg#local">
    </body></html>
    """
    files: dict[str, bytes] = {}

    packaged = package_original_html(
        source,
        site_root=site_root,
        page_path=page_path.as_posix(),
        files=files,
    )

    soup = BeautifulSoup(packaged, "lxml")
    inline_image = soup.find(id="inline")
    sprite_image = soup.find(id="sprite")
    assert isinstance(inline_image, Tag)
    assert isinstance(sprite_image, Tag)
    assert str(inline_image["href"]).startswith("../../assets/original/")
    assert inline_image["href"] == inline_image["xlink:href"]
    assert str(sprite_image["src"]).endswith(".svg#local")

    svg_paths = [path for path in files if path.endswith(".svg")]
    png_paths = [path for path in files if path.endswith(".png")]
    assert len(svg_paths) == 1
    assert len(png_paths) == 1
    packaged_svg = files[svg_paths[0]].decode("utf-8")
    assert "<script" not in packaged_svg
    assert "onload" not in packaged_svg
    assert "onerror" not in packaged_svg
    assert "@import" not in packaged_svg
    assert "example.invalid" not in packaged_svg
    assert Path(png_paths[0]).name in packaged_svg
    assert 'href="#local"' in packaged_svg


@pytest.mark.scenario("ADR-SC-037")
def test_adr_sc_037_rewrites_only_asset_urls_for_original_srcdoc() -> None:
    """ADR-SC-037: srcdoc変換で資産URL以外の利用者コンテンツを維持する。"""
    source = b"""
    <html><head>
      <link rel="stylesheet" href="../../assets/original/site.css">
      <style>
        .example::before { content: "../../assets/visible"; }
        .example { background: url("../../assets/original/background.png"); }
      </style>
    </head><body data-example="../../assets/attribute">
      <pre>../../assets/code-example</pre>
      <img src="../../assets/original/image.png"
           srcset="../../assets/original/small.png 1x, ../../assets/original/large.png 2x"
           style="background: url('../../assets/original/inline.png')">
      <svg><image xlink:href="../../assets/original/nested.png"></image></svg>
    </body></html>
    """

    srcdoc = build_original_srcdoc(source)

    soup = BeautifulSoup(srcdoc, "lxml")
    assert soup.pre is not None
    assert soup.pre.get_text() == "../../assets/code-example"
    assert soup.body is not None
    assert soup.body["data-example"] == "../../assets/attribute"
    assert soup.img is not None
    assert soup.img["src"] == "../assets/original/image.png"
    assert soup.img["srcset"] == (
        "../assets/original/small.png 1x, ../assets/original/large.png 2x"
    )
    assert 'url("../assets/original/inline.png")' in soup.img["style"]
    stylesheet = soup.find("link", rel="stylesheet")
    nested_image = soup.find("image")
    assert isinstance(stylesheet, Tag)
    assert isinstance(nested_image, Tag)
    assert stylesheet["href"] == "../assets/original/site.css"
    assert nested_image["xlink:href"] == "../assets/original/nested.png"
    assert soup.style is not None
    assert 'content: "../../assets/visible"' in soup.style.get_text()
    assert 'url("../assets/original/background.png")' in soup.style.get_text()
