#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘 tab 共享常量与工具函数."""


def _normalize_code(code: str) -> str:
	"""Strip exchange prefix: 'sh.600000' → '600000'."""
	return code.split(".", 1)[-1] if "." in code else code


ACTION_DISPLAY = {
	"buy":     ("买入", "danger"),
	"sell":    ("卖出", "accent"),
	"hold":    ("持股", "warn"),
	"observe": ("观望", "muted"),
	"st_exit": ("ST强平", "accent"),
}

FILTER_COLUMN_TYPES = {
	"code": "text",
	"name": "text",
	"day_status": "text",
	"kpl_theme": "text",
	"gain5": "number",
	"position": "text",
	"terminal_return": "number",
	"last_trade_return": "number",
	"last_action": "text",
	"prob_buy": "number",
	"prob_sell": "number",
	"prob_hold": "number",
	"prob_observe": "number",
	"trade_count": "number",
	"nav": "number",
}

# Sentinel row dict used to mark the '+' add-row at the bottom of watchlist tables.
_ADD_ROW_SENTINEL = {"__add_row__": True}


def compute_snapshot_stats(stocks: dict) -> dict:
	"""模型快照统计：总数 / 持仓 / 最新日买卖 / 平均收益 / 正收益占比 / 平均交易次数."""
	n = len(stocks)
	held = 0
	traded = 0
	rets: list = []
	trades = 0
	last: list = []
	latest = ""
	for rec in stocks.values():
		if int(rec.get("position", 0) or 0) > 0:
			held += 1
		if int(rec.get("trade_count", 0) or 0) > 0:
			traded += 1
		rets.append(float(rec.get("terminal_return", 0.0) or 0.0))
		trades += int(rec.get("trade_count", 0) or 0)
		hist = rec.get("history", [])
		if hist:
			d = str(hist[-1].get("date", ""))
			last.append((d, str(hist[-1].get("action", ""))))
			if d > latest:
				latest = d
	buys = sum(1 for d, a in last if d == latest and a == "buy")
	sells = sum(1 for d, a in last if d == latest and a == "sell")
	return {
		"n": n,
		"held": held,
		"traded": traded,
		"latest": latest,
		"buys": buys,
		"sells": sells,
		"mean_ret": (sum(rets) / n) if n else 0.0,
		"pos_ratio": (sum(1 for r in rets if r > 0) / n) if n else 0.0,
		"mean_trades": (trades / n) if n else 0.0,
	}
