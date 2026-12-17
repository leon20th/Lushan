#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材池 tab 数据层：题材池成员 / 4×4 因果状态 / 波内逐股状态。

数据源（直接读构建产物，与 kline_ppo_model/core/hot_pool.py 同一约定）：
  B = AshareData/dataset/built_data/misc
    kpl_theme_entities.parquet   题材实体（=池）：entity_id / name_cur / n_codes
    kpl_theme_members.parquet    涨停事件归属（股票↔题材 多对多，一股可在多池）
  HOT = /data/TradingMan/agent_scratch/hot_map_20261022
    theme_state_causal.parquet   (entity_id, tdi)：m00..m33（W=5 行归一 4×4 通道迁移）+ w_* 波状态
    wave_state.parquet           波内逐股逐日：ch 通道（0涨停/1跌停/2高换手/3其他）+ is_new_entry（当日新加入池）

w_* 语义（build_causal_state.py）：
  w_age 波龄 | w_peak 波内峰值家数 | w_ratio 当日家数/峰值（波强度） | w_pool 波内累积池大小
  w_decay 衰竭计数 | w_idx 波序号 | w_prevpeak 上波峰值 | w_retain 次日留存 | w_newshare 当日新加入池占比
"""
import json

import numpy as np
import pandas as pd

from AshareData.utils.exchanges_utils.a_open import get_trade_date_list
from AshareData.utils.exchanges_utils.stock_utils import stock_code_to_name, get_code_list

B = "/home/leon/TradingMan/AshareData/dataset/built_data/misc"
HOT = "/data/TradingMan/agent_scratch/hot_map_20261022"
MCOLS = [f"m{i}{j}" for i in range(4) for j in range(4)]
CH_LABEL = {0: "涨停", 1: "跌停", 2: "高换手", 3: "其他"}
NON_POOL = "__non_pool__"          # 「非池子题材」伪池键（无题材归属的全市场股票）
POS_COLS = ["tdi", "code", "p_in_pool", "p_is_new", "p_lu", "p_ld", "p_br",
			"p_board", "p_is_leader"]


class ThemePoolData:
	"""题材池数据访问：小表常驻，wave_state 按池惰性加载缓存。"""

	def __init__(self):
		self._loaded = False
		self._load_err = None
		self._pos_cache = {}
		self._ld_by = None
		self._vp15 = None

	def ensure_base(self):
		"""加载小表（entities/members/state）+ 交易日历；放后台线程调用。"""
		if self._loaded:
			return
		self.tds = np.asarray([int(d) for d in get_trade_date_list()], dtype=np.int64)
		ent = pd.read_parquet(f"{B}/kpl_theme_entities.parquet")
		mem = pd.read_parquet(f"{B}/kpl_theme_members.parquet",
							  columns=["code", "entity_id", "trade_date_idx"])
		self._mem_full = mem[mem.entity_id > 0]
		mem = self._mem_full
		self._ent = ent.set_index("entity_id")
		self._pool_stocks = mem.groupby("entity_id")["code"] \
			.apply(lambda s: sorted(set(s))).to_dict()
		self._stock_pools = mem.groupby("code")["entity_id"] \
			.apply(lambda s: sorted(set(int(e) for e in set(s)))).to_dict()
		self._state = pd.read_parquet(f"{HOT}/theme_state_causal.parquet")
		self._amt = pd.read_parquet(f"{HOT}/theme_amt_share.parquet")
		al = pd.read_parquet(f"{B}/kpl_theme_aliases.parquet",
							 columns=["entity_id", "zs_name"])
		self._alias = al.groupby("entity_id")["zs_name"] \
			.apply(lambda s: sorted(set(map(str, s)))).to_dict()
		# 「非池子题材」= 全市场股票 - 有题材归属的股票（按池子把所有股票分开展示）。
		# 注意代码空间：members/wave 用 6 位码，get_code_list() 是 sh.xxxxxx ⇒ 取后缀对齐。
		pooled = set(mem.code)
		self._non_pool = sorted({c.split(".")[-1].zfill(6) for c in get_code_list()} - pooled)
		self._daily_meta = None
		from pathlib import Path
		pointer = Path(HOT) / "v2_daily/current.json"
		if not pointer.exists():
			raise RuntimeError("缺少 v2_daily 每日题材特征，请先运行题材特征更新")
		self._daily_meta = json.loads(pointer.read_text())
		if self._daily_meta["last_tdi"] != self.latest_tdi():
			raise RuntimeError("v2_daily 未覆盖最新交易日，请先更新题材特征")
		self._state = pd.read_parquet(Path(self._daily_meta["path"]) / "state.parquet")
		self._amt = pd.read_parquet(Path(self._daily_meta["path"]) / "amount.parquet")
		self._loaded = True

	# ---- 日期 ----
	def date_of(self, tdi: int) -> str:
		d = int(self.tds[int(tdi)])
		return f"{d // 10000:04d}-{d % 10000 // 100:02d}-{d % 100:02d}"

	# ---- 池 ----
	def latest_tdi(self):
		"""「当天」= build 最后一次构建时数据覆盖的最后一个交易日（**非系统时间**）。

		优先读 theme_wave_build_meta.json（build 落的 last_tdi + build_time）；
		缺失时回退状态表最新事件日（每交易日必有题材事件，实践中等价）。
		"""
		try:
			with open(f"{HOT}/theme_wave_build_meta.json") as f:
				return int(json.load(f)["last_tdi"])
		except Exception:
			return int(self._state.tdi.max())

	def state_all(self):
		"""全题材 (entity_id, tdi) 状态表（判「今天有波」用）。"""
		return self._state

	def pool_name(self, entity_id) -> str:
		return str(self._ent.loc[int(entity_id), "name_cur"])

	def pool_keywords(self, pool_key):
		"""池级快讯匹配词：当前名+历史名（含括号内外拆分，如「数字经济(量子科技)」）。"""
		if pool_key == NON_POOL:
			return []
		names = list(self._alias.get(int(pool_key), [])) + [self.pool_name(pool_key)]
		kws = set()
		for n in names:
			n = str(n).replace("（", "(").replace("）", ")").strip()
			if not n:
				continue
			kws.add(n)
			if "(" in n and n.endswith(")"):
				outer = n.split("(", 1)[0].strip()
				inner = n[n.index("(") + 1:-1].strip()
				kws.update(x for x in (outer, inner) if x)
		return sorted(kws, key=len, reverse=True)

	def pools(self):
		"""[(entity_id, 名称, 成员数)]，成员数降序。"""
		rows = [(int(e), str(r["name_cur"]), len(self._pool_stocks.get(e, ())))
				for e, r in self._ent.iterrows()]
		rows.sort(key=lambda x: -x[2])
		return rows

	def pool_stocks(self, pool_key):
		"""池成员 [(code, name)]；NON_POOL 返回无题材股票。"""
		if pool_key == NON_POOL:
			codes = self._non_pool
		else:
			codes = self._pool_stocks.get(int(pool_key), ())
		return [(c, stock_code_to_name(c) or c) for c in codes]

	def pool_names_of(self, code: str):
		"""该股所属题材名列表（一只股票可在多个池子里）。"""
		return [str(self._ent.loc[e, "name_cur"]) for e in self._stock_pools.get(code, ())
				if e in self._ent.index]

	def leader_top(self, codes, upto, n=3, lookback=60):
		"""当日市场名次最靠前的成员，历史序列按统一交易日补缺值。"""
		if self._vp15 is None or getattr(self, "_vp15_window", (upto, lookback)) != (upto, lookback):
			from AshareData.datautils.dataloaders.leader_rank import market_ranks
			self._vp15 = market_ranks(pd.read_parquet(
				f"{B}/vp15_rank.parquet",
				columns=["date", "code", "trade_date_idx", "vp15_score", "vp15_rank", "vp15_up", "vp15_down"],
				filters=[("trade_date_idx", ">=", max(0, int(upto) - lookback + 1)), ("trade_date_idx", "<=", int(upto))]))
			self._vp15_window = (upto, lookback)
		v = self._vp15
		codes = {str(c).split(".")[-1].zfill(6) for c in codes}
		sub = v[v.code.isin(codes)]
		rows = (sub[sub.trade_date_idx == int(upto)].dropna(subset=["market_rank"])
			.sort_values(["market_rank", "code"]).head(n))
		days = list(range(max(0, int(upto) - lookback + 1), int(upto) + 1))
		ser, sup, sdn = {}, {}, {}
		for code in rows.code:
			g = sub[sub.code == code].drop_duplicates("trade_date_idx").set_index("trade_date_idx").reindex(days)
			ser[code] = g.market_rank.to_numpy(float)
			sup[code] = g.vp15_up.to_numpy(float)
			sdn[code] = g.vp15_down.to_numpy(float)
		return ([(r.code, float(r.vp15_score), float(r.market_rank)) for r in rows.itertuples()],
			ser, [self.date_of(t) for t in days], sup, sdn)

	def wave_pool(self, pool_key, t0, upto):
		"""波内截至 upto 日的累积池成员（特征口径：primary 事件累计并集）→
		[(code, first_tdi 首次进池日)]，按进池先后排序。"""
		m = self._mem_full[(self._mem_full.entity_id == int(pool_key))
						   & (self._mem_full.trade_date_idx >= int(t0))
						   & (self._mem_full.trade_date_idx <= int(upto))]
		g = m.groupby("code").trade_date_idx.min().sort_values()
		return [(c, int(t)) for c, t in g.items()]

	def display_pools(self, upto=None, tol=5, use_ld=True):
		"""展示口径活跃池 {entity_id: 本波起点 tdi}（2026-12-09 用户定：跌停续池；
		2026-12-10 容忍 2→5 对齐特征链 v2「≤5 天复活=同一周期」）。

		进池 = 涨停归因事件；续池 = 归因事件 或 池内成员当日跌停（仅续不进池）；
		连续 ≤tol 个零事件日不断池，超了整池清零重开。仅展示层使用——特征链
		theme_state_causal 的 w_* 口径不动（训练特征红线）。
		扫描窗 [upto-750, upto]：tol=2 的存活波极少跨 3 年，超窗起点夹到窗口边。
		"""
		upto = int(self.latest_tdi() if upto is None else upto)
		if self._ld_by is None:
			_e = pd.read_parquet(f"{HOT}/stock_day_event.parquet",
											columns=["tdi", "code", "ch"])
			self._ld_by = {t: set(g.code) for t, g in _e[_e.ch == 1].groupby("tdi")}
		by_ent = {int(e): {int(t): set(g.code) for t, g in ge.groupby("trade_date_idx")}
						for e, ge in self._mem_full.groupby("entity_id")}
		# 非题材剔除（ST板块/次新股/业绩增长等伪题材；唯一事实源=nontheme_registry）
		try:
			from AshareData.datautils.dataloaders.feature_build.nontheme_registry import filtered_ids
			by_ent = {e: by for e, by in by_ent.items() if e not in filtered_ids()}
		except Exception as _exc:
			print(f"[nontheme] 展示池过滤跳过: {_exc}")
		w0 = max(0, upto - 750)
		out = {}
		for e, by in by_ent.items():
			pool, start, gap, alive = set(), None, 0, False
			for t in range(max(w0, min(by)), upto + 1):
				entrants = by.get(t, set())
				keep = ((pool | entrants) & self._ld_by.get(t, set())) if use_ld else set()
				if entrants or keep:
					if not alive:
						start, alive = t, True
					gap = 0
					pool |= entrants
				elif alive:
					gap += 1
					if gap > tol:
						start, alive, pool = None, False, set()
			if alive:
				out[e] = start
		return out

	def amt_share(self, pool_key, t0, t1):
		"""池成交额占大盘比例（特征 amt_share 口径，theme_amt_share 每日追新）→
		DataFrame(tdi, amt_share)。"""
		if pool_key == NON_POOL:
			return pd.DataFrame(columns=["tdi", "amt_share"])
		m = self._amt[(self._amt.entity_id == int(pool_key))
					  & (self._amt.tdi >= int(t0)) & (self._amt.tdi <= int(t1))]
		return m.sort_values("tdi")[["tdi", "amt_share"]]

	# ---- 状态 ----
	def state(self, pool_key):
		"""池 (entity_id, tdi) 4×4+波状态表，按 tdi 升序；非池返回空表。"""
		if pool_key == NON_POOL:
			return self._state.iloc[0:0]
		return self._state[self._state.entity_id == int(pool_key)].sort_values("tdi")

	def theme_pos(self, pool_key):
		"""个股位置表 stock_theme_pos（特征口径 F 链「个股位置 7 维」，按池惰性缓存）。

		p_in_pool 在波池内 | p_is_new 当日新加入池 | p_lu/p_ld/p_br 通道
		（0 涨停/1 跌停/2 高换手，无事件=3 其他）| p_board 连板 | p_is_leader 龙头。
		行 = 当日有事件的股（特征表原样；在池无事件股不落行）。
		"""
		if pool_key == NON_POOL:
			return pd.DataFrame(columns=POS_COLS)
		pool_key = int(pool_key)
		if pool_key not in self._pos_cache:
			df = pd.read_parquet(f"{self._daily_meta['path']}/positions-{pool_key}.parquet")
			self._pos_cache[pool_key] = df.sort_values("tdi").reset_index(drop=True)
		return self._pos_cache[pool_key]
