"""Gitスナップショットの文書をHTML変換し、比較セッションとして登録する。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from markup_diff_review.asciidoctor_runtime import (
    AsciidoctorRuntimeError,
    ConversionResult,
)
from markup_diff_review.comparison_session import (
    ComparisonSession,
    ComparisonSessionStore,
    ConversionReport,
    create_conversion_report,
)
from markup_diff_review.comparison_job import current_job_context
from markup_diff_review.git_asciidoc import create_git_comparison_snapshot
from markup_diff_review.document_conversion import convert_document, document_html_path

AsciidocConverter = Callable[..., ConversionResult]


def prepare_git_comparison(
    source_file: Path,
    session_store: ComparisonSessionStore,
    *,
    converter: AsciidocConverter = convert_document,
) -> ComparisonSession:
    """HEAD版と現在版をHTMLへ変換して比較セッションを作成する。

    Args:
        source_file: 利用者が選択したGit管理文書ファイル。
        session_store: 生成物の所有権を引き継ぐセッションストア。
        converter: テスト時に差し替え可能な文書変換関数。

    Returns:
        登録済みの比較セッション。
    """
    source = source_file.expanduser().resolve(strict=False)
    snapshot = create_git_comparison_snapshot(source)
    # 既存AsciiDocパスを維持し、Markdownは元拡張子を保持する。
    relative_html = document_html_path(snapshot.relative_source)
    conversion_reports: list[ConversionReport] = []
    job_context = current_job_context()
    if job_context is not None:
        job_context.begin_step(
            3,
            total_units=2 if snapshot.source_exists_at_head else 1,
        )
    try:
        old_output = snapshot.head_root / relative_html
        if snapshot.source_exists_at_head:
            try:
                old_result = converter(
                    snapshot.head_root / snapshot.relative_source,
                    base_dir=snapshot.head_root,
                    output_file=old_output,
                )
            except AsciidoctorRuntimeError as exc:
                raise AsciidoctorRuntimeError(
                    f"HEAD版の{snapshot.relative_source.as_posix()}の{exc}"
                ) from exc
            conversion_reports.append(
                create_conversion_report(
                    old_result,
                    side="before",
                    side_label="HEAD版",
                    source_path=snapshot.relative_source.as_posix(),
                )
            )
            if job_context is not None:
                job_context.advance()
        elif old_output.exists():
            # 未追跡文書に対応する既存HTMLを変更前として誤表示しない。
            old_output.unlink()

        try:
            current_result = converter(
                snapshot.current_root / snapshot.relative_source,
                base_dir=snapshot.current_root,
                output_file=snapshot.current_root / relative_html,
            )
        except AsciidoctorRuntimeError as exc:
            raise AsciidoctorRuntimeError(
                f"現在版の{snapshot.relative_source.as_posix()}の{exc}"
            ) from exc
        conversion_reports.append(
            create_conversion_report(
                current_result,
                side="after",
                side_label="現在版",
                source_path=snapshot.relative_source.as_posix(),
            )
        )
        if job_context is not None:
            job_context.advance()
            job_context.raise_if_cancelled()
        return session_store.create(
            snapshot,
            source_file=source,
            relative_html_path=relative_html.as_posix(),
            conversion_reports=tuple(conversion_reports),
        )
    except Exception:
        snapshot.close()
        raise
