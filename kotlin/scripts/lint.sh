#!/usr/bin/env bash
# ktlint (official Kotlin style) for all Kotlin sources. Usage: scripts/lint.sh [--format]
set -euo pipefail
VERSION=1.8.0
BIN="${TMPDIR:-/tmp}/ktlint-$VERSION"
[ -x "$BIN" ] || { curl -sSLo "$BIN" "https://github.com/pinterest/ktlint/releases/download/$VERSION/ktlint" && chmod +x "$BIN"; }
cd "$(dirname "$0")/.."
if [ "${1:-}" = "--format" ]; then "$BIN" --format "src/**/*.kt"; else "$BIN" "src/**/*.kt"; fi
