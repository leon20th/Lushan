#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""质量分 tab：复制实盘 tab，但模型列表只含带交易审美分控制的系列（tscore/tso），
并在统计条展示质量分信息（λ / 是否带 pnl 消融 / best epoch 的 val_nav·胜率·持有）。

配置与实盘 tab **完全分离**：独立的 LiveConfigStore 文件（live_config_quality.json），
自己的菜单/详细配置读写自己的配置，不互相串选。"""

import json
from pathlib import Path

from Lushan.app.live.tab import LiveTab
from Lushan.data.live_config import LiveConfigStore
from Lushan.pipelines.predict import available_machine_quality_keys
from PPOFramework.kline_model.predict_registry import resolve_ppo_spec
from env_setting import ROOT

QUALITY_CONFIG_FILE = Path(ROOT) / "Lushan" / ".user_data" / "live_config_quality.json"


class QualityTab(LiveTab):
	"""实盘 tab 的质量分变体。模型来源固定=质量分系列，配置独立、无「全部/基线」切换。"""

	def __init__(self, parent, app):
		# 基类 __init__ 阶段配置还是实盘 tab 的 → 跳过旧桶迁移，等本 tab 配置就位再迁。
		self._skip_migrate = True
		super().__init__(parent, app)
		# 独立配置（自己的文件/菜单/详细配置，与实盘 tab 不互串）
		self.live_config = LiveConfigStore(QUALITY_CONFIG_FILE)
		self._model_source = "全部"
		self._skip_migrate = False
		self._load_default_model()

	def _build_ui(self):
		super()._build_ui()
		# 隐藏「全部/基线」来源行与实盘模式行：本 tab 只列质量分系列、固定连续实盘。
		try:
			self._sel_row_source.pack_forget()
			self._sel_row_mode.pack_forget()
			self.btn_theme.pack_forget()
		except Exception:
			pass

	def _source_keys(self) -> list:
		"""质量分 tab 固定只用带质量分控制的系列。"""
		return available_machine_quality_keys()

	def _refresh_model_list(self):
		"""与基类同构，但跳过 live_config 可见名单过滤（质量分系列不在旧配置里属常态）。"""
		registered = sorted({key.partition(":")[0] for key in self._source_keys()})
		visible = registered or ["(无)"]
		self.series_combo.configure(values=visible)
		last = self.live_config.last_model()
		current = self.series_var.get()
		if last and last[0] in visible:
			target = last[0]                      # 最近选择优先
		elif current in visible:
			target = current
		else:
			target = visible[0]
		if target != current:
			self.series_var.set(target)
			if not (last and target == last[0]):
				self.version_var.set("")
		self._refresh_version_list()

	def _open_live_config(self):
		"""详细配置：勾选池只给质量分系列，独立标题与独立配置。"""
		from Lushan.app.live.config_dialog import open_live_config_dialog
		all_series = sorted({key.partition(":")[0] for key in self._source_keys()})
		open_live_config_dialog(self.app.root, self.live_config, all_series,
								title="质量分详细配置",
								on_saved=self._on_live_config_saved)

	def _refresh_stats_strip(self):
		"""基类统计 + 质量分信息前缀（λ / 消融标记 / best epoch 的 val_nav·胜率·持有）。"""
		super()._refresh_stats_strip()
		qinfo = self._quality_info()
		if qinfo:
			self._stats_var.set(qinfo + "  |  " + self._stats_var.get())

	def _quality_info(self) -> str:
		key = self._current_model_key
		if not key:
			return ""
		try:
			spec = resolve_ppo_spec(key, "scanned")
		except Exception:
			return ""
		md = Path(spec["model_dir"])
		pj = md / "params.json"
		if not pj.exists():
			return ""
		p = json.loads(pj.read_text(encoding="utf-8"))
		lam = float(p.get("trade_score_coef") or 0)
		if lam <= 0:
			return ""
		txt = f"质量分 λ={lam:.3f}" + (" +pnl消融" if int(p.get("trade_score_with_pnl") or 0) else "")
		mc = md / "metrics.csv"
		try:
			rows = [r.split(",") for r in mc.read_text(encoding="utf-8").splitlines()[1:] if r.strip()]
		except Exception:
			rows = []
		if rows:
			best = max(rows, key=lambda r: float(r[3]) if len(r) > 3 else -9.0)
			txt += (f" · best ep{best[0]} val_nav={float(best[3]):.4f} "
					f"win={float(best[9]):.2f} hold={float(best[11]):.1f}天")
		return txt
