"""OSS通知の実データ、同梱、安全なアプリ表示を検証する。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from starlette.requests import Request

from markup_diff_review import build_exe, server
from markup_diff_review.oss_licenses import load_oss_notices
from update_oss_inventory import main

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.scenario("ADR-SC-048")
def test_adr_sc_048_licenses_are_current_and_safe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-048: 同梱通知の整合性、比較なしの表示、HTML非実行を確認する。

    Args:
        tmp_path: 通知の検証用の一時ディレクトリ。
        monkeypatch: 表示用リソースパスを検証中だけ変更するfixture。
    """
    assert main(["--check"]) == 0
    notices = load_oss_notices(PROJECT_ROOT / "src/markup_diff_review")
    names = {item["name"] for item in notices}
    assert {
        "fastapi",
        "Node.js",
        "Asciidoctor.js",
        "CPython (Windows配布)",
    } <= names
    assert {"pystray", "pillow", "six"}.isdisjoint(names)
    cpython = next(item for item in notices if item["name"] == "CPython (Windows配布)")
    assert any("libffi" in notice["text"] for notice in cpython["notices"])
    assert "licenses" in build_exe.DATA_DIRS
    args = build_exe.build_pyinstaller_args(PROJECT_ROOT, data_separator=";")
    assert any(value.endswith(";markup_diff_review/licenses") for value in args)

    response = _render_licenses(server.create_app())
    assert response.status_code == 200
    text = bytes(response.body).decode("utf-8")
    assert 'href="http://testserver/licenses?return_to=' in text
    assert "GPL" in text and "MIT" in text

    package_dir = tmp_path / "package"
    shutil.copytree(
        PROJECT_ROOT / "src/markup_diff_review/licenses", package_dir / "licenses"
    )
    manifest_path = package_dir / "licenses/manifest.json"
    manifest = json.loads(manifest_path.read_text())
    notice = manifest["python"]["fastapi"]["notices"][0]
    raw = b'<script>alert("notice")</script>\n'
    (package_dir / "licenses" / notice["path"]).write_bytes(raw)
    notice["sha256"] = hashlib.sha256(raw).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    app = server.create_app()
    monkeypatch.setattr(server, "PACKAGE_DIR", package_dir)
    response = _render_licenses(app)
    assert response.status_code == 200
    text = bytes(response.body).decode("utf-8")
    assert "&lt;script&gt;" in text
    assert '<script>alert("notice")</script>' not in text


def _render_licenses(app: FastAPI) -> HTMLResponse:
    """appの登録済みOSS画面を直接描画し、HTTP動作はe2eテストへ委ねる。"""
    request = Request(
        {
            "type": "http",
            "app": app,
            "router": app.router,
            "scheme": "http",
            "server": ("testserver", 80),
            "path": "/licenses",
            "query_string": b"",
            "root_path": "",
            "headers": [],
        }
    )
    route = next(
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.name == "oss_licenses"
    )
    return route.endpoint(request)


@pytest.mark.parametrize("corruption", ["path", "url", "content", "missing"])
def test_notification_loader_rejects_invalid_data(
    tmp_path: Path, corruption: str
) -> None:
    """tmp_pathへ複製した通知へcorruptionを加え、安全な読み込みが拒否することを確認する。"""
    package_dir = tmp_path / "package"
    shutil.copytree(
        PROJECT_ROOT / "src/markup_diff_review/licenses", package_dir / "licenses"
    )
    manifest_path = package_dir / "licenses/manifest.json"
    manifest = json.loads(manifest_path.read_text())
    item = manifest["python"]["fastapi"]
    notice = item["notices"][0]
    if corruption == "path":
        notice["path"] = "../../outside.txt"
    elif corruption == "url":
        item["official_url"] = "javascript:alert(1)"
    elif corruption == "content":
        (package_dir / "licenses" / notice["path"]).write_text("changed")
    else:
        (package_dir / "licenses" / notice["path"]).unlink()
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises((ValueError, OSError)):
        load_oss_notices(package_dir)
