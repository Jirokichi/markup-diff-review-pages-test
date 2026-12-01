#!/usr/bin/env bash
# macOS配布向けの固定Node.jsとAsciidoctor.js依存を検証して準備する。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
NODE_VERSION="24.22.1"
MACHINE="$(uname -m)"

case "$MACHINE" in
  arm64)
    NODE_ARCHIVE="node-v${NODE_VERSION}-darwin-arm64.tar.xz"
    NODE_SHA256="654ba79de6155647e22321932b45f2a1ccb705976cc337c9b8e278beb085a628"
    ;;
  x86_64)
    NODE_ARCHIVE="node-v${NODE_VERSION}-darwin-x64.tar.xz"
    NODE_SHA256="65e450f90a6eaacd5000f611861c4ce65fadc87f813795dc4ed0c0e5f2fca2d4"
    ;;
  *)
    echo "対象外のmacOSアーキテクチャである: $MACHINE" >&2
    exit 1
    ;;
esac

CACHE_DIR="$PROJECT_DIR/build/runtime-cache/node"
ARCHIVE_PATH="$CACHE_DIR/$NODE_ARCHIVE"
NODE_STAGE_DIR="$PROJECT_DIR/src/markup_diff_review/runtime/node"
ASCIIDOCTOR_DIR="$PROJECT_DIR/src/markup_diff_review/runtime/asciidoctor"
mkdir -p "$CACHE_DIR" "$NODE_STAGE_DIR"

if [[ ! -f "$ARCHIVE_PATH" ]]; then
  curl --fail --location --retry 3 \
    "https://nodejs.org/dist/v${NODE_VERSION}/${NODE_ARCHIVE}" \
    --output "$ARCHIVE_PATH"
fi

ACTUAL_SHA256="$(shasum -a 256 "$ARCHIVE_PATH" | awk '{print $1}')"
if [[ "$ACTUAL_SHA256" != "$NODE_SHA256" ]]; then
  echo "Node.js配布物のSHA-256が一致しない: $NODE_ARCHIVE" >&2
  exit 1
fi

EXTRACT_DIR="$(mktemp -d -t markup-diff-review-node.XXXXXX)"
trap 'rm -rf "$EXTRACT_DIR"' EXIT
tar -xJf "$ARCHIVE_PATH" -C "$EXTRACT_DIR"
EXTRACTED_ROOT="$EXTRACT_DIR/${NODE_ARCHIVE%.tar.xz}"
install -m 755 "$EXTRACTED_ROOT/bin/node" "$NODE_STAGE_DIR/node"
install -m 644 "$EXTRACTED_ROOT/LICENSE" "$NODE_STAGE_DIR/LICENSE"

(
  cd "$ASCIIDOCTOR_DIR"
  npm ci --omit=dev --ignore-scripts
)

"$NODE_STAGE_DIR/node" --version
echo "Asciidoctor.js runtime prepared for macOS $MACHINE."
