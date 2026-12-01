"""Antora HTML出力フォルダーのHTMLファイル一覧比較を提供する。"""

from __future__ import annotations

from pathlib import Path
from time import perf_counter

from markup_diff_review.comparison_job import current_job_context
from markup_diff_review.logging_config import get_logger
from markup_diff_review.models import SitePage

LOGGER = get_logger(__name__)


def find_html_files(root: Path) -> tuple[str, ...]:
    """指定フォルダー配下のHTMLファイルを相対パスで収集する。

    Args:
        root: Antora HTML出力フォルダー。

    Raises:
        FileNotFoundError: rootが存在しない場合。
        NotADirectoryError: rootがフォルダーではない場合。

    Returns:
        POSIX区切りの相対HTMLパス一覧。
    """
    if not root.exists():
        raise FileNotFoundError(root)
    if not root.is_dir():
        raise NotADirectoryError(root)

    started_at = perf_counter()
    relative_paths: list[str] = []
    for html_path in root.rglob("*.html"):
        _raise_if_job_cancelled()
        if html_path.is_file():
            relative_paths.append(html_path.relative_to(root).as_posix())
    html_files = tuple(sorted(relative_paths))
    LOGGER.info(
        "HTML file scan completed root=%s html_files=%d elapsed_ms=%.1f",
        root,
        len(html_files),
        _elapsed_ms(started_at),
    )
    return html_files


def scan_sites(
    old_site: Path,
    new_site: Path,
    *,
    relative_paths: tuple[str, ...] | None = None,
) -> tuple[SitePage, ...]:
    """old/newサイト配下のHTMLファイルを相対パスで突き合わせる。

    Args:
        old_site: 比較元のAntora HTML出力フォルダー。
        new_site: 比較先のAntora HTML出力フォルダー。
        relative_paths: 指定時はサイト全体を走査せず、この相対パスだけを比較する。

    Returns:
        相対パス順に並んだページ突き合わせ結果。
    """
    started_at = perf_counter()
    LOGGER.info("HTML site scan started old_site=%s new_site=%s", old_site, new_site)
    if relative_paths is None:
        old_paths = set(find_html_files(old_site))
        new_paths = set(find_html_files(new_site))
    else:
        _require_site_directory(old_site)
        _require_site_directory(new_site)
        old_paths = {
            path for path in relative_paths if (old_site / Path(path)).is_file()
        }
        new_paths = {
            path for path in relative_paths if (new_site / Path(path)).is_file()
        }
    pages: list[SitePage] = []

    for relative_path in sorted(old_paths | new_paths):
        _raise_if_job_cancelled()
        old_path = (
            old_site / Path(relative_path) if relative_path in old_paths else None
        )
        new_path = (
            new_site / Path(relative_path) if relative_path in new_paths else None
        )
        if old_path is None:
            presence = "added"
        elif new_path is None:
            presence = "deleted"
        else:
            presence = "common"
        pages.append(
            SitePage(
                relative_path=relative_path,
                old_path=old_path,
                new_path=new_path,
                presence=presence,
            )
        )

    LOGGER.info(
        (
            "HTML site scan completed pages=%d old_html=%d new_html=%d "
            "common=%d added=%d deleted=%d elapsed_ms=%.1f"
        ),
        len(pages),
        len(old_paths),
        len(new_paths),
        len(old_paths & new_paths),
        len(new_paths - old_paths),
        len(old_paths - new_paths),
        _elapsed_ms(started_at),
    )
    return tuple(pages)


def _require_site_directory(root: Path) -> None:
    """対象サイトルートが読み取り可能なディレクトリであることを検証する。

    Args:
        root: 検証するサイトルート。
    """
    if not root.exists():
        raise FileNotFoundError(root)
    if not root.is_dir():
        raise NotADirectoryError(root)


def _elapsed_ms(started_at: float) -> float:
    """開始時刻からの経過時間をミリ秒で返す。

    Args:
        started_at: `perf_counter()`で取得した開始時刻。

    Returns:
        経過ミリ秒。
    """
    return (perf_counter() - started_at) * 1000


def _raise_if_job_cancelled() -> None:
    """比較ジョブ内で実行中の場合だけ中止状態を確認する。"""
    job_context = current_job_context()
    if job_context is not None:
        job_context.raise_if_cancelled()
