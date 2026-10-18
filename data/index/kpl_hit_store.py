#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only access to 开盘啦涨停事件索引（实体化版）。

数据源（AshareData built_data）：
  kpl_theme_members.parquet   事件成员（(date, code) → entity；复合组全展开 + primary）
  kpl_theme_entities.parquet  实体（entity_id → name_cur 现行名）
  kpl_theme_aliases.parquet   别名（entity_id 各时期显示名 → as-of 当时名）
  kpl_events.parquet          原始事件（segment/board/date 元信息）
由 scrap_kaipanla.py → build_kpl_features() → build_kpl_entities() 构建（build_all_feature 链）。
提供每只股票最近一次「可分类」涨停（剔除「其他」组）。
题材名 = 该次涨停 primary 实体的「当时名」，并附实体现行名/全成员；
实体产物缺失时回退旧的「多题材逗号串取首个」口径。
按全部来源 mtime 缓存，产物重建后自动重载。
"""

from __future__ import annotations

import os
from typing import Any

import pandas as pd

from AshareData.paths import BUILT_DATA_DIR

KPL_EVENTS_PARQUET = f"{BUILT_DATA_DIR}/misc/kpl_events.parquet"
KPL_MEMBERS_PARQUET = f"{BUILT_DATA_DIR}/misc/kpl_theme_members.parquet"
KPL_ENTITIES_PARQUET = f"{BUILT_DATA_DIR}/misc/kpl_theme_entities.parquet"
KPL_ALIASES_PARQUET = f"{BUILT_DATA_DIR}/misc/kpl_theme_aliases.parquet"

_EMPTY_TOKENS = {"", "无", "nan", "None"}


class KplHitStore:
	"""每只股票最近一次可分类涨停（实体化题材）。

	latest_hits() → {6位代码: {date, theme, theme_cur, entity_id, themes_all,
	                          zs_name, segment, board_txt, boards}}。
	theme = primary 实体在该日的当时名；theme_cur = 实体现行名；
	themes_all = 全成员（复合组）当时名；zs_name 保留同 theme（兼容旧调用）；
	segment 为细分（"无" 归一为空串）。
	"""

	def __init__(self, *, parquet_path: str | None = None):
		self.parquet_path = parquet_path or KPL_EVENTS_PARQUET
		self._mtime: tuple | None = None
		self._hits: dict[str, dict[str, Any]] = {}

	def latest_hits(self) -> dict[str, dict[str, Any]]:
		self._load()
		return self._hits

	def _mtimes(self) -> tuple:
		return tuple(os.path.getmtime(p) if os.path.exists(p) else 0.0
					 for p in (self.parquet_path, KPL_MEMBERS_PARQUET,
							   KPL_ENTITIES_PARQUET, KPL_ALIASES_PARQUET))

	def _load(self):
		if not os.path.exists(self.parquet_path):
			self._mtime = None
			self._hits = {}
			return
		mtimes = self._mtimes()
		if self._mtime == mtimes:
			return
		self._mtime = mtimes
		try:
			df = pd.read_parquet(self.parquet_path, columns=[
				"date", "code", "zscode", "zs_name", "segment", "board_txt", "boards"])
		except Exception:
			self._hits = {}
			return
		df = df[(df["zscode"].astype(str) != "0")
				& df["zs_name"].notna()
				& ~df["zs_name"].isin(["其他", ""])]
		df = df.sort_values("date")  # 后出现者覆盖 = 最近一次
		latest: dict[str, tuple] = {}
		for d, c, zs, seg, bt, bd in zip(df["date"], df["code"], df["zs_name"],
										 df["segment"], df["board_txt"], df["boards"]):
			code = str(c).strip().split(".")[-1].zfill(6)
			latest[code] = (str(d), str(zs), str(seg), str(bt), bd)
		entity = self._load_entity_index()   # None = 实体产物缺失（回退旧口径）
		hits: dict[str, dict[str, Any]] = {}
		for code, (d, zs, seg, bt, bd) in latest.items():
			segment = str(seg).strip()
			board_txt = str(bt).strip()
			theme, theme_cur, eid, themes_all = self._resolve_theme(entity, d, code)
			if theme is None:  # 回退：旧口径（多题材逗号串取首个）
				theme = str(zs).split(",")[0].strip()
				theme_cur, eid, themes_all = "", -1, [theme]
			hits[code] = {
				"date": d,
				"theme": theme,
				"theme_cur": theme_cur,
				"entity_id": eid,
				"themes_all": themes_all,
				"zs_name": theme,   # 兼容旧消费点（值=实体化后的题材名）
				"segment": "" if segment in _EMPTY_TOKENS else segment,
				"board_txt": "" if board_txt in _EMPTY_TOKENS else board_txt,
				"boards": int(bd),
			}
		self._hits = hits

	def _load_entity_index(self):
		"""实体索引: members{(date,code6):[(eid,primary)]} + 名称表；缺失返回 None。"""
		try:
			mb = pd.read_parquet(KPL_MEMBERS_PARQUET,
								 columns=["date", "code", "entity_id", "primary"])
			en = pd.read_parquet(KPL_ENTITIES_PARQUET, columns=["entity_id", "name_cur"])
			al = pd.read_parquet(KPL_ALIASES_PARQUET,
								 columns=["entity_id", "zs_name", "first", "last"])
		except Exception:
			return None
		mb = mb[mb["entity_id"] >= 0]
		members: dict[tuple, list] = {}
		for d, c, eid, pr in zip(mb["date"].astype(str), mb["code"].astype(str),
								 mb["entity_id"].astype(int), mb["primary"].astype(bool)):
			members.setdefault((d, str(c).strip().split(".")[-1].zfill(6)), []).append(
				(eid, 1 if pr else 0))
		for rows in members.values():  # 优先 primary，其次 entity_id 小者（确定性）
			rows.sort(key=lambda x: (-x[1], x[0]))
		names_cur = dict(zip(en["entity_id"].astype(int), en["name_cur"].astype(str)))
		alias_rows: dict[int, list] = {}
		for eid, nm, f, l in zip(al["entity_id"].astype(int), al["zs_name"].astype(str),
								 al["first"].astype(str), al["last"].astype(str)):
			alias_rows.setdefault(eid, []).append((f, l, nm))
		return {"members": members, "names_cur": names_cur, "aliases": alias_rows}

	@staticmethod
	def _asof_name(idx: dict, eid: int, date: str) -> str:
		for f, l, nm in idx["aliases"].get(eid, []):
			if f <= date <= l:
				return nm
		return idx["names_cur"].get(eid, "")

	def _resolve_theme(self, idx, date: str, code: str):
		"""→ (当时名, 实体现行名, entity_id, 全成员当时名)；无映射 → (None,...)。"""
		if idx is None:
			return None, "", -1, []
		rows = idx["members"].get((date, code))
		if not rows:
			return None, "", -1, []
		eid = rows[0][0]
		return (self._asof_name(idx, eid, date),
				idx["names_cur"].get(eid, ""), eid,
				[self._asof_name(idx, e, date) for e, _ in rows])
