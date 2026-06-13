#!/usr/bin/env bash
# Fetch Google's canonical GA4 OKF bundle as a local reference to compare
# this tool's output against. The bundle is NOT vendored into this repo
# because it is published by Google under the Apache-2.0 license in
# GoogleCloudPlatform/knowledge-catalog; we download it on demand instead.
#
# Usage:  ./examples/fetch-reference-bundle.sh
# Output: examples/ga4-official/  (Markdown concept files, no viz.html)
set -euo pipefail

DEST="$(cd "$(dirname "$0")" && pwd)/ga4-official"
RAW="https://raw.githubusercontent.com/GoogleCloudPlatform/knowledge-catalog/main"
API="https://api.github.com/repos/GoogleCloudPlatform/knowledge-catalog/git/trees/main?recursive=1"

rm -rf "$DEST"; mkdir -p "$DEST"
echo "Resolving file list from GoogleCloudPlatform/knowledge-catalog ..."
paths=$(curl -fsSL "$API" | python3 -c "import sys,json;[print(b['path']) for b in json.load(sys.stdin)['tree'] if b['path'].startswith('okf/bundles/ga4/') and b['path'].endswith('.md')]")

while IFS= read -r p; do
  rel="${p#okf/bundles/ga4/}"
  mkdir -p "$DEST/$(dirname "$rel")"
  curl -fsSL "$RAW/$p" -o "$DEST/$rel"
  echo "  $rel"
done <<< "$paths"

echo "Done -> $DEST  (Google content, Apache-2.0)"
