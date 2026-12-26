#!/usr/bin/env bash
# Pack the Claude Desktop bundle from committed files only, so that .env, caches
# and other local files can never be included.
# Usage: scripts/pack_bundle.sh OUTPUT.mcpb
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 OUTPUT.mcpb" >&2
  exit 2
fi

output="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
project="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
staging="$(mktemp -d)"
trap 'rm -rf "$staging"' EXIT

git -C "$project" archive HEAD -- \
  manifest.json pyproject.toml uv.lock README.md LICENSE src/ask_piazza \
  | tar -x -C "$staging"
npx --yes @anthropic-ai/mcpb@2.1.2 pack "$staging" "$output"
