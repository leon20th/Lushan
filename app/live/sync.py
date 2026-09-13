#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同花顺导入/导出 mixin."""

import os

from Lushan.ui.dialogs import (
	show_alert, ask_yes_no)
from AshareData.utils.log_util import get_logger
from Lushan.app.live.common import (
	_normalize_code)
from Lushan.data.ths_exchange import (
	THS_EXPORT_DIR, derive_watchlist_name, next_trade_date_str,
	parse_export_file, write_import_file)

logger = get_logger("Lushan.live.sync")


class LiveSyncMixin:
	"""同花顺板块文件读写：导出当前分类 / 导入到自选。"""

	def _sync_current_category_to_ths(self):
		"""Sync the currently active category to THS (from table right-click)."""
		self._sync_category_to_ths(self._active_category)

	def _sync_category_to_ths(self, cat_id: str):
		"""Export stock codes for *cat_id* to a THS-compatible .txt file.

		File name: {板块名}_{next_trade_date}_庐山.txt
		File content: one full-prefix code per line (e.g. sh.600000).
		"""
		# --- resolve category display name ---
		if cat_id in ("__all__", "__up__", "__down__"):
			cat_label = self._cat_label_for(cat_id)
		else:
			wl = self._watchlist.get(cat_id)
			cat_label = wl["name"] if wl else cat_id

		# --- collect full-prefix stock codes ---
		full_codes: list[str] = []
		if cat_id == "__all__":
			if not self._current_model_key or not self.store.has_model(self._current_model_key):
				show_alert(self.app.root, "无数据", "当前没有实盘数据。", level="warn")
				return
			# Preserve table display order.
			if self._all_rows:
				full_codes = [r["code"] for r in self._all_rows if "code" in r]
			else:
				full_codes = list(self.store.stock_records(self._current_model_key).keys())
		elif cat_id in ("__up__", "__down__"):
			direction = "up" if cat_id == "__up__" else "down"
			norm_codes = self._get_limit_codes(direction)
			if not norm_codes:
				show_alert(self.app.root, "无数据", f"「{cat_label}」没有股票。", level="warn")
				return
			# Map normalized codes back to full-prefix codes, preserving order.
			if self._current_model_key and self.store.has_model(self._current_model_key):
				all_stocks = self.store.stock_records(self._current_model_key)
				code_map = {_normalize_code(c): c for c in all_stocks}
				full_codes = [code_map[nc] for nc in norm_codes if nc in code_map]
			else:
				full_codes = list(norm_codes)
		else:
			# Custom watchlist — preserve stored order.
			wl = self._watchlist.get(cat_id)
			if not wl or not wl.get("codes"):
				show_alert(self.app.root, "无数据", f"「{cat_label}」没有股票。", level="warn")
				return
			full_codes = list(wl["codes"])

		if not full_codes:
			show_alert(self.app.root, "无数据", f"「{cat_label}」没有可导出的股票。", level="warn")
			return

		# --- determine next trade date ---
		meta = self.data.get_dataset_meta()
		latest = str(meta.get("latest_date", ""))[:10].replace("-", "")
		next_date = next_trade_date_str(latest)

		# --- write file ---
		try:
			filepath = write_import_file(full_codes, cat_label, next_date)
			show_alert(self.app.root, "同步成功",
				f"已导出 {len(full_codes)} 只股票到:\n{filepath}", level="info")
			logger.info("synced to THS: %s (%d codes)", filepath, len(full_codes))
		except Exception as exc:
			show_alert(self.app.root, "导出失败", f"写入文件失败:\n{exc}", level="warn")
			logger.exception("sync to THS failed")

	def _import_watchlist_from_file(self, cat_id: str):
		"""Import stock codes from a THS-exported .txt file into a watchlist.

		File format (GBK or UTF-8, tab-separated):
		  Line 1: header (e.g. "代码\\t\\t")
		  Line 2: empty
		  Lines 3+: stock codes (e.g. "SH688825\\t", "SZ000001\\t")

		The user is asked whether to import into the current category or a
		new one.
		"""
		# ── Choose file ─────────────────────────────────────────────
		from tkinter import filedialog

		default_dir = THS_EXPORT_DIR
		filepath = filedialog.askopenfilename(
			parent=self.app.root,
			title="选择导入文件",
			initialdir=default_dir if os.path.isdir(default_dir) else os.path.expanduser("~"),
			filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")])
		if not filepath:
			return

		# ── Parse file ──────────────────────────────────────────────
		try:
			codes = parse_export_file(filepath)
		except ValueError:
			show_alert(self.app.root, "读取失败", f"无法识别文件编码: {filepath}", level="error")
			return
		except Exception as exc:
			show_alert(self.app.root, "读取失败", f"读取文件出错:\n{exc}", level="error")
			return

		if not codes:
			show_alert(self.app.root, "无数据", "文件中未找到有效的股票代码。", level="warn")
			return

		# ── Choose target ───────────────────────────────────────────
		cat_label = self._cat_label_for(
			cat_id,
			self._watchlist.get(cat_id).get("name", "") if cat_id not in ("__all__", "__up__", "__down__") else "")

		# Only custom watchlists can receive codes.
		is_custom = cat_id not in ("__all__", "__up__", "__down__")
		if is_custom:
			target_name = f"当前板块「{cat_label}」"
		else:
			target_name = "新建板块"

		chosen = ask_yes_no(
			self.app.root,
			"导入数据",
			f"找到 {len(codes)} 只股票。\n\n"
			f"导入到: {target_name}？\n\n"
			f"{'选「否」将创建新板块。' if is_custom else '将创建新板块来存放这些股票。'}",
			ok_text="确定" if is_custom else "新建板块",
			cancel_text="取消" if is_custom else "取消")
		if chosen and is_custom:
			# Import into current category.
			self._watchlist.add_codes(cat_id, codes)
			wl = self._watchlist.get(cat_id)
			show_alert(self.app.root, "导入完成",
				f"已将 {len(codes)} 只股票导入「{wl['name']}」", level="info")
			self._apply_category_and_redraw()
		elif chosen and not is_custom:
			# Create new category (name derived from the file name).
			wl = self._watchlist.create(derive_watchlist_name(filepath), codes)
			show_alert(self.app.root, "导入完成",
				f"已创建板块「{wl['name']}」并导入 {len(codes)} 只股票", level="info")
			self._refresh_sidebar_categories()
			self._active_category = wl["id"]
			self._apply_category_and_redraw()
