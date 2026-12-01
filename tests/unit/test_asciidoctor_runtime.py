"""固定Asciidoctor.jsランタイムの実行契約を検証する。"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

import pytest

from markup_diff_review import asciidoctor_runtime
from markup_diff_review import subprocess_config
from markup_diff_review.asciidoctor_runtime import (
    ConversionDiagnostic,
    AsciidoctorRuntimeError,
    convert_asciidoc,
)


@pytest.mark.scenario("ADR-SC-010")
@pytest.mark.parametrize(
    "document",
    [
        ":docinfo: shared\n:docinfodir: https://example.invalid/info\n",
        ":docinfo: private,shared,shared-footer,private-footer\n"
        ":docinfodir: https://example.invalid/info\n",
        ":docinfo: shared\n:docinfodir: https:/example.invalid/info\n",
        ":docinfo: shared\n:docinfodir: file:///example.invalid/info\n",
        ":docinfo1:\n:docinfodir: https://example.invalid/info\n",
        ":docinfo2:\n:docinfodir: https://example.invalid/info\n",
        "\ninclude::https://example.invalid/part.adoc[]\n",
        ":allow-uri-read:\n:cache-uri:\n\n"
        "include::https://example.invalid/part.adoc[]\n",
        "\n:allow-uri-read:\n\ninclude::https://example.invalid/part.adoc[]\n",
        ":data-uri:\n:allow-uri-read:\n\n"
        "image::https://example.invalid/image.png[]\n"
        "image::https://example.invalid/image.svg[opts=inline]\n",
        ":stylesheet: https://example.invalid/theme.css\n",
        ":stylesheet: theme.css\n:stylesdir: https://example.invalid/css\n",
        ":remote: https://example.invalid/info\n:docinfo: shared\n"
        ":docinfodir: {remote}\n:allow-uri-read:\n:data-uri:\n",
        ":docinfo: shared\n\n:docinfodir: https://example.invalid/info\n",
    ],
    ids=[
        "docinfo-shared",
        "docinfo-private-footer",
        "normalized-uri",
        "file-uri",
        "docinfo1",
        "docinfo2",
        "uri-include",
        "header-override",
        "body-override",
        "external-images",
        "stylesheet",
        "stylesdir",
        "attribute-reference",
        "docinfo-body-override",
    ],
)
def test_adr_sc_010_renderer_never_fetches_document_references(
    tmp_path: Path,
    document: str,
) -> None:
    """ADR-SC-010: documentの外部参照を実rendererで変換してもfetchを呼ばない。

    Args:
        tmp_path: 文書、HTML、通信監視記録の作成先。
        document: URI参照と属性上書きを含むAsciiDoc断片。
    """
    source = tmp_path / "文書.adoc"
    output = tmp_path / "文書.html"
    source.write_text(
        "= Probe\n" + document + "\nVisible paragraph.\n", encoding="utf-8"
    )
    fetch_log = tmp_path / "fetch.log"
    preload = tmp_path / "deny-network.mjs"
    # 実通信は常に阻止し、呼び出し自体と監視関数の置換を記録する。
    preload.write_text(
        'import { appendFileSync } from "node:fs";\n'
        f"const log = {json.dumps(str(fetch_log))};\n"
        'const denyFetch = async () => { appendFileSync(log, "fetch called\\n"); '
        'throw new Error("network forbidden in test"); };\n'
        "globalThis.fetch = denyFetch;\n"
        'process.on("exit", () => { if (globalThis.fetch !== denyFetch) '
        'appendFileSync(log, "fetch replaced\\n"); });\n',
        encoding="utf-8",
    )
    completed = subprocess.run(
        (
            str(asciidoctor_runtime.resolve_node_executable()),
            "--import",
            preload.as_uri(),
            str(asciidoctor_runtime.RENDERER_PATH),
            "--source",
            str(source),
            "--base-dir",
            str(tmp_path),
            "--output",
            str(output),
        ),
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=30,
        creationflags=subprocess_config.subprocess_creation_flags(),
    )

    assert not fetch_log.exists(), fetch_log.read_text(encoding="utf-8")
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert json.loads(completed.stdout)["success"] is True
    assert "Visible paragraph." in output.read_text(encoding="utf-8")


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_renderer_preserves_local_assets(tmp_path: Path) -> None:
    """ADR-SC-010: tmp_path内の非ASCII include・画像・docinfo・CSSを維持する。

    Args:
        tmp_path: ローカル文書と参照ファイルを配置するスナップショット。
    """
    assets = tmp_path / "補助"
    assets.mkdir()
    (assets / "本文.adoc").write_text("Included local paragraph.\n", encoding="utf-8")
    (assets / "docinfo.html").write_text(
        '<meta name="local-docinfo" content="preserved">\n',
        encoding="utf-8",
    )
    (assets / "画像.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><text>Local SVG</text></svg>',
        encoding="utf-8",
    )
    (assets / "theme.css").write_text("/* local stylesheet */", encoding="utf-8")
    source, output = tmp_path / "文書.adoc", tmp_path / "文書.html"
    source.write_text(
        "= Local\n:docinfo: shared\n:docinfodir: 補助\n"
        ":stylesheet: theme.css\n:stylesdir: 補助\n\n"
        "include::補助/本文.adoc[]\n\nimage::補助/画像.svg[Local image]\n\n"
        "image::補助/画像.svg[opts=inline]\n",
        encoding="utf-8",
    )

    result = convert_asciidoc(source, base_dir=tmp_path, output_file=output)
    html = output.read_text(encoding="utf-8")

    assert result.status == "success"
    assert not result.diagnostics
    assert "Included local paragraph." in html
    assert 'name="local-docinfo"' in html
    assert "local stylesheet" in html
    assert 'src="補助/画像.svg"' in html
    assert "Local SVG" in html


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_converts_with_fixed_safe_options(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-010: 検証済みパスと固定safeオプションで変換する。"""
    source = tmp_path / "guide.adoc"
    output = tmp_path / "guide.html"
    source.write_text("= Guide\n", encoding="utf-8")
    commands: list[tuple[str, ...]] = []
    creation_flags: list[int] = []

    def fake_run(
        command: tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """変換コマンドを記録してHTML生成を模擬する。

        Args:
            command: Node.jsへ渡すコマンド。
            kwargs: subprocess.runのオプション。

        Returns:
            成功JSONを持つ完了結果。
        """
        commands.append(command)
        creationflags = kwargs["creationflags"]
        assert isinstance(creationflags, int)
        creation_flags.append(creationflags)
        output.write_text("<!doctype html><h1>Guide</h1>", encoding="utf-8")
        return subprocess.CompletedProcess(
            command,
            0,
            '{"success":true,"status":"success","diagnostics":[]}',
            "",
        )

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", fake_run)

    result = convert_asciidoc(
        source,
        base_dir=tmp_path,
        output_file=output,
        node_executable=Path("/fixed/node"),
    )

    assert result.output_file == output
    assert commands[0][0] == str(Path("/fixed/node"))
    assert commands[0][-2:] == ("--output", str(output))
    assert creation_flags == [subprocess_config.subprocess_creation_flags()]
    renderer = asciidoctor_runtime.RENDERER_PATH.read_text(encoding="utf-8")
    assert 'safe: "safe"' in renderer
    assert "standalone: true" in renderer
    assert '"allow-uri-read!"' in renderer
    assert '["FATAL", "FAILED"]' in renderer
    assert 'severity === "ERROR"' in renderer


def test_japanese_adjacent_nonconstrained_monospace_renders_as_code(
    tmp_path: Path,
) -> None:
    """日本語文中の非制約等幅記法がcode要素へ変換されることを検証する。"""
    source = tmp_path / "japanese-monospace.adoc"
    output = tmp_path / "japanese-monospace.html"
    source.write_text(
        (
            "= 日本語の等幅記法\n\n"
            "``PATH``から``git``コマンドを実行し、"
            "``+__version__+``識別子、``+ADR-UI-*+``パターン、"
            "``+link:+``記法を表示する。\n"
        ),
        encoding="utf-8",
    )

    result = convert_asciidoc(
        source,
        base_dir=tmp_path,
        output_file=output,
        node_executable=asciidoctor_runtime.resolve_node_executable(),
    )
    html = output.read_text(encoding="utf-8")

    assert result.status == "success"
    assert "<code>PATH</code>から<code>git</code>コマンド" in html
    assert "<code>__version__</code>識別子" in html
    assert "<code>ADR-UI-*</code>パターン" in html
    assert "<code>link:</code>記法" in html
    assert "``PATH``" not in html


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_returns_warnings_and_reports_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-010: 警告を返し、変換失敗を利用者向けエラーにする。"""
    source = tmp_path / "guide.adoc"
    output = tmp_path / "guide.html"
    source.write_text("= Guide\n", encoding="utf-8")

    def warning_run(
        command: tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """警告付き成功応答を返す。"""
        output.write_text("<h1>Guide</h1>", encoding="utf-8")
        return subprocess.CompletedProcess(
            command,
            0,
            (
                '{"success":true,"status":"success","diagnostics":'
                '[{"severity":"WARN","text":"include warning"}]}'
            ),
            "stderr warning",
        )

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", warning_run)
    result = convert_asciidoc(
        source,
        base_dir=tmp_path,
        output_file=output,
        node_executable=Path("/fixed/node"),
    )
    assert result.status == "success"
    assert result.diagnostics == (
        ConversionDiagnostic(severity="WARN", text="include warning"),
        ConversionDiagnostic(severity="WARNING", text="stderr warning"),
    )

    def failure_run(
        command: tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """変換失敗応答を返す。"""
        return subprocess.CompletedProcess(
            command,
            1,
            '{"success":false,"error":"include failed"}',
            "",
        )

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", failure_run)
    with pytest.raises(AsciidoctorRuntimeError, match="include failed"):
        convert_asciidoc(
            source,
            base_dir=tmp_path,
            output_file=output,
            node_executable=Path("/fixed/node"),
        )


@pytest.mark.scenario("ADR-SC-034")
def test_adr_sc_034_keeps_generated_html_for_recoverable_error(
    tmp_path: Path,
) -> None:
    """ADR-SC-034: ERROR診断でも空でないHTMLをdegradedとして返す。"""
    source = tmp_path / "guide.adoc"
    output = tmp_path / "guide.html"
    source.write_text(
        "= Guide\n\nVisible paragraph.\n\ninclude::missing-part.adoc[]\n",
        encoding="utf-8",
    )

    result = convert_asciidoc(
        source,
        base_dir=tmp_path,
        output_file=output,
        node_executable=asciidoctor_runtime.resolve_node_executable(),
    )

    assert result.status == "degraded"
    assert any(diagnostic.severity == "ERROR" for diagnostic in result.diagnostics)
    assert "Visible paragraph." in output.read_text(encoding="utf-8")
    assert str(tmp_path) not in " ".join(
        diagnostic.text for diagnostic in result.diagnostics
    )


@pytest.mark.scenario("ADR-SC-034")
@pytest.mark.parametrize(
    ("stdout", "stderr", "returncode", "write_output", "message"),
    (
        (
            '{"success":false,"error":"conversion exception"}',
            "",
            1,
            True,
            "conversion exception",
        ),
        (
            (
                '{"success":true,"status":"success","diagnostics":'
                '[{"severity":"FATAL","text":"fatal diagnostic"}]}'
            ),
            "",
            0,
            True,
            "回復不能",
        ),
        ("not-json", "", 0, True, "解析できない"),
        (
            "",
            "Error [ERR_MODULE_NOT_FOUND]: Cannot find package '@asciidoctor/core'",
            1,
            False,
            "ERR_MODULE_NOT_FOUND",
        ),
        (
            '{"success":true,"status":"success","diagnostics":[]}',
            "",
            0,
            False,
            "生成されなかった",
        ),
        (
            '{"success":true,"status":"degraded","diagnostics":[]}',
            "",
            0,
            True,
            "一致しない",
        ),
        (
            '{"success":true,"status":"success","diagnostics":[]}',
            "",
            7,
            True,
            "失敗した",
        ),
        (
            '{"success":true,"status":"success","diagnostics":{}}',
            "",
            0,
            True,
            "診断形式",
        ),
    ),
)
def test_adr_sc_034_rejects_failed_or_invalid_conversion_results(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stdout: str,
    stderr: str,
    returncode: int,
    write_output: bool,
    message: str,
) -> None:
    """ADR-SC-034: 回復不能状態と不正応答では生成済みHTMLを採用しない。"""
    source = tmp_path / "guide.adoc"
    output = tmp_path / "guide.html"
    source.write_text("= Guide\n", encoding="utf-8")

    def fake_run(
        command: tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """指定した応答とHTML出力有無を模擬する。

        Args:
            command: Node.jsへ渡すコマンド。
            kwargs: subprocess.runのオプション。

        Returns:
            パラメーターで指定した完了結果。
        """
        if write_output:
            output.write_text("<html><body>Guide</body></html>", encoding="utf-8")
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", fake_run)
    with pytest.raises(AsciidoctorRuntimeError, match=message):
        convert_asciidoc(
            source,
            base_dir=tmp_path,
            output_file=output,
            node_executable=Path("/fixed/node"),
        )


@pytest.mark.scenario("ADR-SC-034")
def test_adr_sc_034_rejects_empty_or_unreadable_generated_html(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-034: 空HTMLと読み取り失敗をfailedとして扱う。"""
    source = tmp_path / "guide.adoc"
    output = tmp_path / "guide.html"
    source.write_text("= Guide\n", encoding="utf-8")

    def fake_run(
        command: tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """空HTMLを伴う正常形式の応答を返す。

        Args:
            command: Node.jsへ渡すコマンド。
            kwargs: subprocess.runのオプション。

        Returns:
            正常形式の完了結果。
        """
        output.write_text("", encoding="utf-8")
        return subprocess.CompletedProcess(
            command,
            0,
            '{"success":true,"status":"success","diagnostics":[]}',
            "",
        )

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", fake_run)
    with pytest.raises(AsciidoctorRuntimeError, match="空である"):
        convert_asciidoc(
            source,
            base_dir=tmp_path,
            output_file=output,
            node_executable=Path("/fixed/node"),
        )

    original_read_text = Path.read_text

    def unreadable_output(path: Path, *args: Any, **kwargs: Any) -> str:
        """生成HTMLだけ読み取り失敗を模擬する。

        Args:
            path: 読み取り対象パス。
            args: Path.read_textの位置引数。
            kwargs: Path.read_textのキーワード引数。

        Returns:
            生成HTML以外の読み取り結果。
        """
        if path == output:
            raise OSError("unreadable")
        return original_read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", unreadable_output)
    with pytest.raises(AsciidoctorRuntimeError, match="読み取れない"):
        convert_asciidoc(
            source,
            base_dir=tmp_path,
            output_file=output,
            node_executable=Path("/fixed/node"),
        )


@pytest.mark.scenario("ADR-SC-034")
def test_adr_sc_034_reports_renderer_output_write_failure(tmp_path: Path) -> None:
    """ADR-SC-034: rendererがHTMLを書き出せない場合をfailedとして扱う。"""
    source = tmp_path / "guide.adoc"
    source.write_text("= Guide\n", encoding="utf-8")

    with pytest.raises(AsciidoctorRuntimeError, match="AsciiDoc変換に失敗した"):
        convert_asciidoc(
            source,
            base_dir=tmp_path,
            output_file=tmp_path,
            node_executable=asciidoctor_runtime.resolve_node_executable(),
        )


@pytest.mark.scenario("ADR-SC-034")
def test_adr_sc_034_decodes_node_output_as_utf8_independent_of_locale(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-034: Node.jsの非ASCII応答を明示UTF-8で取得する。"""
    source = tmp_path / "日本語ガイド.adoc"
    output = tmp_path / "日本語ガイド.html"
    source.write_text("= ガイド\n", encoding="utf-8")
    observed_options: dict[str, object] = {}

    def utf8_run(
        command: tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """非ASCII診断を含むUTF-8応答と起動オプションを返す。

        Args:
            command: Node.jsへ渡すコマンド。
            kwargs: subprocess.runのオプション。

        Returns:
            非ASCII文字を含む成功応答。
        """
        observed_options.update(kwargs)
        output.write_text("<html><body>ガイド</body></html>", encoding="utf-8")
        return subprocess.CompletedProcess(
            command,
            0,
            (
                '{"success":true,"status":"success","diagnostics":'
                '[{"severity":"WARN","text":"日本語の診断"}]}'
            ),
            "",
        )

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", utf8_run)

    result = convert_asciidoc(
        source,
        base_dir=tmp_path,
        output_file=output,
        node_executable=Path("/fixed/node"),
    )

    assert observed_options["encoding"] == "utf-8"
    assert observed_options["errors"] == "strict"
    assert result.diagnostics == (ConversionDiagnostic("WARN", "日本語の診断"),)


@pytest.mark.scenario("ADR-SC-034")
@pytest.mark.parametrize("missing_output", (None, ""))
def test_adr_sc_034_normalizes_missing_or_undecodable_process_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    missing_output: str | None,
) -> None:
    """ADR-SC-034: 未取得・空・復号不能な応答を内部例外なしで正規化する。"""
    source = tmp_path / "guide.adoc"
    output = tmp_path / "guide.html"
    source.write_text("= Guide\n", encoding="utf-8")

    def missing_run(
        command: tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        """未取得または空のstdoutを返す。

        Args:
            command: Node.jsへ渡すコマンド。
            kwargs: subprocess.runのオプション。

        Returns:
            stdoutが未取得または空の完了結果。
        """
        return subprocess.CompletedProcess(command, 0, missing_output, "")

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", missing_run)
    with pytest.raises(AsciidoctorRuntimeError, match="読み取れない|空である"):
        convert_asciidoc(
            source,
            base_dir=tmp_path,
            output_file=output,
            node_executable=Path("/fixed/node"),
        )

    def undecodable_run(command: tuple[str, ...], **kwargs: object) -> None:
        """UTF-8復号失敗を送出する。

        Args:
            command: Node.jsへ渡すコマンド。
            kwargs: subprocess.runのオプション。

        Raises:
            UnicodeDecodeError: UTF-8ではないバイト列を受け取った場合。
        """
        raise UnicodeDecodeError("utf-8", b"\x81", 0, 1, "invalid start byte")

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", undecodable_run)
    with pytest.raises(AsciidoctorRuntimeError, match="UTF-8応答"):
        convert_asciidoc(
            source,
            base_dir=tmp_path,
            output_file=output,
            node_executable=Path("/fixed/node"),
        )


@pytest.mark.scenario("ADR-SC-010")
def test_adr_sc_010_terminates_timed_out_conversion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-010: 上限時間を超えた変換をタイムアウトとして扱う。"""
    source = tmp_path / "guide.adoc"
    source.write_text("= Guide\n", encoding="utf-8")

    def timeout_run(command: tuple[str, ...], **kwargs: object) -> None:
        """subprocessのタイムアウトを模擬する。"""
        raise subprocess.TimeoutExpired(command, 3)

    monkeypatch.setattr(asciidoctor_runtime.subprocess, "run", timeout_run)
    with pytest.raises(AsciidoctorRuntimeError, match="3秒"):
        convert_asciidoc(
            source,
            base_dir=tmp_path,
            output_file=tmp_path / "guide.html",
            timeout_seconds=3,
            node_executable=Path("/fixed/node"),
        )


@pytest.mark.scenario("ADR-SC-011")
def test_adr_sc_011_frozen_runtime_never_falls_back_to_system_node(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-011: 配布物で同梱NodeがなければPATHへフォールバックしない。"""
    monkeypatch.setattr(asciidoctor_runtime.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        asciidoctor_runtime.sys, "_MEIPASS", str(tmp_path), raising=False
    )
    monkeypatch.setattr(
        asciidoctor_runtime.shutil,
        "which",
        lambda command: "/usr/local/bin/node",
    )

    with pytest.raises(AsciidoctorRuntimeError, match="配布物内"):
        asciidoctor_runtime.resolve_node_executable()


@pytest.mark.scenario("ADR-SC-011")
def test_adr_sc_011_configures_platform_subprocess_creation_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-SC-011: Windowsだけ子プロセスのコンソール生成を抑止する。"""
    create_no_window = 0x08000000
    monkeypatch.setattr(subprocess_config.os, "name", "nt")
    monkeypatch.setattr(
        subprocess_config.subprocess,
        "CREATE_NO_WINDOW",
        create_no_window,
        raising=False,
    )

    assert subprocess_config.subprocess_creation_flags() == create_no_window

    monkeypatch.setattr(subprocess_config.os, "name", "posix")
    assert subprocess_config.subprocess_creation_flags() == 0
