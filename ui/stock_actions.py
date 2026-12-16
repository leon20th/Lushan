"""股票列表共享操作菜单；所有回调使用打开菜单时冻结的股票集合。"""
from types import SimpleNamespace

import customtkinter as ctk

from Lushan.ui.action_popover import ActionPopover


def show_stock_actions(owner, event, *, app, codes, open_view, generate,
                       select_all, clear_selection, watch_changed=None, extra_actions=(), model_key=None, market_parent=None):
    codes = tuple(dict.fromkeys(codes))
    menu = ActionPopover(owner, owner, f"已选择 {len(codes)} 只股票",
                         "操作作用于所选股票；多选查看可在左侧逐只切换。", event=event)
    menu.body.destroy()
    menu.body = ctk.CTkScrollableFrame(menu, height=max(160, min(550,
        menu.root.winfo_height() / menu._get_widget_scaling() - 130)), fg_color="transparent")
    menu.body.pack(fill="both", expand=True, padx=8, pady=(0, 10))
    available = bool(codes)
    menu.section("查看")
    for title, tab in (("查看 K 线", "K线"), ("查看涨跌停原因", "涨跌停原因"), ("查看个股报告", "报告")):
        menu.action(title, lambda page=tab: open_view(list(codes), page), enabled=available)
    menu.section("研究")
    menu.action("生成交易机会报告", lambda: generate(list(codes), None), enabled=available, primary=True)
    menu.action("重新生成交易机会报告", lambda: generate(list(codes), True), enabled=available)
    menu.action("检查并更新规则基本面", lambda: generate(list(codes), False, 'fundamental'), enabled=available)
    menu.action("重新计算规则基本面", lambda: generate(list(codes), True, 'fundamental'), enabled=available)
    def market_reports(kind='opportunity'):
        from Lushan.app.theme_pool.research import open_market_research
        open_market_research(market_parent, app, model_key, stock_kind=kind)
    menu.action("生成全市场交易机会报告", market_reports,
                enabled=bool(model_key and market_parent is not None))
    menu.action("更新全市场规则基本面", lambda: market_reports("fundamental"),
                enabled=bool(model_key and market_parent is not None))
    menu.section("自选与导出")
    menu.action("加入自选…", lambda: add_watchlist(app, codes, watch_changed), enabled=available)
    from Lushan.data.manager import DataManager
    from AshareData.utils.exchanges_utils.stock_utils import extract_bare_stock_code
    store = DataManager().get_watchlist_store()
    bare = {extract_bare_stock_code(code) for code in codes}
    choices = {}
    for index, watchlist in enumerate(store.list_all()):
        matches = [code for code in watchlist.get('codes', []) if extract_bare_stock_code(code) in bare]
        if matches:
            choices[f"{index + 1}. {watchlist['name']} · {len(matches)} 只"] = (watchlist['id'], watchlist['name'], matches)
    def remove(choice):
        from Lushan.ui.dialogs import ask_yes_no
        key, name, matches = choices[choice]
        if ask_yes_no(app.root, "移出自选", f"将所选的 {len(matches)} 只股票从「{name}」移出？"):
            store.remove_codes(key, matches)
            if watch_changed:
                watch_changed()
    if choices:
        menu.choices("移出自选", choices, "选择分类", remove)
    else:
        menu.action("移出自选（未在自选中）", lambda: None, enabled=False)
    def copy():
        owner.clipboard_clear()
        owner.clipboard_append("\n".join(codes))
    menu.action("复制所选代码", copy, enabled=available)
    menu.action("导出所选到同花顺", lambda: export_stocks(app, codes), enabled=available)
    for title, callback in extra_actions:
        menu.action(title, callback)
    menu.section("选择")
    menu.action("全选当前列表（含分页）", select_all)
    menu.action("取消选择", clear_selection, enabled=available)
    return menu.show()


def add_watchlist(app, codes, on_change=None):
    from Lushan.app.live.table_menu import LiveTableMenuMixin
    from Lushan.data.manager import DataManager
    proxy = SimpleNamespace(app=app, _watchlist=DataManager().get_watchlist_store(),
                            _refresh_sidebar_categories=on_change or (lambda: None))
    LiveTableMenuMixin._ctx_add_to_watchlist(proxy, list(codes))


def export_stocks(app, codes):
    from Lushan.data.manager import DataManager
    from Lushan.data.ths_exchange import write_import_file, next_trade_date_str
    from Lushan.ui.dialogs import show_alert
    latest = str((DataManager().get_dataset_meta() or {}).get('latest_date', ''))[:10].replace('-', '')
    try:
        path = write_import_file(list(codes), '所选股票', next_trade_date_str(latest))
        show_alert(app.root, "导出成功", f"已导出 {len(codes)} 只股票到：\n{path}", level="info")
    except Exception as exc:
        show_alert(app.root, "导出失败", str(exc), level="warn")
