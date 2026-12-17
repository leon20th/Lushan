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

from Guling.ui.theme import (
	ThemedFigureCanvas, get_chart_theme, current_chart_theme_key,
	configure_matplotlib_fonts)


def _smooth_line(x, y):
	"""过点平滑：单调三次插值（PCHIP）严格经过每个数据点，段间平滑不甩过冲。"""
	from scipy.interpolate import PchipInterpolator
	x = np.asarray(x, dtype=float)
	y = np.asarray(y, dtype=float)
	if not np.isfinite(x).all() or not np.isfinite(y).all():
		return x, y  # 缺失成交额保留断点，不能插值伪造
	if len(x) < 3:
		return x, y
	xx = np.linspace(x.min(), x.max(), max(200, len(x) * 20))
	return xx, PchipInterpolator(x, y)(xx)

class LeaderChart:
	"""龙头面板：池内 top3 龙头的 60 日具体名次波形。"""

	def __init__(self, parent):
		configure_matplotlib_fonts()
		self.fig = Figure(figsize=(8.0, 4.2), dpi=100)
		self.ax = self.fig.add_subplot(111)
		self.canvas = ThemedFigureCanvas(self.fig, parent, on_theme_change=self._restyle)
		self.widget = self.canvas.widget
		self.widget.pack(fill="both", expand=True)
		self._curves = []
		self._dates = []
		self._hover_i = None
		self._markers = []
		self._tip = None
		self.canvas.mpl_connect("motion_notify_event", self._on_motion)
		self.canvas.mpl_connect("axes_leave_event", self._on_leave)
		self._apply_style()

	def _theme(self):
		return get_chart_theme(current_chart_theme_key())

	def _apply_style(self):
		th = self._theme()
		self.fig.patch.set_facecolor(th.get("figure_bg", "#0e1420"))
		self.ax.set_facecolor(th.get("axes_bg", "#0e1420"))
		for s in self.ax.spines.values():
			s.set_color(th.get("spine", "#2a3548"))
		self.ax.tick_params(colors=th.get("tick", "#8899b0"), labelsize=10)
		self.ax.grid(True, axis="y", color=th.get("grid_minor", "#1a2235"))
		self.ax.set_axisbelow(True)

	def _restyle(self):
		self._apply_style()
		self.canvas.draw_idle()

	def plot(self, curves, dates, title=""):
		"""curves: [(label, y名次 ndarray, color)]；dates: 日期串列表。"""
		th = self._theme()
		self.ax.clear()
		self._apply_style()
		for label, y, color in curves:
			self.ax.plot(range(len(y)), y, lw=2.4, alpha=0.95, solid_capstyle="round",
							 color=color, label=label)
		self.ax.set_yscale("log")
		self.ax.set_ylim(10000, 1)
		self.ax.set_yticks([1, 3, 10, 30, 100, 300, 1000, 3000, 10000])
		self.ax.set_yticklabels(["1", "3", "10", "30", "100", "300", "1,000", "3,000", "10,000"])
		self.ax.minorticks_off()
		self.ax.set_ylabel("全市场名次 · 越靠上越强（固定对数刻度）", color=th.get("text", "#c0ccdf"))
		n = len(dates) if dates else 0
		if n:
			ticks = np.linspace(0, n - 1, min(6, n)).astype(int)
			self.ax.set_xticks(ticks)
			self.ax.set_xticklabels([str(dates[i])[-5:] for i in ticks], fontsize=10)
		self.ax.axhline(10, color=th.get("ma5", "#eab308"), lw=1, ls="--", alpha=0.5)
		if curves:
			self.ax.legend(loc="lower right", fontsize=10, frameon=False,
							   labelcolor=th.get("text", "#c0ccdf"))
		self._dates = [str(d) for d in dates]
		self._curves = [(label, np.asarray(y, dtype=float), color)
						for label, y, color in curves]
		self._clear_hover()
		self.fig.tight_layout()
		self.canvas.draw_idle()

	# ---- K 线式悬浮读数：标记点 + 日期/数值浮框 ----
	def _clear_hover(self):
		self._hover_i = None
		for m in self._markers:
			try:
				m.remove()
			except Exception:
				pass
		self._markers = []
		if self._tip is not None:
			try:
				self._tip.remove()
			except Exception:
				pass
			self._tip = None

	def _on_motion(self, event):
		if not self._curves or event.inaxes is not self.ax or event.xdata is None:
			return
		n = len(self._curves[0][1])
		if not n:
			return
		i = int(np.clip(int(round(event.xdata)), 0, n - 1))
		if i == self._hover_i:
			return
		self._hover_i = i
		self._draw_hover(i)

	def _draw_hover(self, i):
		th = self._theme()
		for m in self._markers:
			m.remove()
		self._markers = []
		lines = [str(self._dates[i]) if i < len(self._dates) else ""]
		for label, y, color in self._curves:
			if i >= len(y) or not np.isfinite(y[i]):
				continue
			self._markers.append(self.ax.plot(
				[i], [y[i]], "o", ms=7, color=color,
				mec=th.get("axes_bg", "#0e1420"), mew=1.6, zorder=12)[0])
			lines.append(f"{label.rsplit(' ', 1)[0]} 第 {y[i]:,.0f} 名")
		if self._tip is not None:
			self._tip.remove()
		n = len(self._curves[0][1])
		flip = i > n * 0.62
		self._tip = self.ax.annotate(
			"\n".join(lines), xy=(i, 1.15),
			xytext=(-10 if flip else 10, -6), textcoords="offset points",
			ha="right" if flip else "left", va="top", fontsize=10,
			color=th.get("text", "#c0ccdf"),
			bbox=dict(boxstyle="round,pad=0.45", fc=th.get("figure_bg", "#0e1420"),
					  ec=th.get("spine", "#2a3548"), alpha=0.92))
		self.canvas.draw_idle()

	def _on_leave(self, _event):
		self._clear_hover()
		self.canvas.draw_idle()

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
		# x=波龄（0=点火前一交易日，强度 0）→ 曲线统一从 (0,0) 起（2026-12-10 用户定）
		t0 = int(t[0]) - 1
		self._age_x = np.arange(len(t) + 1, dtype=float)
		self._age_tdi = np.concatenate([[t0], t])
		self._tdi = t
		self._cursor_tdi = None
		self._cursor = None
		self._cursor2 = None
		self._tip = getattr(self, "_tip", None)
		# 悬浮读数数据（K 线式浮框）：整数点上的原始值 + 日期串。
		self._y_raw = np.concatenate([[0.0], y])
		self._date_str = [data.date_of(int(v)) for v in self._age_tdi]
		self._new_cnt = np.zeros(len(self._age_x))
		if wave_df is not None and len(wave_df):
			nw = wave_df[wave_df.is_new_entry > 0].groupby("tdi").size()
			ni = (nw.index.to_numpy(np.int64) - t0).astype(int)
			m = (ni >= 0) & (ni < len(self._new_cnt))
			self._new_cnt[ni[m]] = nw.to_numpy()[m]
		self._amt_raw = np.full(len(self._age_x), np.nan)
		if amt_df is not None and len(amt_df):
			ai = (amt_df.tdi.to_numpy(np.int64) - t0).astype(int)
			av = amt_df.amt_share.to_numpy(float) * 100.0
			m = (ai >= 0) & (ai < len(self._amt_raw))
			self._amt_raw[ai[m]] = av[m]

		# ---- 左：当前波周期曲线（过点平滑）----
		xs, ys = _smooth_line(self._age_x, np.concatenate([[0.0], y]))
		self.ax.fill_between(xs, ys, 0, color=th.get("ma10", "#22d3ee"), alpha=0.12)
		self.ax.plot(xs, ys, lw=2.8, alpha=0.95, solid_capstyle="round",
					 color=th.get("ma10", "#22d3ee"), label="波强度 当日家数/峰值")
		if wave_df is not None and len(wave_df):
			new = wave_df[wave_df.is_new_entry > 0].groupby("tdi").size()
			if len(new):
				nt = new.index.to_numpy(np.int64)
				nc = new.to_numpy()
				ny = np.interp(nt, t.astype(float), y)
				nx = nt - t0
				self.ax.scatter(nx, ny, s=np.minimum(8 + 4 * np.sqrt(nc), 42),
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
			ax2x, ax2y = _smooth_line(np.concatenate([[0.0], at - t0]),
							 np.concatenate([[0.0], av]))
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
		ticks = np.linspace(0, len(t), min(6, len(t) + 1)).astype(int)
		self.ax.set_xticks(ticks)
		self.ax.tick_params(labelbottom=False)
		self.ax2.set_xticks(ticks)
		self.ax2.set_xticklabels(["0" if a == 0 else data.date_of(int(self._age_tdi[a]))
								 for a in ticks], fontsize=10)
		self.canvas.draw_idle()

	# ---- 悬浮 ----
	def _on_motion(self, event):
		if self._tdi is None or event.inaxes not in (self.ax, self.ax2) or event.xdata is None:
			return
		i = int(np.argmin(np.abs(self._age_x - event.xdata)))
		i = int(np.clip(i, 0, len(self._age_tdi) - 1))
		tdi = int(self._age_tdi[i])
		if tdi == self._cursor_tdi:
			return
		self._cursor_tdi = tdi
		xp = float(self._age_x[i])
		color = self._theme().get("ma5", "#eab308")
		if self._cursor is None:
			self._cursor = self.ax.axvline(xp, color=color, lw=1.0, alpha=0.8)
			self._cursor2 = self.ax2.axvline(xp, color=color, lw=1.0, alpha=0.8)
		else:
			self._cursor.set_xdata([xp, xp])
			self._cursor2.set_xdata([xp, xp])
		self._draw_tip(i, xp)
		self.canvas.draw_idle()
		if self.on_hover:
			self.on_hover(tdi)

	def _draw_tip(self, i, xp):
		"""K 线式浮框：日期 + 波强度/当日新入/成交额占比（整数点原始值）。"""
		th = self._theme()
		lines = [str(self._date_str[i]) if i < len(self._date_str) else ""]
		if i == 0:
			lines.append("点火前")
		lines.append(f"波强度 {self._y_raw[i]:.2f}")
		if i < len(self._new_cnt) and self._new_cnt[i] > 0:
			lines.append(f"当日新入 {int(self._new_cnt[i])} 只")
		if i < len(self._amt_raw) and not np.isnan(self._amt_raw[i]):
			lines.append(f"成交额占比 {self._amt_raw[i]:.2f}%")
		if self._tip is not None:
			try:
				self._tip.remove()
			except Exception:
				pass
		flip = xp > (self._age_x[-1] if len(self._age_x) else 1) * 0.62
		self._tip = self.ax.annotate(
			"\n".join(lines), xy=(xp, 1.28),
			xytext=(-10 if flip else 10, -6), textcoords="offset points",
			ha="right" if flip else "left", va="top", fontsize=10,
			color=th.get("text", "#c0ccdf"),
			bbox=dict(boxstyle="round,pad=0.45", fc=th.get("figure_bg", "#0e1420"),
					  ec=th.get("spine", "#2a3548"), alpha=0.92))

	def _on_leave(self, _event):
		self._cursor_tdi = None
		if self._cursor is not None:
			self._cursor.remove()
			self._cursor2.remove()
			self._cursor = None
			self._cursor2 = None
		if self._tip is not None:
			try:
				self._tip.remove()
			except Exception:
				pass
			self._tip = None
		self.canvas.draw_idle()
		if self.on_hover:
			self.on_hover(None)
