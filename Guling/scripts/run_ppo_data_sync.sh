#!/usr/bin/env zsh
# 把 boot camp（RegimeFramework）已更新的行情/爬取数据同步进 PPO 侧数据源，
# 再增量重建 PPO base_feature（loader 线模型推理依赖的唯一特征源）。
#
#   用法:  zsh Lushan/scripts/run_ppo_data_sync.sh [--force]
#
# 背景（2026-09-12 接入 LoaderPPO 实盘时确认）：
#   - RegimeFramework/dataset/kline_data 是 AshareData/dataset/kline_data 的时间超集
#     （同起点 2020-01-02、重叠段逐字节相同、同 5183 文件）→ 整目录追加安全。
#   - scrap xlsx（涨停/跌停/龙虎）两边同名文件可能内容不同（Regime 侧回补更正过，
#     如 20260827）。默认只拷 PPO 侧缺失的日期文件；重叠且 DIFFER 的文件仅告警，
#     加 --force 才覆盖（覆盖 = 改写历史特征来源，需重建，谨慎）。
#   - 覆盖/新增 scrap 后必须跑 build_all_feature（updown/market/pct_rank 增量重算）。
set -e
cd "$(dirname "$0")/../../.."
# 解释器选择（兼容 Linux/macOS）：PYTHON_BIN 覆盖 → 仓库 .venv → python3
if [[ -n "${PYTHON_BIN:-}" ]]; then
	PY="$PYTHON_BIN"
elif [[ -x ".venv/bin/python" ]]; then
	PY=".venv/bin/python"
else
	PY="python3"
fi
RG=RegimeFramework/dataset
PPO=AshareData/dataset
FORCE=${1:-}

echo "[sync] kline_data (daily + m15) ..."
for k in daily_kline m15_kline; do
	rsync -a --ignore-existing "$RG/kline_data/$k/" "$PPO/kline_data/$k/"
done

echo "[sync] scrap_data ..."
conflict=0
for sub in zhangtingban dietingban longhu; do
	ext=$([ "$sub" = longhu ] && echo json || echo xlsx)
	typeset -A seen
	for f in "$RG/scrap_data/$sub"/*.$ext(N); do
		base=${f:t}
		seen[$base]=1
		dst="$PPO/scrap_data/$sub/$base"
		if [[ ! -e "$dst" ]]; then
			cp "$f" "$dst"
			echo "  + $sub/$base"
		elif ! cmp -s "$f" "$dst"; then
			conflict=$((conflict+1))
			if [[ "$FORCE" == "--force" ]]; then
				cp "$f" "$dst"; echo "  ~ $sub/$base (overwritten)"
			else
				echo "  ! $sub/$base DIFFERS (not overwriting; use --force)"
			fi
		fi
	done
	# PPO 侧有、Regime 侧无的日期（不应发生）仅提示，不删
	for f in "$PPO/scrap_data/$sub"/*.$ext(N); do
		[[ -z "${seen[${f:t}]:-}" ]] && echo "  ? $sub/${f:t} only in PPO (left as-is)"
	done
done
if (( conflict > 0 )) && [[ "$FORCE" != "--force" ]]; then
	echo "[sync] $conflict conflicting scrap file(s) skipped -> rebuilt features will" \
		 "keep the PPO-side (possibly older) version. Re-run with --force to overwrite."
fi

echo "[sync] rebuild PPO base_feature (incremental) ..."
"$PY" AshareData/datautils/dataloaders/feature_build/build_all_feature.py
echo "[sync] done."
