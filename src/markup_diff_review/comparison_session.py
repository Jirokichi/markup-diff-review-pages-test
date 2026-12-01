"""Git比較の一時セッションを上限数とTTL付きで管理する。"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from secrets import token_urlsafe
import threading
from time import monotonic
from typing import Literal, Protocol

from markup_diff_review.asciidoctor_runtime import (
    AsciidoctorRuntimeError,
    ConversionDiagnostic,
    ConversionResult,
)
from markup_diff_review.logging_config import get_logger

DEFAULT_MAX_SESSIONS = 5
DEFAULT_SESSION_TTL_SECONDS = 60 * 60
LOGGER = get_logger(__name__)

GitChangeStatus = Literal["added", "modified", "deleted"]
GitComparisonMode = Literal["git_asciidoc", "git_revisions"]
ConversionSide = Literal["before", "after"]
ConversionReportStatus = Literal["success", "degraded", "failed"]


class ComparisonSnapshot(Protocol):
    """比較セッションが所有する一時スナップショットの契約である。"""

    @property
    def head_root(self) -> Path:
        """比較元の一時ルートを返す。"""
        ...

    @property
    def current_root(self) -> Path:
        """比較先の一時ルートを返す。"""
        ...

    @property
    def repository_root(self) -> Path:
        """元Gitリポジトリルートを返す。"""
        ...

    def close(self) -> None:
        """一時スナップショットを破棄する。"""


@dataclass(frozen=True, slots=True)
class GitPageChange:
    """Git上の文書変更と対応するHTMLパスを保持する。"""

    source_path: str
    html_path: str
    status: GitChangeStatus


@dataclass(frozen=True, slots=True)
class ConversionReport:
    """比較内の一つの文書変換状態と診断を保持する。"""

    side: ConversionSide
    side_label: str
    source_path: str
    status: ConversionReportStatus
    diagnostics: tuple[ConversionDiagnostic, ...]
    failure_reason: str | None = None


def create_conversion_report(
    result: ConversionResult,
    *,
    side: ConversionSide,
    side_label: str,
    source_path: str,
) -> ConversionReport:
    """変換結果へ比較側と相対パスを付けて診断をログへ記録する。

    Args:
        result: ランタイムが返した変換結果。
        side: 比較元または比較先を表す安定した識別子。
        side_label: 画面とログへ表示する比較側の名前。
        source_path: Gitリポジトリからの文書相対パス。

    Returns:
        比較セッションへ保存する変換レポート。
    """
    report = ConversionReport(
        side=side,
        side_label=side_label,
        source_path=source_path,
        status=result.status,
        diagnostics=result.diagnostics,
    )
    LOGGER.info(
        "Document conversion result side=%s source=%s status=%s diagnostics=%d",
        side_label,
        source_path,
        result.status,
        len(result.diagnostics),
    )
    for diagnostic in result.diagnostics:
        LOGGER.warning(
            "Document conversion diagnostic side=%s source=%s severity=%s message=%s",
            side_label,
            source_path,
            diagnostic.severity,
            diagnostic.text,
        )
    return report


def create_failed_conversion_report(
    error: AsciidoctorRuntimeError,
    *,
    side: ConversionSide,
    side_label: str,
    source_path: str,
) -> ConversionReport:
    """文書固有の変換失敗へ比較側と相対パスを付けて記録する。

    Args:
        error: 文書変換から返された文書固有の失敗。
        side: 比較元または比較先を表す安定した識別子。
        side_label: 画面とログへ表示する比較側の名前。
        source_path: Gitリポジトリからの文書相対パス。

    Returns:
        比較セッションへ保存するfailed変換レポート。
    """
    reason = str(error).strip() or "不明な変換エラー"
    report = ConversionReport(
        side=side,
        side_label=side_label,
        source_path=source_path,
        status="failed",
        diagnostics=(),
        failure_reason=reason,
    )
    LOGGER.error(
        "Document conversion failed side=%s source=%s reason=%s",
        side_label,
        source_path,
        reason,
    )
    return report


@dataclass(frozen=True, slots=True)
class ComparisonSession:
    """Git比較のスナップショット、表示対象、診断情報を保持する。"""

    session_id: str
    snapshot: ComparisonSnapshot
    mode: GitComparisonMode
    source_file: Path | None
    repository_root: Path
    relative_html_paths: tuple[str, ...]
    git_changes: tuple[GitPageChange, ...]
    conversion_reports: tuple[ConversionReport, ...]
    before_ref: str | None
    after_ref: str | None
    before_commit: str | None
    after_commit: str | None
    accessed_at: float

    @property
    def relative_html_path(self) -> str:
        """単一文書比較と互換の先頭HTML相対パスを返す。

        Returns:
            先頭HTML相対パス。対象がない場合は空文字。
        """
        return self.relative_html_paths[0] if self.relative_html_paths else ""


class ComparisonSessionStore:
    """プロセス内のGit比較セッションを期限付きで所有する。"""

    def __init__(
        self,
        *,
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
    ) -> None:
        """セッションストアを初期化する。

        Args:
            max_sessions: 同時に保持する最大セッション数。
            ttl_seconds: 最終アクセスから期限切れになる秒数。
        """
        if max_sessions < 1 or ttl_seconds < 1:
            raise ValueError("max_sessions and ttl_seconds must be positive")
        self._max_sessions = max_sessions
        self._ttl_seconds = ttl_seconds
        self._sessions: OrderedDict[str, ComparisonSession] = OrderedDict()
        self._lock = threading.RLock()

    def create(
        self,
        snapshot: ComparisonSnapshot,
        *,
        source_file: Path | None = None,
        relative_html_path: str | None = None,
        relative_html_paths: tuple[str, ...] = (),
        mode: GitComparisonMode = "git_asciidoc",
        git_changes: tuple[GitPageChange, ...] = (),
        conversion_reports: tuple[ConversionReport, ...] = (),
        before_ref: str | None = None,
        after_ref: str | None = None,
        before_commit: str | None = None,
        after_commit: str | None = None,
    ) -> ComparisonSession:
        """新しい比較セッションを登録する。

        Args:
            snapshot: ストアが所有権を引き継ぐ一時スナップショット。
            source_file: 単一文書比較で利用者が選択した文書ファイル。
            relative_html_path: 単一文書比較のHTML相対パス。
            relative_html_paths: 差分エンジンへ渡すHTML相対パス列。
            mode: Git比較方式。
            git_changes: Git上の変更種別。
            conversion_reports: 変換単位の状態と構造化診断。
            before_ref: 利用者が入力した比較元リビジョン。
            after_ref: 利用者が入力した比較先リビジョン。
            before_commit: 解決済み比較元commit ID。
            after_commit: 解決済み比較先commit ID。

        Returns:
            登録済みセッション。
        """
        paths = relative_html_paths
        if relative_html_path is not None:
            if paths and paths != (relative_html_path,):
                raise ValueError("relative_html_path and relative_html_paths conflict")
            paths = (relative_html_path,)
        with self._lock:
            self._expire_locked()
            while len(self._sessions) >= self._max_sessions:
                _, evicted = self._sessions.popitem(last=False)
                evicted.snapshot.close()
                LOGGER.info(
                    "Git comparison session evicted session=%s", evicted.session_id
                )
            session = ComparisonSession(
                session_id=token_urlsafe(24),
                snapshot=snapshot,
                mode=mode,
                source_file=source_file,
                repository_root=snapshot.repository_root,
                relative_html_paths=paths,
                git_changes=git_changes,
                conversion_reports=conversion_reports,
                before_ref=before_ref,
                after_ref=after_ref,
                before_commit=before_commit,
                after_commit=after_commit,
                accessed_at=monotonic(),
            )
            self._sessions[session.session_id] = session
            LOGGER.info(
                (
                    "Git comparison session created session=%s mode=%s pages=%d "
                    "degraded=%d failed=%d diagnostics=%d"
                ),
                session.session_id,
                mode,
                len(paths),
                sum(report.status == "degraded" for report in conversion_reports),
                sum(report.status == "failed" for report in conversion_reports),
                sum(len(report.diagnostics) for report in conversion_reports),
            )
            return session

    def get(self, session_id: str) -> ComparisonSession | None:
        """有効なセッションを取得して最終アクセス時刻を更新する。

        Args:
            session_id: URLで持ち回るランダムなセッション識別子。

        Returns:
            有効なセッション。存在しないか期限切れの場合はNone。
        """
        with self._lock:
            self._expire_locked()
            session = self._sessions.pop(session_id, None)
            if session is None:
                return None
            updated = replace(session, accessed_at=monotonic())
            self._sessions[session_id] = updated
            return updated

    def discard(self, session_id: str) -> bool:
        """未使用の比較セッションと所有する一時ファイルを破棄する。

        Args:
            session_id: 破棄対象のセッション識別子。

        Returns:
            有効なセッションを破棄した場合はTrue。
        """
        with self._lock:
            self._expire_locked()
            session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        session.snapshot.close()
        LOGGER.info("Git comparison session discarded session=%s", session_id)
        return True

    def close(self) -> None:
        """保持する全セッションと一時ファイルを破棄する。

        Args:
            なし。
        """
        with self._lock:
            sessions = tuple(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.snapshot.close()
        if sessions:
            LOGGER.info("Git comparison sessions closed count=%d", len(sessions))

    def _expire_locked(self) -> None:
        """呼び出し元がロックを保持した状態で期限切れセッションを破棄する。"""
        threshold = monotonic() - self._ttl_seconds
        expired_ids = [
            session_id
            for session_id, session in self._sessions.items()
            if session.accessed_at < threshold
        ]
        for session_id in expired_ids:
            self._sessions.pop(session_id).snapshot.close()
            LOGGER.info("Git comparison session expired session=%s", session_id)
