#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Matplotlib rendering for the K-line chart: candles, MAs, volume/turnover, MACD, markers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np
import pandas as pd

from matplotlib.patches import Rectangle
from matplotlib.offsetbox import AnchoredOffsetbox, HPacker, TextArea

from Lushan.services.constants import INITIAL_BARS
from Lushan.data.round_data import limit_state


LIMIT_HIGHLIGHT_COLOR = "#ffe600"


@dataclass
class ChartContext:
	theme: dict
	subchart_metric_key: str = "volume"  # "volume" or "turnover"
	action_log: List[tuple] = field(default_factory=list)
	round_finished: bool = False
	human_machine_enabled: bool = False
	machine_instant_reference: bool = True
	machine_prediction: Optional[dict] = None


def compute_macd(closes: pd.Series):
	"""Classic MACD: 12/26 EMA cross with 9-period signal, and 2*(DIFF - DEA) histogram."""
	ema12 = closes.ewm(span=12, adjust=False).mean()
	ema26 = closes.ewm(span=26, adjust=False).mean()
	diff = ema12 - ema26
	dea = diff.ewm(span=9, adjust=False).mean()
	macd = (diff - dea) * 2
	return diff, dea, macd


class ChartRenderer:
	"""Draws the price/volume/MACD panels for the current visible slice."""

	def __init__(self, figure, ax_price, ax_volume, ax_macd, canvas):
		self.figure = figure
		self.ax_price = ax_price
		self.ax_volume = ax_volume
		self.ax_macd = ax_macd
		self.canvas = canvas
		self._limit_hit_regions: list[dict] = []
		self._hover_df = None
		self._hover_theme = None
		self._hover_idx = None
		self._hover_cursors: list = []
		self.on_hover = None  # 回调 on_hover(text|None)：信息展示在K线框上面一栏
		self.on_hover_bar = None  # 回调 on_hover_bar(date_label, event|None)：K线悬浮窗（操作+概率）
		self.canvas.mpl_connect("motion_notify_event", self._on_hover_motion)
		self.canvas.mpl_connect("axes_leave_event", self._on_hover_leave)

	def _prepare_visible_data(self, df_vis):
		x = np.arange(len(df_vis))
		opens = df_vis["open"].to_numpy()
		highs = df_vis["high"].to_numpy()
		lows = df_vis["low"].to_numpy()
		closes = df_vis["close"].to_numpy()
		vols = df_vis["volume"].to_numpy()
		turnover_series = df_vis["turnoverRate"].fillna(0).to_numpy() if "turnoverRate" in df_vis.columns else np.zeros(len(df_vis))
		return x, opens, highs, lows, closes, vols, turnover_series

	def draw(self, df_vis: pd.DataFrame, ctx: ChartContext):
		theme = ctx.theme
		self._hover_df, self._hover_theme = df_vis, theme
		self._full_reset(theme)

		x, opens, highs, lows, closes, vols, turnover_series = self._prepare_visible_data(df_vis)
		up_color = theme["up"]
		down_color = theme["down"]
		candle_colors = self._candle_colors(df_vis, opens, closes, up_color, down_color)

		self._draw_candles(df_vis, x, opens, highs, lows, closes, candle_colors)
		self._draw_trade_markers(df_vis, x, highs, lows, closes, ctx)
		self._draw_moving_averages(x, closes, theme)
		self._decorate_price_axis(df_vis, x, opens, closes, theme, up_color, down_color)
		self._draw_subchart(x, vols, turnover_series, candle_colors, theme, ctx.subchart_metric_key)
		self._draw_macd(x, closes, theme, up_color, down_color)
		self._configure_x_ticks(df_vis, ctx.round_finished, theme)

		self.canvas.draw_idle()

	def quick_draw(self, df_vis: pd.DataFrame, theme: dict, markers: list[dict],
				  chart_theme_key: str = "dark", subchart_metric_key: str = "volume"):
		from Lushan.ui.theme import CHART_THEMES
		theme = CHART_THEMES.get(chart_theme_key, CHART_THEMES["dark"])
		self._hover_df, self._hover_theme = df_vis, theme
		self._clear_hover()

		x, opens, highs, lows, closes, vols, turnover_series = self._prepare_visible_data(df_vis)
		up_color = theme["up"]
		down_color = theme["down"]
		candle_colors = self._candle_colors(df_vis, opens, closes, up_color, down_color)

		self._update_candles(df_vis, x, opens, highs, lows, closes, candle_colors)
		self._update_live_markers(df_vis, x, highs, lows, closes, markers)
		self._update_moving_averages(x, closes, theme)
		self._decorate_price_axis(df_vis, x, opens, closes, theme, up_color, down_color)
		self._update_subchart(x, vols, turnover_series, candle_colors, theme, subchart_metric_key)
		self._update_macd(x, closes, theme, up_color, down_color)
		self._update_x_ticks(df_vis, True, theme)

		self.canvas.draw_idle()

	# ---------- Setup ----------
	def _reset_axes(self, theme: dict):
		self._clear_hover()
		self._ma_lines = {}
		self._candle_patches = []
		self._candle_wick_lines = {}
		self._limit_lines = {}
		self._overlay_scatter = {}
		self._overlay_annotations = {}
		self._subchart_bar_collection = None
		self._subchart_vol_text = None
		self._macd_bar_collection = None
		self._macd_diff_line = None
		self._macd_dea_line = None
		self._macd_text = None
		for ax in (self.ax_price, self.ax_volume, self.ax_macd):
			ax.clear()
			ax.set_facecolor(theme["axes_bg"])
			ax.set_axisbelow(True)
			for spine in ax.spines.values():
				spine.set_color(theme["spine"])

	def _full_reset(self, theme: dict):
		self._reset_axes(theme)
		self._limit_hit_regions = []

	def _ensure_patch(self, ax, patches, idx, create_fn, update_fn):
		if idx < len(patches):
			patch = patches[idx]
			update_fn(patch)
			if not patch.get_visible():
				patch.set_visible(True)
			return patch
		patch = create_fn()
		ax.add_patch(patch)
		patches.append(patch)
		return patch

	def _ensure_line(self, ax, lines, key, create_fn, update_fn):
		line = lines.get(key)
		if line is not None:
			update_fn(line)
			if not line.get_visible():
				line.set_visible(True)
			return line
		line = create_fn()
		# vlines/hlines already add the LineCollection to the axes,
		# and ax.plot() already adds Line2D — so no ax.add_line() needed.
		lines[key] = line
		return line

	def _ensure_scatter(self, ax, registry, key, create_fn, update_fn):
		artist = registry.get(key)
		if artist is not None:
			update_fn(artist)
			if not artist.get_visible():
				artist.set_visible(True)
			return artist
		artist = create_fn()
		registry[key] = artist
		return artist

	def _ensure_annotation(self, ax, registry, key, create_fn, update_fn):
		artist = registry.get(key)
		if artist is not None:
			update_fn(artist)
			if not artist.get_visible():
				artist.set_visible(True)
			return artist
		artist = create_fn()
		registry[key] = artist
		return artist

	def _ensure_bar_collection(self, ax, holder_attr, x, heights, widths, colors, edgecolors, alpha, zorder):
		collection = getattr(self, holder_attr, None)
		if collection is not None and len(collection) == len(heights):
			try:
				for rect, h, c, ec in zip(collection, heights, colors, edgecolors):
					rect.set_height(h)
					rect.set_facecolor(c)
					rect.set_edgecolor(ec)
					rect.set_alpha(alpha)
				if not collection[0].get_visible():
					for rect in collection:
						rect.set_visible(True)
				return collection
			except Exception:
				try:
					collection.remove()
				except Exception:
					pass
				setattr(self, holder_attr, None)
		elif collection is not None:
			try:
				collection.remove()
			except Exception:
				pass
			setattr(self, holder_attr, None)

		collection = ax.bar(
			x,
			heights,
			width=widths,
			color=colors,
			edgecolor=edgecolors,
			alpha=alpha,
			zorder=zorder,
		)
		setattr(self, holder_attr, collection)
		return collection

	def _ensure_ma_line(self, ax, key, x, y, color, linewidth, zorder=5):
		def _create():
			line, = ax.plot(x, y, color=color, linewidth=linewidth, zorder=zorder)
			return line

		def _update(line):
			line.set_data(x, y)
			line.set_color(color)
			line.set_linewidth(linewidth)

		return self._ensure_line(ax, self._ma_lines, key, _create, _update)

	@staticmethod
	def _candle_colors(df_vis, opens, closes, up_color, down_color) -> list:
		colors = []
		for i in range(len(df_vis)):
			state = limit_state(df_vis.iloc[i])
			if state["is_down_limit"]:
				colors.append(down_color)
			elif state["is_up_limit"]:
				colors.append(up_color)
			else:
				colors.append(up_color if closes[i] >= opens[i] else down_color)
		return colors

	# ---------- Candle bodies ----------
	def _draw_candles(self, df_vis, x, opens, highs, lows, closes, candle_colors):
		self._update_candles(df_vis, x, opens, highs, lows, closes, candle_colors)

	def _update_candles(self, df_vis, x, opens, highs, lows, closes, candle_colors):
		width = 0.62
		self._limit_hit_regions = []
		new_len = len(x)

		for i in range(new_len):
			row = df_vis.iloc[i]
			state = limit_state(row)
			color = candle_colors[i]
			body_low = min(opens[i], closes[i])
			body_h = abs(closes[i] - opens[i])
			if body_h < 1e-4:
				body_h = max(0.01, closes[i] * 0.001)
			body_top = body_low + body_h

			self._ensure_line(
				self.ax_price,
				self._candle_wick_lines,
				f"wick_{i}",
				lambda idx=i, c=color: self.ax_price.vlines(
					x[idx], lows[idx], highs[idx], color=c, linewidth=1.1, zorder=3
				),
				lambda line, idx=i, c=color: (
					line.set_segments([[(x[idx], lows[idx]), (x[idx], highs[idx])]]),
					line.set_color(c),
				),
			)

			self._ensure_patch(
				self.ax_price,
				self._candle_patches,
				i,
				lambda idx=i, bl=body_low, bh=body_h, c=color: Rectangle(
					(x[idx] - width / 2, bl), width, bh, facecolor=c, edgecolor=c, linewidth=1.0, zorder=4
				),
				lambda patch, idx=i, bl=body_low, bh=body_h, c=color: (
					patch.set_xy((x[idx] - width / 2, bl)),
					patch.set_width(width),
					patch.set_height(bh),
					patch.set_facecolor(c),
					patch.set_edgecolor(c),
				),
			)

			limit_line_key = f"limit_{i}"
			if state["is_up_limit"]:
				self._ensure_line(
					self.ax_price,
					self._limit_lines,
					limit_line_key,
					lambda idx=i, yt=body_top: self.ax_price.hlines(
						yt,
						x[idx] - width / 2,
						x[idx] + width / 2,
						color=LIMIT_HIGHLIGHT_COLOR,
						linewidth=2.2,
						zorder=5,
					),
					lambda line, idx=i, yt=body_top: (
						line.set_segments([[ (x[idx] - width / 2, yt), (x[idx] + width / 2, yt) ]]),
						line.set_color(LIMIT_HIGHLIGHT_COLOR),
					),
				)
				self._register_limit_hit_region(row, x[i], width, body_low, body_top, lows[i], highs[i], "up")
			elif state["is_down_limit"]:
				self._ensure_line(
					self.ax_price,
					self._limit_lines,
					limit_line_key,
					lambda idx=i, yb=body_low: self.ax_price.hlines(
						yb,
						x[idx] - width / 2,
						x[idx] + width / 2,
						color=LIMIT_HIGHLIGHT_COLOR,
						linewidth=2.2,
						zorder=5,
					),
					lambda line, idx=i, yb=body_low: (
						line.set_segments([[ (x[idx] - width / 2, yb), (x[idx] + width / 2, yb) ]]),
						line.set_color(LIMIT_HIGHLIGHT_COLOR),
					),
				)
				self._register_limit_hit_region(row, x[i], width, body_low, body_top, lows[i], highs[i], "down")
			elif limit_line_key in self._limit_lines:
				self._limit_lines[limit_line_key].set_visible(False)


	def _register_limit_hit_region(self, row, xpos, width, body_low, body_top, low, high, direction: str):
		close = float(row.get("close", 0.0))
		pad = max(abs(body_top - body_low) * 0.45, abs(close) * 0.004, 0.03)
		trade_date = row["date"]
		self._limit_hit_regions.append(
			{
				"x_min": xpos - width / 2 - 0.14,
				"x_max": xpos + width / 2 + 0.14,
				"y_min": min(low, body_low) - pad,
				"y_max": max(high, body_top) + pad,
				"date_key": trade_date.strftime("%Y%m%d"),
				"date_label": trade_date.strftime("%Y-%m-%d"),
				"direction": direction,
			}
		)

	def find_limit_hit(self, xdata, ydata, axes) -> dict | None:
		if axes is not self.ax_price or xdata is None or ydata is None:
			return None
		for region in reversed(self._limit_hit_regions):
			if region["x_min"] <= xdata <= region["x_max"] and region["y_min"] <= ydata <= region["y_max"]:
				return dict(region)
		return None

	# ---------- Hover info ----------
	def _clear_hover(self):
		for art in self._hover_cursors:
			art.remove()
		self._hover_cursors = []
		self._hover_idx = None

	def _on_hover_motion(self, event):
		"""鼠标悬停蜡烛 → 竖线游标 + on_hover(信息行)，信息展示在K线框上面一栏。"""
		df = self._hover_df
		if df is None or event.xdata is None or event.inaxes not in (self.ax_price, self.ax_volume, self.ax_macd):
			return
		i = int(round(event.xdata))
		if i == self._hover_idx:
			return
		self._clear_hover()
		if not 0 <= i < len(df):
			if self.on_hover:
				self.on_hover(None)
			if self.on_hover_bar:
				self.on_hover_bar(None, None)
			self.canvas.draw_idle()
			return
		self._hover_idx = i
		row = df.iloc[i]
		state = limit_state(row)
		theme = self._hover_theme or {}
		d = row["date"]
		date_label = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
		flags = "  ".join(t for cond, t in ((state["is_up_limit"], "涨停"), (state["is_down_limit"], "跌停"),
											  (state["is_one_word"], "一字板"), (bool(float(row.get("isST", 0.0) or 0.0)), "ST")) if cond)
		fmt_vol = lambda v: f"{v / 1e8:.2f}亿" if v >= 1e8 else (f"{v / 1e4:.1f}万" if v >= 1e4 else f"{v:.0f}")
		pct = float(row["pctChg"]) if pd.notna(row.get("pctChg")) else 0.0
		turn = float(row["turnoverRate"]) if pd.notna(row.get("turnoverRate")) else 0.0
		prefix = f"{date_label}  {flags}" if flags else date_label
		text = (
			f"{prefix}   "
			f"开 {float(row['open']):.2f}  高 {float(row['high']):.2f}  低 {float(row['low']):.2f}  收 {float(row['close']):.2f}   "
			f"涨幅 {pct:+.2f}%  量 {fmt_vol(float(row['volume']))}  换手 {turn:.2f}%"
		)
		self._hover_cursors = [
			ax.axvline(i, color=theme.get("ma5", "#eab308"), linewidth=0.9, linestyle="--", alpha=0.8, zorder=6)
			for ax in (self.ax_price, self.ax_volume, self.ax_macd)
		]
		if self.on_hover:
			self.on_hover(text)
		if self.on_hover_bar:
			self.on_hover_bar(date_label, event)
		self.canvas.draw_idle()

	def _on_hover_leave(self, _event):
		if not self._hover_cursors and self._hover_idx is None:
			return
		self._clear_hover()
		if self.on_hover:
			self.on_hover(None)
		if self.on_hover_bar:
			self.on_hover_bar(None, None)
		self.canvas.draw_idle()

	# ---------- Trade markers (human + machine) ----------
	def _draw_trade_markers(self, df_vis, x, highs, lows, closes, ctx: ChartContext):
		for key in list(self._overlay_scatter.keys()):
			if key.startswith("trade_"):
				self._overlay_scatter.pop(key, None)
		for key in list(self._overlay_annotations.keys()):
			if key.startswith("trade_"):
				self._overlay_annotations.pop(key, None)
		self._update_trade_markers(df_vis, x, highs, lows, closes, ctx)

	def _update_trade_markers(self, df_vis, x, highs, lows, closes, ctx: ChartContext):
		date_to_x = {df_vis.iloc[i]["date"].strftime("%Y-%m-%d"): i for i in range(len(df_vis))}

		def _marker_y(idx: int, action: str, level: float = 1.0) -> float:
			high = float(highs[idx])
			low = float(lows[idx])
			close = float(closes[idx])
			span = max(high - low, abs(close) * 0.002, 1e-4)
			pad = max(span * 0.22, abs(close) * 0.003)
			if action == "buy":
				return low - pad * level
			return high + pad * level

		human_action_points = set()
		for d, action, _ in ctx.action_log:
			idx = date_to_x.get(d)
			if idx is None:
				continue
			if action == "BUY":
				human_action_points.add((idx, "buy"))
				y = _marker_y(idx, "buy", level=1.35)
				self._ensure_scatter(
					self.ax_price,
					self._overlay_scatter,
					f"trade_{idx}_buy",
					lambda ix=idx, iy=y: self.ax_price.scatter(ix, iy, s=80, c="#ff2b2b", zorder=6),
					lambda artist, ix=idx, iy=y: artist.set_offsets([[ix, iy]]),
				)
				self._ensure_annotation(
					self.ax_price,
					self._overlay_annotations,
					f"trade_{idx}_buy_label",
					lambda ix=idx, iy=y: self.ax_price.annotate(
						"B",
						xy=(ix, iy),
						xytext=(0, 0),
						textcoords="offset points",
						color="#ffffff",
						fontsize=8,
						fontweight="bold",
						ha="center",
						va="center",
						zorder=7,
					),
					lambda artist, ix=idx, iy=y: artist.set_position((ix, iy)),
				)
			elif action == "SELL":
				human_action_points.add((idx, "sell"))
				y = _marker_y(idx, "sell", level=1.35)
				self._ensure_scatter(
					self.ax_price,
					self._overlay_scatter,
					f"trade_{idx}_sell",
					lambda ix=idx, iy=y: self.ax_price.scatter(ix, iy, s=80, c="#2f7bff", zorder=6),
					lambda artist, ix=idx, iy=y: artist.set_offsets([[ix, iy]]),
				)
				self._ensure_annotation(
					self.ax_price,
					self._overlay_annotations,
					f"trade_{idx}_sell_label",
					lambda ix=idx, iy=y: self.ax_price.annotate(
						"S",
						xy=(ix, iy),
						xytext=(0, 0),
						textcoords="offset points",
						color="#ffffff",
						fontsize=8,
						fontweight="bold",
						ha="center",
						va="center",
						zorder=7,
					),
					lambda artist, ix=idx, iy=y: artist.set_position((ix, iy)),
				)

		if not (ctx.human_machine_enabled and ctx.machine_prediction):
			return

		machine_records = ctx.machine_prediction.get("operation_records", [])
		if not machine_records:
			return
		if (not ctx.machine_instant_reference) and (not ctx.round_finished):
			return

		machine_offset = INITIAL_BARS - 1
		for record in machine_records[0]:
			step = int(record.get("step", -1))
			if step < 0:
				continue
			idx = machine_offset + step
			if idx < 0 or idx >= len(df_vis):
				continue
			action = str(record.get("action", "")).lower()
			if action == "buy":
				is_overlap = (idx, "buy") in human_action_points
				y = _marker_y(idx, "buy", level=1.8 if is_overlap else 1.6)
				self._ensure_scatter(
					self.ax_price,
					self._overlay_scatter,
					f"trade_{idx}_machine_buy",
					lambda ix=idx, iy=y: self.ax_price.scatter(
						ix, iy, s=95, marker="^", c="#ff7a3d", edgecolors="#ff7a3d", zorder=8
					),
					lambda artist, ix=idx, iy=y: artist.set_offsets([[ix, iy]]),
				)
				self._ensure_annotation(
					self.ax_price,
					self._overlay_annotations,
					f"trade_{idx}_machine_buy_label",
					lambda ix=idx, iy=y: self.ax_price.annotate(
						"B",
						xy=(ix, iy),
						xytext=(0, -1),
						textcoords="offset points",
						color="#ffffff",
						fontsize=9,
						fontweight="bold",
						ha="center",
						va="center",
						zorder=9,
					),
					lambda artist, ix=idx, iy=y: artist.set_position((ix, iy)),
				)
			elif action == "sell":
				is_overlap = (idx, "sell") in human_action_points
				y = _marker_y(idx, "sell", level=1.8 if is_overlap else 1.6)
				self._ensure_scatter(
					self.ax_price,
					self._overlay_scatter,
					f"trade_{idx}_machine_sell",
					lambda ix=idx, iy=y: self.ax_price.scatter(
						ix, iy, s=95, marker="v", c="#3dc8c4", edgecolors="#3dc8c4", zorder=8
					),
					lambda artist, ix=idx, iy=y: artist.set_offsets([[ix, iy]]),
				)
				self._ensure_annotation(
					self.ax_price,
					self._overlay_annotations,
					f"trade_{idx}_machine_sell_label",
					lambda ix=idx, iy=y: self.ax_price.annotate(
						"S",
						xy=(ix, iy),
						xytext=(0, 1),
						textcoords="offset points",
						color="#ffffff",
						fontsize=9,
						fontweight="bold",
						ha="center",
						va="center",
						zorder=9,
					),
					lambda artist, ix=idx, iy=y: artist.set_position((ix, iy)),
				)

	def _annotate_marker(self, idx: int, y: float, text: str, zorder: int, y_offset: int = 0):
		key = f"legacy_{idx}_{text}_{y_offset}"
		def _create():
			return self.ax_price.annotate(
				text,
				xy=(idx, y),
				xytext=(0, y_offset),
				textcoords="offset points",
				color="#ffffff",
				fontsize=8,
				fontweight="bold",
				ha="center",
				va="center",
				zorder=zorder,
			)

		def _update(artist):
			self._move_annotation(artist, idx, y)

		self._ensure_annotation(self.ax_price, self._overlay_annotations, key, _create, _update)

	# ---------- Moving averages ----------
	def _draw_moving_averages(self, x, closes, theme: dict):
		self._update_moving_averages(x, closes, theme)

	def _update_moving_averages(self, x, closes, theme: dict):
		ma_series = self._compute_ma_series(closes)
		widths = {5: 1.3, 10: 1.3, 20: 1.3, 30: 1.2, 60: 1.2}
		for period, series in ma_series.items():
			self._ensure_ma_line(
				self.ax_price,
				f"ma{period}",
				x,
				series.to_numpy(),
				theme[f"ma{period}"],
				widths[period],
			)

	@staticmethod
	def _compute_ma_series(closes) -> dict:
		s = pd.Series(closes)
		return {p: s.rolling(p).mean() for p in (5, 10, 20, 30, 60)}

	# ---------- Price panel legend + last-price bubble ----------
	def _decorate_price_axis(self, df_vis, x, opens, closes, theme: dict, up_color: str, down_color: str):
		self.ax_price.grid(axis="y", color=theme["grid_price"], linestyle="-", linewidth=0.6, zorder=0)
		self.ax_price.tick_params(axis="x", colors=theme["tick"], labelbottom=False)
		self.ax_price.tick_params(axis="y", colors=theme["tick"])
		self.ax_price.yaxis.tick_right()
		self.ax_price.set_xlim(-0.8, len(df_vis) - 0.2)
		self.ax_price.set_title("", color=theme["title_text"])

		ma_series = self._compute_ma_series(closes)
		ma_items = [(f"MA{p}:{ma_series[p].iloc[-1]:.2f}", theme[f"ma{p}"]) for p in (5, 10, 20, 30, 60)]
		ma_text_areas = [
			TextArea(ma_text, textprops=dict(color=ma_color, fontsize=11))
			for ma_text, ma_color in ma_items
		]
		for child in list(self.ax_price.get_children()):
			if isinstance(child, AnchoredOffsetbox):
				try:
					child.remove()
				except Exception:
					pass
		self.ax_price.add_artist(
			AnchoredOffsetbox(
				loc="upper left",
				child=HPacker(children=ma_text_areas, align="baseline", pad=0, sep=6),
				pad=0.0,
				borderpad=0.0,
				frameon=False,
				bbox_to_anchor=(0.01, 0.98),
				bbox_transform=self.ax_price.transAxes,
			)
		)

		last_color = up_color if closes[-1] >= opens[-1] else down_color
		self._ensure_annotation(
			self.ax_price,
			self._overlay_annotations,
			"last_price",
			lambda: self.ax_price.annotate(
				f"{closes[-1]:.2f}",
				xy=(x[-1], closes[-1]),
				xytext=(10, 0),
				textcoords="offset points",
				color=theme["price_box_text"],
				fontsize=10,
				va="center",
				ha="left",
				bbox=dict(boxstyle="round,pad=0.18", fc=last_color, ec=last_color, alpha=0.95),
			),
			lambda artist: self._update_last_price_label(artist, x[-1], closes[-1], last_color),
		)

	def _move_annotation(self, artist, x: float, y: float):
		"""把标注挪到新的数据坐标——只改锚点 `.xy`。

		带 `xytext` + `textcoords="offset points"` 的 Annotation，文本位置是
		「锚点 + 偏移」在绘制时算出来的，自身坐标保存的就是那个偏移量；用
		`set_position()` 写数据坐标会把标签甩到画布外（表现出来就是 B/S 文字消失）。
		"""
		artist.xy = (x, y)

	def _update_last_price_label(self, artist, x: float, close: float, color: str):
		artist.xy = (x, close)
		artist.set_text(f"{close:.2f}")
		artist.get_bbox_patch().set_facecolor(color)
		artist.get_bbox_patch().set_edgecolor(color)

	# ---------- Subchart (volume or turnover) ----------
	def _draw_subchart(self, x, vols, turnover_series, candle_colors, theme: dict, metric_key: str):
		self._update_subchart(x, vols, turnover_series, candle_colors, theme, metric_key)

	def _update_subchart(self, x, vols, turnover_series, candle_colors, theme: dict, metric_key: str):
		if metric_key == "volume":
			bar_values = vols / 100.0
			bar_unit_text = "VOL"
		else:
			bar_values = turnover_series
			bar_unit_text = "TURN(%)"

		self._ensure_bar_collection(
			self.ax_volume,
			"_subchart_bar_collection",
			x,
			bar_values,
			0.42,
			candle_colors,
			candle_colors,
			0.9,
			3,
		)
		self.ax_volume.tick_params(axis="x", colors=theme["tick"], labelbottom=False)
		self.ax_volume.tick_params(axis="y", colors=theme["tick"])
		self.ax_volume.yaxis.tick_right()
		self.ax_volume.grid(axis="y", color=theme["grid_minor"], linestyle="-", linewidth=0.4, zorder=0)

		last_bar_value = bar_values[-1] if len(bar_values) else 0.0
		if self._subchart_vol_text is not None:
			try:
				self._subchart_vol_text.set_text(f"{bar_unit_text}: {last_bar_value:.2f}")
				self._subchart_vol_text.set_color(theme["text"])
			except Exception:
				pass
		else:
			self._subchart_vol_text = self.ax_volume.text(
				0.01,
				0.85,
				f"{bar_unit_text}: {last_bar_value:.2f}",
				transform=self.ax_volume.transAxes,
				color=theme["text"],
				fontsize=11,
				ha="left",
				va="center",
			)

	# ---------- MACD panel ----------
	def _draw_macd(self, x, closes, theme: dict, up_color: str, down_color: str):
		self._update_macd(x, closes, theme, up_color, down_color)

	def _update_macd(self, x, closes, theme: dict, up_color: str, down_color: str):
		diff, dea, macd = compute_macd(pd.Series(closes))
		bar_colors = np.array([up_color if m >= 0 else down_color for m in macd])
		self._ensure_bar_collection(
			self.ax_macd,
			"_macd_bar_collection",
			x,
			macd.to_numpy(),
			0.28,
			bar_colors,
			bar_colors,
			0.75,
			3,
		)
		self._ensure_ma_line(self.ax_macd, "macd_diff", x, diff.to_numpy(), up_color, 1.2, zorder=4)
		self._ensure_ma_line(self.ax_macd, "macd_dea", x, dea.to_numpy(), down_color, 1.2, zorder=4)
		self.ax_macd.grid(axis="y", color=theme["grid_minor"], linestyle="-", linewidth=0.4, zorder=0)
		self.ax_macd.tick_params(axis="x", colors=theme["tick"], rotation=0)
		self.ax_macd.tick_params(axis="y", colors=theme["tick"])
		self.ax_macd.yaxis.tick_right()

		macd_text = f"MACD:{macd.iloc[-1]:.2f}  DEA:{dea.iloc[-1]:.2f}  DIFF:{diff.iloc[-1]:.2f}"
		if self._macd_text is not None:
			try:
				self._macd_text.set_text(macd_text)
				self._macd_text.set_color(theme["macd_text"])
			except Exception:
				pass
		else:
			self._macd_text = self.ax_macd.text(
				0.01,
				0.85,
				macd_text,
				transform=self.ax_macd.transAxes,
				color=theme["macd_text"],
				fontsize=11,
				ha="left",
				va="center",
			)

	def _configure_x_ticks(self, df_vis, round_finished: bool, theme: dict):
		self._update_x_ticks(df_vis, round_finished, theme)

	def _update_x_ticks(self, df_vis, round_finished: bool, theme: dict):
		ticks = np.linspace(0, len(df_vis) - 1, 6, dtype=int)
		if round_finished:
			tick_labels = [df_vis.iloc[i]["date"].strftime("%Y-%m-%d") for i in ticks]
		else:
			tick_labels = ["" for _ in ticks]
		self.ax_macd.set_xticks(ticks)
		self.ax_macd.set_xticklabels(tick_labels, fontsize=9, color=theme["tick"])

	# ==================================================================
	# Generic marker drawing (used by live detail view)
	# ==================================================================
	def draw_with_markers(self, df_vis: pd.DataFrame, theme: dict, markers: list[dict],
						 chart_theme_key: str = "dark", subchart_metric_key: str = "volume"):
		"""Draw K-line chart with generic buy/sell markers.

		*markers* is a list of dicts like:
			[{"date": "2026-07-29", "action": "buy"}, ...]
		"""
		from Lushan.ui.theme import CHART_THEMES
		theme = CHART_THEMES.get(chart_theme_key, CHART_THEMES["dark"])
		self._hover_df, self._hover_theme = df_vis, theme

		self._full_reset(theme)

		x, opens, highs, lows, closes, vols, turnover_series = self._prepare_visible_data(df_vis)
		up_color = theme["up"]
		down_color = theme["down"]
		candle_colors = self._candle_colors(df_vis, opens, closes, up_color, down_color)

		self._draw_candles(df_vis, x, opens, highs, lows, closes, candle_colors)
		self._draw_live_markers(df_vis, x, highs, lows, closes, markers)
		self._draw_moving_averages(x, closes, theme)
		self._decorate_price_axis(df_vis, x, opens, closes, theme, up_color, down_color)
		self._draw_subchart(x, vols, turnover_series, candle_colors, theme, subchart_metric_key)
		self._draw_macd(x, closes, theme, up_color, down_color)
		self._configure_x_ticks(df_vis, round_finished=True, theme=theme)

		self.canvas.draw_idle()

	def _draw_live_markers(self, df_vis, x, highs, lows, closes, markers: list[dict]):
		for key in list(self._overlay_scatter.keys()):
			if key.startswith("live_"):
				self._overlay_scatter.pop(key, None)
		for key in list(self._overlay_annotations.keys()):
			if key.startswith("live_"):
				self._overlay_annotations.pop(key, None)
		self._update_live_markers(df_vis, x, highs, lows, closes, markers)

	def _update_live_markers(self, df_vis, x, highs, lows, closes, markers: list[dict]):
		"""Draw generic buy/sell markers from a list of {date, action} dicts."""
		if not markers:
			self._hide_stale_live_markers(set())
			return
		date_to_x = {}
		for i in range(len(df_vis)):
			d = df_vis.iloc[i]["date"]
			if hasattr(d, "strftime"):
				date_to_x[d.strftime("%Y-%m-%d")] = i
			else:
				date_to_x[str(d)[:10]] = i

		def _marker_y(idx: int, action: str) -> float:
			high = float(highs[idx])
			low = float(lows[idx])
			close = float(closes[idx])
			span = max(high - low, abs(close) * 0.002, 1e-4)
			pad = max(span * 0.22, abs(close) * 0.003)
			if action == "buy":
				return low - pad * 1.6
			return high + pad * 1.6

		drawn_keys = set()
		for marker in markers:
			date_str = str(marker.get("date", ""))[:10]
			action = str(marker.get("action", "")).lower()
			if action not in ("buy", "sell"):
				continue
			idx = date_to_x.get(date_str)
			if idx is None:
				continue
			# key 用「动作+日期」而不是切片下标：平移后同一个标记仍复用同一个 artist，
			# 只更新坐标。用下标做 key 会在每次平移时新建 artist、把旧的留在原位置
			# （表现就是 B/S 点不跟着 K 线滑动）。
			key = f"live_{action}_{date_str}"
			drawn_keys.add(key)
			if action == "buy":
				y = _marker_y(idx, "buy")
				self._ensure_scatter(
					self.ax_price,
					self._overlay_scatter,
					key,
					lambda ix=idx, iy=y: self.ax_price.scatter(
						ix, iy, s=100, marker="^", c="#ff2b2b", edgecolors="#ff2b2b", zorder=8
					),
					lambda artist, ix=idx, iy=y: artist.set_offsets([[ix, iy]]),
				)
				self._ensure_annotation(
					self.ax_price,
					self._overlay_annotations,
					f"{key}_label",
					lambda ix=idx, iy=y: self.ax_price.annotate(
						"B",
						xy=(ix, iy),
						xytext=(0, -2),
						textcoords="offset points",
						color="#ffffff",
						fontsize=8,
						fontweight="bold",
						ha="center",
						va="center",
						zorder=8,
					),
					lambda artist, ix=idx, iy=y: self._move_annotation(artist, ix, iy),
				)
			else:
				y = _marker_y(idx, "sell")
				self._ensure_scatter(
					self.ax_price,
					self._overlay_scatter,
					key,
					lambda ix=idx, iy=y: self.ax_price.scatter(
						ix, iy, s=100, marker="v", c="#2f7bff", edgecolors="#2f7bff", zorder=8
					),
					lambda artist, ix=idx, iy=y: artist.set_offsets([[ix, iy]]),
				)
				self._ensure_annotation(
					self.ax_price,
					self._overlay_annotations,
					f"{key}_label",
					lambda ix=idx, iy=y: self.ax_price.annotate(
						"S",
						xy=(ix, iy),
						xytext=(0, 2),
						textcoords="offset points",
						color="#ffffff",
						fontsize=8,
						fontweight="bold",
						ha="center",
						va="center",
						zorder=8,
					),
					lambda artist, ix=idx, iy=y: self._move_annotation(artist, ix, iy),
				)
		self._hide_stale_live_markers(drawn_keys)

	def _hide_stale_live_markers(self, drawn_keys: set):
		"""平移出视野的 B/S 标记只隐藏、不删除（下次滑回来可复用，免得每次重建）。"""
		for key, artist in self._overlay_scatter.items():
			if key.startswith("live_") and key not in drawn_keys:
				artist.set_visible(False)
		for key, artist in self._overlay_annotations.items():
			if key.startswith("live_") and key.rsplit("_label", 1)[0] not in drawn_keys:
				artist.set_visible(False)
