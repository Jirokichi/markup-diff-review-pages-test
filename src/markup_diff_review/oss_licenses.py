"""ローカルに同梱したOSS通知を安全に読み取り、表示用データを返す。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PLATFORM_LABELS = {"win32": "Windows", "darwin": "macOS", "linux": "Linux"}


def load_oss_notices(package_dir: Path) -> list[dict[str, Any]]:
    """package_dir配下の管理データと原文を検証して表示用の通知を返す。

    Args:
        package_dir: 通常実行またはPyInstallerのパッケージリソースディレクトリ。

    Returns:
        OSS名、版、適用OS、公式リンク、およびエスケープ前の通知文字列。

    Raises:
        OSError: 同梱ファイルを読み取れない場合。
        ValueError: URL、通知パス、原文hashが不正な場合。
    """
    directory = package_dir / "licenses"
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    result = []
    for category in ("python", "runtime"):
        for name, item in sorted(manifest[category].items()):
            url = item["official_url"]
            parsed = urlsplit(url)
            if (
                parsed.scheme not in ("https", "http")
                or not parsed.hostname
                or parsed.username
                or parsed.password
            ):
                raise ValueError("OSSの公式リンクが不正である")
            notices = []
            for notice in item["notices"]:
                relative = Path(notice["path"])
                path = directory / relative
                if (
                    relative.is_absolute()
                    or ".." in relative.parts
                    or not path.resolve().is_relative_to(directory.resolve())
                ):
                    raise ValueError("OSSの通知パスが不正である")
                raw = path.read_bytes()
                if (
                    not raw.strip()
                    or hashlib.sha256(raw).hexdigest() != notice["sha256"]
                ):
                    raise ValueError("OSSの通知原文が一致しない")
                # 保管用の連番を画面へ出さず、配布元の通知文書名を表示する。
                notices.append(
                    {
                        "name": Path(notice["upstream_path"]).name,
                        "text": raw.decode("utf-8"),
                    }
                )
            result.append(
                {
                    "name": name,
                    "version": item["version"],
                    "license": item["license"],
                    "official_url": url,
                    "platforms": " / ".join(
                        PLATFORM_LABELS[value] for value in item["platforms"]
                    ),
                    "notices": notices,
                }
            )
    return result
