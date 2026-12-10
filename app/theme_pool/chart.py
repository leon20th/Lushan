#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材池双图（并排）：左=当前波周期曲线，右=池成交额占大盘比例曲线。

★ 波口径 = 最后特征处理口径（零加工）：波 = theme_state_causal 的 w_idx 段（build_causal_state
  落表，家数归零断波、再起=新波），曲线 y = w_ratio（当日家数/波内峰值，特征原值）。
★ 右图 amt_share = 既有特征口径（build_hotmap_v1 C 块「池全部成员成交额占比」）：
  Σ池成员当日成交额 / Σ全市场当日成交额（%，池=波内累积池，theme_amt_share.parquet 每日追新）。
两图共用时间轴、等宽并排；曲线过点平滑（单调三次插值严格过每个数据点，段间轻微弧度、不甩过冲）。
左图曲线上每时点标注当日新加入池股票（stock_theme_pos.p_is_new 计数，大小∝家数、封顶）。
悬浮：两图同位竖线游标 + on_hover(tdi)；移出画布 on_hover(None)（调用方回退到「当天」）。
"""
import numpy as np
from matplotlib.figure import Figure

from Lushan.ui.theme import (
	ThemedFigureCanvas, get_chart_theme, current_chart_theme_key,
	configure_matplotlib_fonts)


def _smooth_line(x, y):
	"""过点平滑：单调三次插值（PCHIP）严格经过每个数据点，段间平滑不甩过冲。"""
	from scipy.interpolate import PchipInterpolator
	x = np.asarray(x, dtype=float)
	y = np.asarray(y, dtype=float)
	if len(x) < 3:
		return x, y
	xx = np.linspace(x.min(), x.max(), max(200, len(x) * 20))
	return xx, PchipInterpolator(x, y)(xx)


class PoolCycleChart:
	"""并排双面板。on_hover(tdi)：悬浮时点回调；on_hover(None)=移出画布。"""

	def __init__(self, parent, on_hover=None):
		configure_matplotlib_fonts()
		self.on_hover = on_hover
		self._tdi = None
		self._cursor_tdi = None
		self._cursor = None
		self._cursor2 = None
		self.fig = Figure(figsize=(13.0, 7.0), dpi=100)
		gs = self.fig.add_gridspec(2, 1, hspace=0.30)
		self.ax = self.fig.add_subplot(gs[0])
		self.ax2 = self.fig.add_subplot(gs[1], sharex=self.ax)
		self.canvas = ThemedFigureCanvas(self.fig, parent, on_theme_change=self._restyle)
		self.widget = self.canvas.widget
		self.widget.pack(fill="both", expand=True)
		self.canvas.mpl_connect("motion_notify_event", self._on_motion)
		self.canvas.mpl_connect("axes_leave_event", self._on_leave)
		self._apply_style()
		self._empty("「今天有波」的题材才可见 · 点击左侧题材池查看当前波")

	# ---- 主题 ----
	def _theme(self):
		return get_chart_theme(current_chart_theme_key())

	def _apply_style(self):
		th = self._theme()
		self.fig.patch.set_facecolor(th.get("figure_bg", "#0e1420"))
		for ax in (self.ax, self.ax2):
			ax.set_facecolor(th.get("axes_bg", "#0e1420"))
			# 现代风：无边框 + 仅横向虚线网格 + 静音刻度。
			for s in ax.spines.values():
				s.set_visible(False)
			ax.tick_params(colors=th.get("tick", "#8899b0"), labelsize=10,
						   length=0, pad=6)
			ax.grid(True, axis="y", color=th.get("grid_minor", "#1a2235"),
					lw=0.7, alpha=0.55, linestyle=(0, (1, 3)))
			ax.set_axisbelow(True)

	def _restyle(self):
		self._apply_style()
		self.canvas.draw_idle()

	def _empty(self, msg):
		for ax in (self.ax, self.ax2):
			ax.clear()
		self._apply_style()
		self._tdi = None
		self._cursor_tdi = None
		self._cursor = None
		self._cursor2 = None
		self.ax.text(0.5, 0.5, msg, ha="center", va="center",
					 transform=self.ax.transAxes, fontsize=13,
					 color=self._theme().get("text", "#c0ccdf"))
		self.canvas.draw_idle()

	# ---- 绘图 ----
	def plot(self, state_df, wave_df, data, title="", amt_df=None):
		"""state_df: 当前波窗口的 4×4+波状态行（特征口径 w_* 原值）；
		wave_df: 个股位置视图（新加入标注来源，is_new_entry 列）；
		amt_df: 池成交额占比行（tdi, amt_share 特征原值）。"""
		if state_df is None or len(state_df) == 0:
			self._empty("该池无状态数据（非池子题材 / 无波内状态）")
			return
		th = self._theme()
		for ax in (self.ax, self.ax2):
			ax.clear()
		self._apply_style()
		t = state_df.tdi.to_numpy(np.int64)
		y = state_df.w_ratio.to_numpy(float)          # 特征原值：当日家数/波内峰值
		self._tdi = t
		self._cursor_tdi = None
		self._cursor = None
		self._cursor2 = None

		# ---- 左：当前波周期曲线（过点平滑）----
		xs, ys = _smooth_line(t, y)
		self.ax.fill_between(xs, ys, 0, color=th.get("ma10", "#22d3ee"), alpha=0.12)
		self.ax.plot(xs, ys, lw=2.8, alpha=0.95, solid_capstyle="round",
					 color=th.get("ma10", "#22d3ee"), label="波强度 当日家数/峰值")
		if wave_df is not None and len(wave_df):
			new = wave_df[wave_df.is_new_entry > 0].groupby("tdi").size()
			if len(new):
				nt = new.index.to_numpy(np.int64)
				nc = new.to_numpy()
				ny = np.interp(nt, t.astype(float), y)
				self.ax.scatter(nt, ny, s=np.minimum(8 + 4 * np.sqrt(nc), 42),
								color=th.get("up", "#ef4444"), alpha=0.9,
								edgecolors=th.get("axes_bg", "#0e1420"), linewidths=1.2,
								zorder=6, label="当日新加入池")
		self.ax.set_title(f"{title}  ·  当前波周期曲线",
						  fontsize=14, loc="left", pad=12,
						  color=th.get("title_text", "#f0f4fa"))
		self.ax.set_ylim(-0.05, 1.32)
		self.ax.legend(loc="upper right", fontsize=10, frameon=False,
					   labelcolor=th.get("text", "#c0ccdf"))

		# ---- 右：池成交额占大盘比例（特征 amt_share 口径，%）----
		if amt_df is not None and len(amt_df):
			at = amt_df.tdi.to_numpy(np.int64)
			av = amt_df.amt_share.to_numpy(float) * 100.0
			ax2x, ax2y = _smooth_line(at, av)
			self.ax2.fill_between(ax2x, ax2y, 0, color=th.get("ma20", "#a855f7"), alpha=0.12)
			self.ax2.plot(ax2x, ax2y, lw=2.8, alpha=0.95, solid_capstyle="round",
						  color=th.get("ma20", "#a855f7"), label="池成交额/全市场")
			self.ax2.set_title("池成交额占大盘比例（%）", fontsize=14, loc="left", pad=12,
							   color=th.get("title_text", "#f0f4fa"))
			self.ax2.legend(loc="upper right", fontsize=10, frameon=False,
							labelcolor=th.get("text", "#c0ccdf"))
		else:
			self.ax2.text(0.5, 0.5, "无成交额占比数据", ha="center", va="center",
						  transform=self.ax2.transAxes, fontsize=12,
						  color=th.get("text", "#c0ccdf"))

		# 时间轴日期标签：共享 x，上下堆叠只留底图标签（免拥挤）。
		ticks = np.linspace(t.min(), t.max(), min(6, len(t))).astype(int)
		self.ax.set_xticks(ticks)
		self.ax.tick_params(labelbottom=False)
		self.ax2.set_xticks(ticks)
		self.ax2.set_xticklabels([data.date_of(x) for x in ticks], fontsize=10)
		self.canvas.draw_idle()

	# ---- 悬浮 ----
	def _on_motion(self, event):
		if self._tdi is None or event.inaxes not in (self.ax, self.ax2) or event.xdata is None:
			return
		i = int(np.argmin(np.abs(self._tdi.astype(float) - event.xdata)))
		tdi = int(self._tdi[i])
		if tdi == self._cursor_tdi:
			return
		self._cursor_tdi = tdi
		color = self._theme().get("ma5", "#eab308")
		if self._cursor is None:
			self._cursor = self.ax.axvline(tdi, color=color, lw=1.0, alpha=0.8)
			self._cursor2 = self.ax2.axvline(tdi, color=color, lw=1.0, alpha=0.8)
		else:
			self._cursor.set_xdata([tdi, tdi])
			self._cursor2.set_xdata([tdi, tdi])
		self.canvas.draw_idle()
		if self.on_hover:
			self.on_hover(tdi)

	def _on_leave(self, _event):
		self._cursor_tdi = None
		if self._cursor is not None:
			self._cursor.remove()
			self._cursor2.remove()
			self._cursor = None
			self._cursor2 = None
			self.canvas.draw_idle()
		if self.on_hover:
			self.on_hover(None)
