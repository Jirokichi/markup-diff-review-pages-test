"""GitとNode.jsの子プロセスへ適用するOS共通設定を提供する。"""

from __future__ import annotations

import os
import subprocess


def subprocess_creation_flags() -> int:
    """子プロセスのOS別作成フラグを返す。

    Returns:
        Windowsではコンソール生成を抑止するCREATE_NO_WINDOW、それ以外では0。
    """
    # GUI exeからコンソール形式のGit・Node.jsを起動しても窓を作らない。
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
