#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘 tab 共享常量与工具函数."""

import re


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

# 列筛选类型：组件内定义，此处 re-export 兼容旧引用。
from Lushan.ui.stock_table import FILTER_COLUMN_TYPES  # noqa: F401

# Sentinel row dict used to mark the '+' add-row at the bottom of watchlist tables.
_ADD_ROW_SENTINEL = {"__add_row__": True}

# 题材/细分中的括号注释（如 智能电网(电气设备) / 医药（基因疗法））展示时剔除。
_PAREN_RE = re.compile(r"[（(][^（()）]*[）)]")


def format_kpl_theme(hit: dict, status_date: str) -> str:
	"""开盘啦归类显示文本: 题材·细分（括号注释剔除）。

	板数仅当涨停就发生在当天时追加——历史涨停的连板文本不代表当前状态。"""
	if not hit:
		return ""
	parts = [_PAREN_RE.sub("", hit.get("theme") or hit.get("zs_name") or "").strip()]
	seg = _PAREN_RE.sub("", hit.get("segment") or "").strip()
	if seg and seg != parts[0]:
		parts.append(seg)
	if (str(hit.get("date") or "") == status_date
			and int(hit.get("boards") or 0) >= 2 and hit.get("board_txt")):
		parts.append(hit["board_txt"])
	return "·".join(p for p in parts if p)


# KPL题材列悬停提示缓存：{code: (标题, 正文)}，parquet 变更自动失效。
_LIMIT_TIP_CACHE: dict = {}


def limit_reason_tip(code: str):
	"""KPL题材列悬停：(涨停原因标签, 编号正文) 二元组；无事件返回 ''。

	整表一次读（code→最近涨停事件）后台线程预热，悬停零 IO。"""
	import os
	import threading
	import pandas as pd
	from AshareData.paths import BUILT_DATA_DIR
	parquet = f"{BUILT_DATA_DIR}/misc/limit_events.parquet"
	code = _normalize_code(str(code)).zfill(6)
	mt = os.path.getmtime(parquet)
	if _LIMIT_TIP_CACHE.get("__mt__") != mt:
		_LIMIT_TIP_CACHE.clear()
		_LIMIT_TIP_CACHE["__mt__"] = mt

		def _warm():
			df = pd.read_parquet(
				parquet, columns=["code", "date", "tip_title", "tip_body"],
				filters=[("direction", "=", "up")])
			df = df.sort_values("date").groupby("code", sort=False).tail(1)
			for r in df.itertuples():
				title, body = str(r.tip_title or ""), str(r.tip_body or "")
				_LIMIT_TIP_CACHE[str(r.code)] = (
					(title, body) if (title.strip() or body.strip()) else "")

		threading.Thread(target=_warm, daemon=True).start()
	return _LIMIT_TIP_CACHE.get(code, "")


def none_last(value, reverse: bool = False):
	"""排序键：None 永远排最后（升降序均是）。"""
	if value is None:
		return (1, "") if not reverse else (-1, "")
	return (0, value)


def build_live_rows(store, record_key, data, *, code_filter=None,
					sort_column=None, sort_reverse: bool = True,
					c1430: bool = False) -> list:
	"""构建实盘股票列表行（实盘页/题材池同一份数据口径）；返回排序后的行 dict 列表。

	code_filter=股票代码集合（None=全部）；sort_column=None 时按 _sort_key 默认序。
	"""
	if not store.has_model(record_key):
		return []
	rows = list(_base_rows(store, record_key, data, c1430))
	if code_filter is not None:
		rows = [r for r in rows if r.get("code") in code_filter]
	if sort_column:
		key_map = {
				"terminal_return": "_terminal_ret",
				"last_trade_return": "_last_trade_ret",
				"nav": "_nav",
				"quality_score": "_quality_score",
				"prob_buy": "_prob_buy",
				"prob_sell": "_prob_sell",
				"prob_hold": "_prob_hold",
				"prob_observe": "_prob_observe",
				"trade_count": "_trade_count",
				"gain5": "_gain5",
		}
		internal_key = key_map.get(sort_column, sort_column)
		rows.sort(
				key=lambda r, k=internal_key: none_last(r.get(k), reverse=sort_reverse),
				reverse=sort_reverse)
	else:
		rows.sort(
				key=lambda r: none_last(r.get("_sort_key"), reverse=sort_reverse),
				reverse=sort_reverse)
	return rows


# 行构建缓存：{(record_key, 口径, updated_at): 基础行}——换池/筛选/换页零重建。
_ROWS_CACHE: dict = {}


def _base_rows(store, record_key, data, c1430: bool) -> list:
	"""基础行（未筛选未排序）缓存；记录桶更新（更新实盘）自动失效。"""
	ck = (record_key, bool(c1430), str(store.model_meta(record_key).get("updated_at", "")))
	if ck in _ROWS_CACHE:
		return _ROWS_CACHE[ck]
	rows = _build_base_rows(store, record_key, data, c1430)
	_ROWS_CACHE.clear()          # 行 dict 体量大，只保留最近一份
	_ROWS_CACHE[ck] = rows
	return rows


def _build_base_rows(store, record_key, data, c1430: bool) -> list:
	stocks = store.stock_records(record_key)
	latest_date = store.dataset_latest_date(record_key)

	# 开盘啦最近涨停归类（惰性索引；parquet 变更自动重载）。
	kpl_hits = data.get_kpl_latest_hits()

	# 当天状态数据日：与本模型记录对应的数据日期一致（当天状态 / KPL板数 /
	# 5日涨幅均截至该日）；无模型日期时才回退数据集 meta 最新日期。
	status_date = str(latest_date or "").replace("-", "")
	status_date = status_date or str(
		data.get_dataset_meta().get("latest_date", ""))[:10].replace("-", "")
	limit_store = data.get_limit_reason_store()
	up_codes = limit_store.codes_by_date("up", status_date) if status_date else set()
	down_codes = limit_store.codes_by_date("down", status_date) if status_date else set()
	suspended_codes = {c for c, since in data.get_suspended_stocks().items()
					   if since.replace("-", "") <= status_date} if status_date else set()

	# 末笔收益率口径：当天持股 / 当天刚卖 = 上一次买入价 → 当天收盘（价格口径，
	# 不依赖被仿真日冻结的账户净值）；其余（早先已平仓）无当前末笔 → "--"。
	model_date = str(latest_date or "").replace("-", "") or status_date
	model_date_iso = (f"{model_date[:4]}-{model_date[4:6]}-{model_date[6:]}"
					  if len(model_date) == 8 else "")

	rows = []
	for code, rec in stocks.items():
		pos = int(rec.get("position", 0))
		terminal_ret = float(rec.get("terminal_return", 0.0))
		hist = rec.get("history") or []
		just_sold = bool(hist) and hist[-1].get("action") == "sell" \
			and str(hist[-1].get("date")) == model_date_iso
		if pos > 0 or just_sold:
			entry_price = float((rec.get("carry_state") or {}).get("entry_price") or 0.0)
			close_now = (data.get_close_on(code, model_date, c1430=c1430)
						 if (entry_price > 0 and model_date) else None)
			last_trade_ret = (close_now / entry_price - 1.0) if close_now \
				else rec.get("last_trade_return")
		else:
			last_trade_ret = None
		last_action = rec.get("last_action", "observe")
		probs = rec.get("last_action_probs", {})
		trade_count = int(rec.get("trade_count", 0))
		nav = float(rec.get("nav", 1.0))

		# KPL题材: 取最近一次开盘啦涨停归类（实体化解析：复合组按 primary 实体）；
		# 板数仅当该次涨停就是当天时显示。
		pure_code = code.split(".", 1)[-1] if "." in code else code
		kpl_theme = format_kpl_theme(kpl_hits.get(pure_code), status_date)
		# 5日涨幅/当天涨幅：c1430 实盘按 1430 口径（kline_1430）取，其余按日线。
		gain5 = (data.get_gain_over(code, status_date, 5, c1430=c1430)
				 if status_date else None)
		day_change = (data.get_day_change(code, status_date, c1430=c1430)
					  if status_date else None)

		# 当天状态: 涨停/跌停优先，其次停牌，其余正常（c1430 实盘=14:30 判板）。
		if c1430:
			_st = data.get_day_status_1430(code, status_date) if status_date else 0
			if _st == 1:
				day_status = "涨停"
			elif _st == -1:
				day_status = "跌停"
			elif pure_code in suspended_codes:
				day_status = "停牌"
			else:
				day_status = "正常"
		elif pure_code in up_codes:
			day_status = "涨停"
		elif pure_code in down_codes:
			day_status = "跌停"
		elif pure_code in suspended_codes:
			day_status = "停牌"
		else:
			day_status = "正常"

		rows.append({
			"_sort_key": terminal_ret,
			"_terminal_ret": terminal_ret,
			"_last_trade_ret": last_trade_ret,
			"_nav": nav,
			"_quality_score": rec.get("quality_score"),
			"_prob_buy": float(probs.get('buy', 0)),
			"_prob_sell": float(probs.get('sell', 0)),
			"_prob_hold": float(probs.get('hold', 0)),
			"_prob_observe": float(probs.get('observe', 0)),
			"_trade_count": trade_count,
			"_gain5": gain5,
			"code": code,
			"name": data.stock_code_to_name(code) or rec.get("name", ""),
			"day_status": day_status,
			"kpl_theme": kpl_theme,
			"gain5": f"{gain5 * 100:+.2f}%" if gain5 is not None else "--",						"day_change": f"{day_change * 100:+.2f}%" if day_change is not None else "--",			"position": "持仓" if pos > 0 else "空仓",
			"terminal_return": f"{terminal_ret * 100:+.2f}%",
			"last_trade_return": f"{last_trade_ret * 100:+.2f}%" if last_trade_ret is not None else "--",
			"quality_score": f"{rec['quality_score']:+.2f}" if rec.get("quality_score") is not None else "--",
			"last_action": ACTION_DISPLAY.get(last_action, (last_action, ""))[0],
			"prob_buy": f"{probs.get('buy', 0):.3f}",
			"prob_sell": f"{probs.get('sell', 0):.3f}",
			"prob_hold": f"{probs.get('hold', 0):.3f}",
			"prob_observe": f"{probs.get('observe', 0):.3f}",
			"trade_count": str(trade_count),
			"nav": f"{nav:.4f}",
		})

	return rows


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
