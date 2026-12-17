#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘 tab 共享常量与工具函数."""

import os
import re
import threading


def _normalize_code(code: str) -> str:
	"""Strip exchange prefix: 'sh.600000' → '600000'."""
	from AshareData.utils.exchanges_utils.stock_utils import extract_bare_stock_code
	return extract_bare_stock_code(code)


ACTION_DISPLAY = {
	"buy":     ("买入", "danger"),
	"sell":    ("卖出", "accent"),
	"hold":    ("持股", "warn"),
	"observe": ("观望", "muted"),
	"st_exit": ("ST强平", "accent"),
}

# 列筛选类型：组件内定义，此处 re-export 兼容旧引用。
from Guling.ui.stock_table import FILTER_COLUMN_TYPES  # noqa: F401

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


def actionable_prob_rows(rows: list) -> list:
	"""「可操作概率」展示口径（2026-12-14 用户定）：按**决策时刻（当天买卖之前）**的仓位态
	把概率归一到本态可执行动作。

	决策态判定：今天买入 → 决策时空仓（平仓起步，如空仓模式每个交易日）；
	今天卖出/ST强平 → 决策时持仓；当天无买卖 → 按当前持仓。
	空仓 → π买/π观 各自 ÷(π买+π观)；持仓 → π卖/π持 ÷(π卖+π持)；另一态两列 "--"。
	不做涨跌停 mask（涨停仍显示买入概率）。返回新行列表（不改缓存行 dict）。"""
	out = []
	for r in rows:
		if not isinstance(r, dict) or r.get("__add_row__"):
			out.append(r)
			continue
		b, s = float(r.get("_prob_buy", 0.0)), float(r.get("_prob_sell", 0.0))
		h, o = float(r.get("_prob_hold", 0.0)), float(r.get("_prob_observe", 0.0))
		act = str(r.get("last_action", ""))
		held = ((r.get("position") == "持仓" and act != "买入")
				or act in ("卖出", "ST强平"))
		if held:
			d = s + h
			if d > 0:
				r = dict(r, prob_sell=f"{s / d:.3f}", prob_hold=f"{h / d:.3f}",
						 prob_buy="--", prob_observe="--")
			else:
				r = dict(r, prob_sell="--", prob_hold="--",
						 prob_buy="--", prob_observe="--")
		else:
			d = b + o
			if d > 0:
				r = dict(r, prob_buy=f"{b / d:.3f}", prob_observe=f"{o / d:.3f}",
						 prob_sell="--", prob_hold="--")
			else:
				r = dict(r, prob_buy="--", prob_observe="--",
						 prob_sell="--", prob_hold="--")
		out.append(r)
	return out


# vp15 龙头值排名缓存：{(路径, mtime, tdi, days): {6位code: 窗口内最高名次}}
_VP15_RANK_CACHE: dict = {}
_VP15_MAXTDI: dict = {}          # (路径, mtime) → 表内最大 trade_date_idx


def _pq_max_tdi(parquet: str):
	"""parquet 内 trade_date_idx 最大值（只读行组元数据统计；无文件/无统计 → None）。"""
	import pyarrow.parquet as pq
	try:
		mt = os.path.getmtime(parquet)
	except OSError:
		return None
	ck = (parquet, mt)
	if ck not in _VP15_MAXTDI:
		try:
			f = pq.ParquetFile(parquet)
			i = f.schema.names.index("trade_date_idx")
			st = f.metadata.row_group(f.metadata.num_row_groups - 1).column(i).statistics
			val = int(st.max) if st is not None and st.max is not None else None
		except Exception:
			val = None
		_VP15_MAXTDI.clear()
		_VP15_MAXTDI[ck] = val
	return _VP15_MAXTDI[ck]


def _vp15_rank_map(date_key: str, days: int = 1, c1430: bool = False) -> dict:
	"""{6位代码: 近 days 交易日最高龙头排名(名次最小；days=1 = 当日)} —— 未参排不返回。

	源 = built_data/misc/vp15_rank.parquet（vp15_rank = (n−rank+1)/n 分位）；
	反解整数名次：rank = (1 − 分位)·n + 1（n = 当日参排数），窗口内取 min。
	c1430=True 且 vp15_rank_1430.parquet 覆盖当日（盘中 14:30 口径）时优先读它，否则日线表。"""
	import pandas as pd
	from AshareData.paths import BUILT_DATA_DIR
	from AshareData.utils.exchanges_utils.a_open import get_trade_date_idx
	date_key = str(date_key or "").replace("-", "")[:8]
	tdi = get_trade_date_idx(date_key) if date_key else -1
	if tdi < 0:
		return {}
	parquet = f"{BUILT_DATA_DIR}/misc/vp15_rank.parquet"
	if c1430:
		p1430 = f"{BUILT_DATA_DIR}/misc/vp15_rank_1430.parquet"
		m = _pq_max_tdi(p1430)              # 1430 表含当日行才用（否则回退日线）
		if m is not None and m >= tdi:
			parquet = p1430
	try:
		mt = os.path.getmtime(parquet)
	except OSError:
		return {}
	ck = (parquet, mt, tdi, days)
	hit = _VP15_RANK_CACHE.get(ck)
	if hit is not None:
		return hit
	df = pd.read_parquet(parquet, columns=["code", "trade_date_idx", "vp15_rank"],
						 filters=[("trade_date_idx", ">=", tdi - days + 1),
								  ("trade_date_idx", "<=", tdi)])
	df = df[df.vp15_rank > 0]
	rk = ((1.0 - df.vp15_rank)
		  * df.groupby("trade_date_idx")["vp15_rank"].transform("size")
		  ).round().astype(int) + 1
	out = {str(c): int(r) for c, r in rk.groupby(df.code).min().items()}
	_VP15_RANK_CACHE.clear()         # 只留最近一份
	_VP15_RANK_CACHE[ck] = out
	return out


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
	from Guling.data.research_archive import fundamental_grades
	from Guling.data.report_grades import GRADES
	grades = fundamental_grades()
	for i, row in enumerate(rows):
		code = str(row["code"]).split(".")
		grade = grades.get(next((c for c in code if len(c) == 6 and c.isdigit()), ""))
		rows[i] = dict(row, _fundamental_grade=-GRADES.index(grade) if grade else None,
					   fundamental_grade=grade or "--")
	if sort_column:
		key_map = {
				"terminal_return": "_terminal_ret",
				"last_trade_return": "_last_trade_ret",
				"nav": "_nav",
				"fundamental_grade": "_fundamental_grade",
				"prob_buy": "_prob_buy",
				"prob_sell": "_prob_sell",
				"prob_hold": "_prob_hold",
				"prob_observe": "_prob_observe",
				"trade_count": "_trade_count",
				"gain5": "_gain5",
				"leader": "_vp15_rank",
				"leader30": "_vp15_best30",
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
_ROWS_INFLIGHT: dict = {}      # 同一 key 正在构建时的完成事件（防预取/populate 各建一份）


def _base_rows(store, record_key, data, c1430: bool) -> list:
	"""基础行（未筛选未排序）缓存；记录桶更新（更新实盘）自动失效。

	单飞：预取线程在建同一桶时，调用方等待其完成而不是重复构建
	（整表解析 ~2.6s，两份并发只会互相拖慢）。"""
	ck = (record_key, bool(c1430), str(store.model_meta(record_key).get("updated_at", "")))
	hit = _ROWS_CACHE.get(ck)
	if hit is not None:
		return hit
	ev = _ROWS_INFLIGHT.get(ck)
	if ev is not None:
		ev.wait(15.0)
		hit = _ROWS_CACHE.get(ck)
		if hit is not None:
			return hit
	my_ev = threading.Event()
	_ROWS_INFLIGHT[ck] = my_ev
	try:
		rows = _build_base_rows(store, record_key, data, c1430)
		_ROWS_CACHE.clear()          # 行 dict 体量大，只保留最近一份
		_ROWS_CACHE[ck] = rows
		return rows
	finally:
		_ROWS_INFLIGHT.pop(ck, None)
		my_ev.set()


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
	vp15 = _vp15_rank_map(status_date, c1430=c1430) if status_date else {}
	vp15_30 = _vp15_rank_map(status_date, 30, c1430=c1430) if status_date else {}
	up_codes = limit_store.codes_by_date("up", status_date) if status_date else set()
	down_codes = limit_store.codes_by_date("down", status_date) if status_date else set()
	suspended_codes = {c for c, since in data.get_suspended_stocks().items()
					   if since.replace("-", "") <= status_date} if status_date else set()

	# 末笔收益率：直接取实盘记录原值（引擎在预测时按账户净值口径算好；
	# 2026-12-13 用户令：不得再用日线收盘价二次计算）。
	rows = []
	for code, rec in stocks.items():
		pos = int(rec.get("position", 0))
		terminal_ret = float(rec.get("terminal_return", 0.0))
		last_trade_ret = rec.get("last_trade_return")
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
		leader = vp15.get(pure_code)
		leader30 = vp15_30.get(pure_code)

		# 当天状态: 涨停/跌停优先，其次停牌，其余正常（盘中日=14:30 判板；
		# 已完成日（c1430 历史回看）=日线终值名单）。
		if c1430 and status_date and data.is_intraday_date(status_date):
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
			"_prob_buy": float(probs.get('buy', 0)),
			"_prob_sell": float(probs.get('sell', 0)),
			"_prob_hold": float(probs.get('hold', 0)),
			"_prob_observe": float(probs.get('observe', 0)),
			"_trade_count": trade_count,
			"_gain5": gain5,
			"_day_change": day_change,
			"_vp15_rank": leader,
			"_vp15_best30": leader30,
			"code": code,
			"name": data.stock_code_to_name(code) or rec.get("name", ""),
			"day_status": day_status,
			"kpl_theme": kpl_theme,
			"gain5": f"{gain5 * 100:+.2f}%" if gain5 is not None else "--",
			"day_change": f"{day_change * 100:+.2f}%" if day_change is not None else "--",
			"leader": str(leader) if leader is not None else "--",
			"leader30": str(leader30) if leader30 is not None else "--",
			"position": "持仓" if pos > 0 else "空仓",
			"terminal_return": f"{terminal_ret * 100:+.2f}%",
			"last_trade_return": f"{last_trade_ret * 100:+.2f}%" if last_trade_ret is not None else "--",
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
