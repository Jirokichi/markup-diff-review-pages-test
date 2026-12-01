#!/usr/bin/env bash
# 比較件数が多いサンプルを指定してMarkup Diff Reviewを起動する。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPOSITORY_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if ! command -v uv >/dev/null 2>&1; then
  echo "uvが見つからない。READMEの前提条件に従ってuvをインストールする必要がある。" >&2
  exit 1
fi

cd "$REPOSITORY_ROOT"
exec uv run markup-diff-review \
  sample/many-diffs/old-site \
  sample/many-diffs/new-site \
  "$@"
