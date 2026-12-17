#!/usr/bin/env bash
# Lushan（庐山 K线训练营）依赖安装 + 环境自检。
#
# 安装内容：
#   1) 数据层依赖  AshareData/requirements.txt（numpy/pandas/torch/... ）
#   2) GUI 增量依赖 Lushan/requirements.txt（customtkinter/matplotlib/jieba/orjson/scikit-learn/tensorboard）
#   3) 自检：依赖可导入 + Tk 版本（GUI 要求 Tk >= 8.6）
#
# 解释器选择（优先级）：PYTHON 环境变量 → 仓库 .venv → 自动创建 .venv → 系统 python3
#   GUI 需要 Tk >= 8.6：Apple 自带 Python(3.9) 的 Tk 8.5 在 macOS 上会让窗口白屏/卡死，
#   故推荐用带 Tk>=8.6 的 Python（如 Homebrew python@3.14 + python-tk@3.14）建 .venv：
#       brew install python@3.14 python-tk@3.14
#       /opt/homebrew/bin/python3.14 -m venv .venv
#       PYTHON=.venv/bin/python ./Lushan/setup.sh
#
# 账号 / 扶摇 Key / tushare token / Chrome+chromedriver 由 AshareData/setup.sh 负责（本脚本不涉及）。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

# ---------------- 1. 选择解释器 ----------------
if [ -n "${PYTHON:-}" ]; then
	PY="$PYTHON"
elif [ -x "$ROOT/.venv/bin/python" ]; then
	PY="$ROOT/.venv/bin/python"
else
	# 未指定且无 .venv：用最好的可用 Python 建一个（优先 homebrew 3.14+，其次 python3）
	BASE="${PYTHON_BASE:-}"
	if [ -z "$BASE" ]; then
		for c in /opt/homebrew/bin/python3.14 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 \
		         python3.14 python3.13 python3.12 python3; do
			command -v "$c" >/dev/null 2>&1 && BASE="$(command -v "$c")" && break
		done
	fi
	[ -n "$BASE" ] || { echo "未找到可用的 Python，请安装后再跑（见脚本头部说明）" >&2; exit 1; }
	echo "==> 未发现 .venv，用 ${BASE} 创建 ${ROOT}/.venv"
	"$BASE" -m venv "$ROOT/.venv"
	PY="$ROOT/.venv/bin/python"
fi
echo "==> 解释器：${PY}"
"$PY" -c 'import sys; print("    Python", sys.version.split()[0])'
"$PY" -m pip install -q -U pip

# ---------------- 2. 安装依赖 ----------------
echo "==> 数据层依赖（AshareData/requirements.txt）"
"$PY" -m pip install -r "$ROOT/AshareData/requirements.txt"

echo "==> Lushan GUI 依赖（Lushan/requirements.txt）"
"$PY" -m pip install -r "$HERE/requirements.txt"

# ---------------- 3. 自检 ----------------
echo "==> 自检"
"$PY" <<'PY'
import importlib
import sys

mods = ["customtkinter", "matplotlib", "jieba", "orjson",
        "numpy", "pandas", "pypinyin", "torch", "sklearn", "tensorboard"]
missing = []
for m in mods:
    try:
        importlib.import_module(m)
    except Exception as e:                                  # noqa: BLE001
        missing.append(f"{m} ({type(e).__name__}: {e})")

try:
    import tkinter
    tk_ver = tkinter.TkVersion
except Exception as e:                                      # noqa: BLE001
    tk_ver = None
    missing.append(f"tkinter ({type(e).__name__}: {e})")

if tk_ver is not None:
    print(f"    Tk {tk_ver}")
    if tk_ver < 8.6:
        print("    [WARN] Tk < 8.6：Apple 自带 Tk 8.5 在 macOS 上会白屏/卡死。"
              "请用带 Tk>=8.6 的 Python 建 .venv（见脚本头部说明）", file=sys.stderr)

if missing:
    print("    [FAIL] 缺少依赖：" + "; ".join(missing), file=sys.stderr)
    sys.exit(1)
print("    依赖齐全 ✔")
PY

echo
echo "完成。启动：./run_lushan.sh"
echo "（账号 / chromedriver 未配置时，先跑 AshareData/setup.sh）"
