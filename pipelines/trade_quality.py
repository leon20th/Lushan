#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘每笔交易的质量分结算：从 history（date/action/nav/position）还原交易，
用正式区的结算分公式（core/trade_score.py 同款常数）给每笔打分，返回单票总分。"""

import numpy as np

from PPOFramework.kline_model.kline_ppo_model.core.trade_score import (
	B2Z_PNL, B2Z_TOP, DD_SCALE, DEADHOLD_K, DEADHOLD_PNL, EXIT_SCALE,
	K_CENTERS, K_EDGES, SHORT_HOLD, SHORT_K, TOP_GATE, W_DD, W_EXIT, W_HOLD)


def trade_quality_scores(history: list) -> tuple:
	"""history（每交易日一条 {date_int, position, nav}）→ (总分, 已结算笔数)。

	与离线口径一致：只算「买入可见」的完整平仓交易；未平仓段与窗口前继承的
	持仓段（买入不可见）不结算。分数=形状分−持有桶中心（中心化，均值≈0）。
	"""
	if not history:
		return 0.0, 0
	h = sorted(history, key=lambda e: int(e.get("date_int", 0)))
	pos = np.asarray([int(e.get("position", 0)) for e in h], dtype=np.int64)
	nav = np.asarray([float(e.get("nav", 1.0)) for e in h], dtype=np.float64)
	# 持有天数：有 di（组合口径，history 稀疏）用交易日序号差；否则用条目数（单票口径，逐日）。
	has_di = all(e.get("di") is not None for e in h)
	di = np.asarray([int(e.get("di", 0)) for e in h], dtype=np.int64) if has_di else None
	held = pos > 0
	prev_held = np.concatenate([[False], held[:-1]])
	nxt_held = np.concatenate([held[1:], [False]])
	total, n = 0.0, 0
	for t0 in np.flatnonzero(held & ~prev_held):          # 买入日（pos 0→1）
		if h[t0].get("action") != "buy":
			continue                                     # 买入不可见（承接持仓段）不结算
		seg = np.flatnonzero((~held & prev_held)[t0:])    # 买入日之后第一个卖出日（pos 1→0）
		if not len(seg):
			continue                                     # 未平仓段不结算
		t1 = int(t0 + seg[0])
		p = nav[t0:t1 + 1] / max(nav[t0], 1e-12)
		pnl = float(p[-1] - 1.0)
		top = float(p.max() - 1.0)
		mdd = float((1.0 - p / np.maximum.accumulate(p)).max())
		eg = float(1.0 - p[-1] / p.max()) if p.max() > 0 else 0.0
		k = int(di[t1] - di[t0] + 1) if has_di else int(t1 - t0 + 1)
		s_dd = min(max(1.0 - mdd / DD_SCALE, 0.0), 1.0)
		s_exit = min(max(1.0 - eg / EXIT_SCALE, 0.0), 1.0) \
			* min(max(top / TOP_GATE, 0.0), 1.0)
		if (k >= DEADHOLD_K and pnl <= DEADHOLD_PNL) or (top >= B2Z_TOP and pnl <= B2Z_PNL):
			s_hold = 0.0
		elif k <= SHORT_K:
			s_hold = SHORT_HOLD
		else:
			s_hold = 1.0
		shape = W_DD * s_dd + W_EXIT * s_exit + W_HOLD * s_hold
		# 桶边界右开：k≤2→c0, k=3→c1, k=4-5→c2, k=6-10→c3, k≥11→c4（与离线拟合分桶一致）
		center = K_CENTERS[int(np.searchsorted(K_EDGES, k, side="right"))]
		total += float(shape - center)
		n += 1
	return float(total), int(n)
