"""题材日报与个股研究的本地事实层；日期、口径与缺失值随数据传递。"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import statistics

import pandas as pd

from Guling.data.theme_report import (CN_TZ, DATASET, check_cancel, collect_evidence, finite,
                                    load_news, make_snapshot, stock_code)

FEATURE_NOTES = [
    "wave_history 是因果特征原值，4×4矩阵的通道序为涨停/跌停/高换手/其他；不是收益预测。",
    "v2_daily：展示池、波状态、成交额占比统一采用全部题材归属，跌停续池及最多5个零事件日；每个存续日更新。",
    "成交额和换手率反映交易活跃度，不是主力净流入；本地无可靠的资金净流入、融资余额时不得编造。",
    "同一股票可能属于多个题材，题材成交额占比不能相加当作市场总占比。",
    "本地模型动作是当前模型/参数/空仓模式的模拟策略输出，概率不是上涨概率；信号日期逐股保留。",
    "model_mode表示运行模式；个股position=0仅代表该股当前空仓，不等于每天空仓起始模式。14:30模型信号与收盘量价须分时点解读。",
    "pool_summary.phase 是波龄/强度/衰减的本地启发式标签，不是AI结论；存续期无归因事件且无跌停续池事件时标为静默续池，仍有当天特征。",
    "pool_event 来自每日完整成员位置表；缺行表示数据缺口，不能当作无事件。",
]


def _phase(row, previous):
    if not row:
        return "数据不足"
    if row.get("w_age") is not None and row["w_age"] <= 2:
        return "初生"
    if (row.get("w_decay") or 0) >= 2:
        return "衰减"
    if (row.get("w_ratio") or 0) >= .8:
        return "高位活跃"
    if previous and row.get("w_idx") == previous.get("w_idx") and (row.get("w_ratio") or 0) > (previous.get("w_ratio") or 0):
        return "增强"
    return "回落"


class ResearchData:
    def __init__(self, model_key, model_meta, records, *, theme_data=None, dataset=DATASET,
                 now=None, cancel=None):
        if theme_data is None:
            from Guling.app.theme_pool.data import ThemePoolData
            theme_data = ThemePoolData()
        self.data = theme_data
        self.data.ensure_base()
        self.latest = self.data.latest_tdi()
        self.market_date = self.data.date_of(self.latest)
        self.now = now or datetime.now(CN_TZ)
        self.report_date = self.now.date().isoformat()
        self.model_key, self.model_meta = model_key, deepcopy(model_meta)
        self.records = {stock_code(code): deepcopy(rec) for code, rec in records.items()}
        self.dataset, self.cancel = Path(dataset), cancel
        self._daily, self._snapshots = {}, {}
        self._active = None
        self._ranks = None
        self._events = None

    def _day_events(self):
        if self._events is None:
            from Guling.app.theme_pool.data import HOT
            try:
                df = pd.read_parquet(Path(HOT) / "stock_day_event.parquet", filters=[("tdi", "=", int(self.latest))])
                self._events = {"available": len(df) > 0, "stocks": {}}
                for code, rows in df.groupby("code"):
                    row = rows.sort_values("ch").iloc[0]
                    self._events["stocks"][str(code).zfill(6)] = {"date": self.market_date, **{
                        key: finite(row.get(key)) for key in ("ch", "n_boards", "first_min", "last_min", "open_cnt", "seal_pct", "turn_ff")}}
            except (OSError, ValueError, KeyError):
                self._events = {"available": False, "stocks": {}}
        return self._events

    def active_pools(self):
        if self._active is None:
            check_cancel(self.cancel)
            self._active = self.data.display_pools(self.latest)
        return self._active

    def _daily_state(self, code):
        if code in self._daily:
            return self._daily[code]
        check_cancel(self.cancel)
        paths = [self.dataset / "kline_data/daily_kline_ts" / f"{exchange}.{code}.csv" for exchange in ("sh", "sz", "bj")]
        result = {"status": "本地日线缺失", "net_inflow": None}
        path = next((p for p in paths if p.exists()), None)
        if path:
            try:
                df = pd.read_csv(path, usecols=["date", "close", "amount", "turn", "pctChg", "tradestatus"], dtype={"date": str})
                df = df[df.date.str.replace("-", "") <= self.report_date.replace("-", "")].sort_values("date").tail(10)
                if len(df):
                    last = df.iloc[-1]
                    changes = [finite(v) for v in df.pctChg.tail(5)]
                    compounded = None
                    if len(changes) == 5 and all(v is not None for v in changes):
                        compounded = 1.0
                        for value in changes:
                            compounded *= 1 + value / 100
                        compounded = (compounded - 1) * 100
                    previous_amount = [finite(v) for v in df.amount.iloc[-6:-1]]
                    average = statistics.mean(previous_amount) if len(previous_amount) == 5 and all(v is not None for v in previous_amount) else None
                    amount = finite(last.amount)
                    result = {"date": str(last.date), "close_unadjusted": finite(last.close),
                              "day_change_pct": finite(last.pctChg), "turnover_pct": finite(last.turn),
                              "amount_cny": amount, "return_5d_pct": compounded,
                              "amount_vs_previous_5d": amount / average if amount is not None and average else None,
                              "status": "停牌/无成交" if finite(last.tradestatus) == 0 else "有交易",
                              "net_inflow": None, "source": str(path.relative_to(self.dataset)),
                              "recent": [{"date": str(r.date), "change_pct": finite(r.pctChg),
                                          "amount_cny": finite(r.amount), "turnover_pct": finite(r.turn)} for r in df.itertuples()]}
            except (OSError, ValueError, KeyError):
                result["status"] = "本地日线无法读取"
        self._daily[code] = result
        return result

    def _leader_ranks(self):
        if self._ranks is None:
            path = self.dataset / "built_data/misc/vp15_rank.parquet"
            try:
                df = pd.read_parquet(path, columns=["code", "trade_date_idx", "vp15_rank", "vp15_score"],
                                     filters=[("trade_date_idx", "=", int(self.latest))])
                from AshareData.datautils.dataloaders.leader_rank import market_ranks
                df = market_ranks(df)
                self._ranks = {str(r.code).zfill(6): {"percentile": finite(r.vp15_rank), "score": finite(r.vp15_score),
                               "market_rank": finite(r.market_rank)} for r in df.itertuples()}
            except (OSError, ValueError, KeyError):
                self._ranks = {}
        return self._ranks

    def theme_snapshot(self, pool_key):
        pool_key = int(pool_key)
        if pool_key in self._snapshots:
            return deepcopy(self._snapshots[pool_key])
        check_cancel(self.cancel)
        start = self.active_pools().get(pool_key)
        if start is None:
            raise ValueError("该题材当前不在活跃池中，请刷新题材池后重试。")
        from AshareData.utils.exchanges_utils.stock_utils import stock_code_to_name
        display_entries = {str(c).zfill(6): int(t) for c, t in self.data.wave_pool(pool_key, start, self.latest)}
        members = [(c, stock_code_to_name(c) or c) for c in display_entries]
        snapshot = make_snapshot(pool_key=pool_key, pool_name=self.data.pool_name(pool_key),
                                 pool_date=self.market_date, keywords=self.data.pool_keywords(pool_key), members=members,
                                 model_key=self.model_key, model_meta=self.model_meta,
                                 records={c: self.records[c] for c, _ in members if c in self.records}, focus_limit=0)
        state = self.data.state(pool_key)
        state = state[(state.tdi >= max(start, self.latest - 9)) & (state.tdi <= self.latest)]
        history = []
        for _, row in state.iterrows():
            history.append({"date": self.data.date_of(int(row.tdi)), "tdi": int(row.tdi),
                            **{str(k): finite(v) for k, v in row.items() if str(k).startswith(("w_", "m"))}})
        wave = history[-1] if history else {}
        lifecycle = state.iloc[-1].to_dict() if len(state) else {}
        snapshot["lifecycle"] = {k: lifecycle.get(k) for k in ("continuation", "event_count", "limit_down_count", "wave_start")}
        snapshot["feature_version"] = "v2_daily"
        snapshot["feature_build"] = deepcopy(getattr(self.data, "_daily_meta", None))
        previous = history[-2] if len(history) > 1 else None
        shares = self.data.amt_share(pool_key, self.latest - 9, self.latest)
        money = [{"date": self.data.date_of(int(r.tdi)), "tdi": int(r.tdi), "share": finite(r.amt_share)} for r in shares.itertuples()]
        latest_share = money[-1] if money else {}
        by_tdi = {r["tdi"]: r for r in history}
        delta = None
        if len(money) > 1:
            a, b = money[-2:]
            wa, wb = by_tdi.get(a["tdi"]), by_tdi.get(b["tdi"])
            if (a["share"] is not None and b["share"] is not None and b["tdi"] == a["tdi"] + 1
                    and wa and wb and wa.get("w_idx") == wb.get("w_idx")):
                delta = (b["share"] - a["share"]) * 100
        try:
            pos = self.data.theme_pos(pool_key)
            pos = pos[pos.tdi == self.latest]
            events = {str(r["code"]).zfill(6): {k: finite(v) for k, v in r.items() if str(k).startswith("p_")}
                      for r in pos.to_dict("records")}
        except (OSError, ValueError, KeyError):
            events = {}
        ranks = self._leader_ranks()
        daily_events = self._day_events()
        for stock in snapshot["stocks"]:
            code = stock["code"]
            stock["market"] = deepcopy(self._daily_state(code))
            stock["market"].pop("recent", None)
            stock["pool_event"] = events.get(code)
            stock["daily_event"] = daily_events["stocks"].get(code) or ({"date": self.market_date, "status": "无事件记录", "ch": 3} if daily_events["available"] else None)
            stock["display_entry_date"] = self.data.date_of(display_entries[code])
            stock["leader"] = ranks.get(code)
        leaders = sorted((s for s in snapshot["stocks"] if (s["leader"] or {}).get("market_rank") is not None),
                         key=lambda s: (s["leader"]["market_rank"], s["code"]))[:3]
        counts = {name: sum((s["daily_event"] or {}).get("ch") == channel for s in snapshot["stocks"]) if daily_events["available"] else None
                  for name, channel in (("limit_up", 0), ("limit_down", 1), ("high_turnover", 2))}
        counts["new_entries"] = sum(t == self.latest for t in display_entries.values())
        current_market = [s["market"] for s in snapshot["stocks"] if s["market"].get("date") == self.market_date]
        changes = [s["day_change_pct"] for s in current_market if s.get("day_change_pct") is not None]
        amounts = [s["amount_cny"] for s in current_market if s.get("amount_cny") is not None]
        signals = Counter((s["local_signal"] or {}).get("action", "缺失") for s in snapshot["stocks"])
        gap = self.latest - wave["tdi"] if wave else None
        summary = {"phase": "静默续池" if lifecycle.get("continuation") == "quiet" or (gap and gap > 0) else "跌停续池" if lifecycle.get("continuation") == "limit_down" else _phase(wave, previous), "wave_date": wave.get("date"),
                   "wave_gap_days": gap, "quiet_days": wave.get("w_gap"), "continuation": lifecycle.get("continuation"), "market_date": self.market_date,
                   "members": len(members), **counts, "market_coverage": len(current_market),
                   "event_coverage": len(members) if daily_events["available"] else 0,
                   "rising": sum(v > 0 for v in changes), "falling": sum(v < 0 for v in changes),
                   "median_change_pct": statistics.median(changes) if changes else None,
                   "display_pool_amount_cny": sum(amounts) if amounts else None,
                   "amount_coverage": len(amounts), "amount_share": latest_share.get("share"),
                   "amount_share_date": latest_share.get("date"), "amount_share_delta_pp": delta,
                   "signal_counts": dict(signals), "leader_rank_mean": statistics.mean(s["leader"]["market_rank"] for s in leaders) if leaders else None,
                   "leader_rank_count": len(leaders), "leader_metric": "全市场具体名次，前三均值越小越强；同分并列，不足三只按实际数"}
        snapshot.update(report_kind="theme", report_format="diagnostic_v2", report_date=self.report_date, subject_id=str(pool_key),
                        title=f"{snapshot['pool_name']} · 题材日报", focus_codes=[], focus_limit=0,
                        focus_rule="只研究题材整体；成员与龙头状态仅作为整体判断证据，不逐股展开公司研究。",
                        wave=wave, wave_history=history, amount_share_history=money,
                        leaders=[deepcopy(s) for s in leaders], pool_summary=summary, feature_notes=FEATURE_NOTES)
        self._snapshots[pool_key] = deepcopy(snapshot)
        return snapshot

    def stock_snapshot(self, code, pool_key=None):
        code = stock_code(code)
        if pool_key is not None and int(pool_key) in self.active_pools():
            parent = self.theme_snapshot(int(pool_key))
            selected = next((s for s in parent["stocks"] if s["code"] == code), None)
        else:
            parent, selected = None, None
        from AshareData.utils.exchanges_utils.stock_utils import stock_code_to_name
        name = stock_code_to_name(code) or self.records.get(code, {}).get("name") or code
        snapshot = make_snapshot(pool_key=pool_key if pool_key is not None else "stock", pool_name=parent["pool_name"] if parent else "个股研究",
                                 pool_date=self.market_date, keywords=parent["keywords"] if parent else [], members=[(code, name)],
                                 model_key=self.model_key, model_meta=self.model_meta,
                                 records={code: self.records[code]} if code in self.records else {}, focus_limit=1)
        if selected:
            snapshot["stocks"] = [selected]
            selected["market"] = deepcopy(self._daily_state(code))
        else:
            events = self._day_events()
            snapshot["stocks"][0].update(market=deepcopy(self._daily_state(code)), leader=self._leader_ranks().get(code), pool_event=None,
                                         daily_event=events["stocks"].get(code) or ({"date": self.market_date, "ch": 3, "status": "无事件记录"} if events["available"] else None))
        snapshot.update(report_kind="stock", report_format="diagnostic_v2", feature_version="v2_daily", report_date=self.report_date, subject_id=f"{pool_key or 'stock'}:{code}",
                        stock_code=code, title=f"{name} {code} · 个股研究", related_themes=self.data.pool_names_of(code),
                        pool_context={k: parent[k] for k in ("pool_name", "pool_date", "pool_summary", "wave_history", "amount_share_history")} if parent else None,
                        feature_notes=FEATURE_NOTES, focus_rule="单只股票独立研究；结合所在题材与市场状态，分别讨论基本面、题材关联、交易情绪和资金活跃度。")
        return snapshot


def research_evidence(snapshot, *, cancel=None, progress=lambda _: None, dataset=DATASET, now=None):
    if snapshot["report_kind"] == "fundamental":
        from Guling.data.fundamental_inputs import collect_rule_evidence
        return collect_rule_evidence(snapshot, dataset=dataset, now=now, cancel=cancel, progress=progress)
    if snapshot["report_kind"] in ("stock", "fundamental", "opportunity"):
        evidence = collect_evidence(snapshot, dataset=dataset, now=now, cancel=cancel, progress=progress)
    else:
        now = now or datetime.now(CN_TZ)
        progress("整理题材状态、龙头、成员表现与本地行业新闻…")
        warnings = []
        news = load_news(Path(dataset), snapshot["keywords"], [], now.date(), warnings, limit=45)
        snapshot = deepcopy(snapshot)
        for stock in snapshot["stocks"]:
            stock.update(announcements=[], valuation=None)
        evidence = {"generated_at": now.isoformat(timespec="seconds"), "snapshot": snapshot, "news": news,
                    "warnings": warnings, "coverage": {"pool_stocks": len(snapshot["stocks"]), "focus_stocks": 0,
                    "news": len(news), "pe_records": 0, "pe_ttm_usable": 0, "model_signals": sum(s["local_signal"] is not None for s in snapshot["stocks"]),
                    "announcement_stocks": 0, "announcement_bodies": 0}, "data_notes": list(FEATURE_NOTES)}
    check_cancel(cancel)
    s = evidence["snapshot"]
    if s["report_kind"] != "fundamental" and s["pool_date"] != s["report_date"]:
        evidence["warnings"].append(f"研究日期 {s['report_date']}；题材特征截至 {s['pool_date']}，不代表研究日已完成行情更新。")
    if s.get("pool_summary", {}).get("amount_share_date") != s["pool_date"] and s["report_kind"] == "theme":
        evidence["warnings"].append("成交额占比未覆盖题材数据日，请查看实际记录日期；不可当作当天资金流向。")
    if s["report_kind"] == "theme":
        summary = s["pool_summary"]
        if summary.get("wave_gap_days"):
            evidence["warnings"].append(f"特征波最近记录 {summary['wave_date']}，距题材数据日 {summary['wave_gap_days']} 个交易日；展示池仍存续，旧波状态不是当天强度。")
        for field, name in (("event_coverage", "逐股事件"), ("market_coverage", "同日行情")):
            if summary[field] < summary["members"]:
                evidence["warnings"].append(f"{name}覆盖 {summary[field]}/{summary['members']} 只；缺失不能视为零或无风险。")
    if s['report_kind'] == 'fundamental':
        evidence['warnings'] = [w for w in evidence['warnings'] if '模型信号' not in w and '本地模型' not in w]
        evidence['data_notes'] = ['公司基本面档案跨模型共享；行情变化不直接改变基本面评级。', '财报期、公告日期与估值日期分别标注。']
    else:
        evidence["data_notes"] = list(dict.fromkeys([*evidence.get("data_notes", []), *FEATURE_NOTES]))
    return evidence
