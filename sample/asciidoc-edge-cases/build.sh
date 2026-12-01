#!/usr/bin/env bash
set -euo pipefail

# このsample専用のAntora依存関係とplaybookを常に同じ場所から使用する。
sample_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$sample_dir"

if [[ ! -x node_modules/.bin/antora ]]; then
  echo "Antora is not installed. Run 'npm ci' in $sample_dir first." >&2
  exit 1
fi

npm run build
