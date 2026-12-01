#!/usr/bin/env bash
# macOS配布成果物が同梱変換器でAsciiDoc/Markdown比較できることを検証する。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
case "$(uname -m)" in
  arm64) ARTIFACT_ARCH="arm64" ;;
  x86_64) ARTIFACT_ARCH="x64" ;;
  *) echo "対象外のmacOSアーキテクチャである。" >&2; exit 1 ;;
esac
ARTIFACT="${1:-$PROJECT_DIR/dist/markup-diff-review-macos-$ARTIFACT_ARCH}"
if [[ ! -x "$ARTIFACT" ]]; then
  echo "配布成果物を実行できない: $ARTIFACT" >&2
  exit 1
fi

if ! command -v git >/dev/null 2>&1; then
  echo "システムGit 2.30.0以上がPATHに必要である。" >&2
  exit 1
fi

env -u MARKUP_DIFF_REVIEW_NODE PATH="/usr/bin:/bin" "$ARTIFACT" --check-git
env -u MARKUP_DIFF_REVIEW_NODE PATH="/usr/bin:/bin" "$ARTIFACT" --check-runtime

SMOKE_DIR="$(mktemp -d -t markup-diff-review-smoke.XXXXXX)"
trap 'rm -rf "$SMOKE_DIR"' EXIT
git -C "$SMOKE_DIR" init --quiet
git -C "$SMOKE_DIR" config user.email "smoke@example.com"
git -C "$SMOKE_DIR" config user.name "Smoke Test"
printf '= Before\n\nOld paragraph.\n' > "$SMOKE_DIR/guide.adoc"
# 同名混在文書とMarkdown拡張を配布物だけで検証する。
printf '# Guide\n\n- [ ] Task\n\n~~Old~~\n\nNote[^1]\n\n[^1]: Old note\n\n$$x=1$$\n' > "$SMOKE_DIR/guide.md"
git -C "$SMOKE_DIR" add guide.adoc guide.md
git -C "$SMOKE_DIR" commit --quiet -m initial
BEFORE_COMMIT="$(git -C "$SMOKE_DIR" rev-parse HEAD)"
printf '= After\n\nNew paragraph.\n' > "$SMOKE_DIR/guide.adoc"
printf '# Guide\n\n- [x] Task\n\n~~New~~\n\nNote[^1]\n\n[^1]: New note\n\n$$x=2$$\n' > "$SMOKE_DIR/guide.md"
env -u MARKUP_DIFF_REVIEW_NODE PATH="/usr/bin:/bin" "$ARTIFACT" \
  --smoke-adoc "$SMOKE_DIR/guide.adoc" \
  --db "$SMOKE_DIR/review.sqlite3"
env -u MARKUP_DIFF_REVIEW_NODE PATH="/usr/bin:/bin" "$ARTIFACT" \
  --smoke-adoc "$SMOKE_DIR/guide.md" \
  --db "$SMOKE_DIR/markdown-review.sqlite3"
git -C "$SMOKE_DIR" add guide.adoc guide.md
git -C "$SMOKE_DIR" commit --quiet -m after
env -u MARKUP_DIFF_REVIEW_NODE PATH="/usr/bin:/bin" "$ARTIFACT" \
  --git-repository "$SMOKE_DIR" \
  --before-ref "$BEFORE_COMMIT" \
  --after-ref HEAD \
  --smoke-revisions \
  --db "$SMOKE_DIR/revision-review.sqlite3"
