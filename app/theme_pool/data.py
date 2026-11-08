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
		# 「非池子题材」= 全市场股票 - 有题材归属的股票（按池子把所有股票分开展示）。
		# 注意代码空间：members/wave 用 6 位码，get_code_list() 是 sh.xxxxxx ⇒ 取后缀对齐。
		pooled = set(mem.code)
		self._non_pool = sorted({c.split(".")[-1].zfill(6) for c in get_code_list()} - pooled)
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

	def wave_pool(self, pool_key, t0, upto):
		"""波内截至 upto 日的累积池成员（特征口径：primary 事件累计并集）→
		[(code, first_tdi 首次进池日)]，按进池先后排序。"""
		m = self._mem_full[(self._mem_full.entity_id == int(pool_key))
						   & (self._mem_full.trade_date_idx >= int(t0))
						   & (self._mem_full.trade_date_idx <= int(upto))]
		g = m.groupby("code").trade_date_idx.min().sort_values()
		return [(c, int(t)) for c, t in g.items()]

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
			df = pd.read_parquet(f"{HOT}/stock_theme_pos.parquet", columns=POS_COLS,
								 filters=[("entity_id", "==", pool_key)])
			self._pos_cache[pool_key] = df.sort_values("tdi").reset_index(drop=True)
		return self._pos_cache[pool_key]
