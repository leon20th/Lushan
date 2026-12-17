#!/usr/bin/env bash
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
SCRIPT="RegimeFramework/datautils/kline_scripts/update_kline.py"

attempt=1
while true; do
	echo "[${attempt}] ${SCRIPT}"
	"${PYTHON_BIN}" -u "${SCRIPT}" "$@" && exit 0
	echo "[WARN] failed (exit=$?), retrying…"
	((attempt++))
done