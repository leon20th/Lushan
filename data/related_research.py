"""个股关联题材的归档摘要；限定模型和研究日期，不触发生成。"""
from Lushan.app.theme_pool.report_content import diagnostic_summary
from Lushan.data.theme_report import stock_code


def related_theme_reports(archive, code, model_key, date, *, origin_pool=None, theme_data=None):
    code = stock_code(code)
    latest = {}
    for entry in archive.list(kind='theme', model_key=model_key):
        if entry['report_date'] <= date and entry['pool_key'] not in latest:
            report = archive.read(entry)
            if report:
                latest[entry['pool_key']] = (entry, report)
    pools, relation_date = {}, date
    if theme_data is not None:
        theme_data.ensure_base()
        upto = theme_data.latest_tdi()
        relation_date = theme_data.date_of(upto)
        if relation_date <= date:
            for pool, start in theme_data.display_pools(upto).items():
                if any(stock_code(member) == code for member, _ in theme_data.wave_pool(pool, start, upto)):
                    pools[str(pool)] = theme_data.pool_name(pool)
    # 历史日期按当时报告成员建立关联，不使用未来成员状态。
    if theme_data is None or relation_date > date:
        relation_date = date
        for pool, (_, report) in latest.items():
            snapshot = report.get('evidence', {}).get('snapshot', {})
            if any(stock_code(s.get('code', '')) == code for s in snapshot.get('stocks', [])):
                pools[pool] = snapshot.get('pool_name') or pool
    if origin_pool is not None:
        pool = str(origin_pool)
        old = latest.get(pool)
        pools.setdefault(pool, old[1].get('evidence', {}).get('snapshot', {}).get('pool_name', pool) if old else
                         theme_data.pool_name(int(pool)) if theme_data is not None else pool)
    result = []
    for pool, name in pools.items():
        entry, report = latest.get(pool, (None, {}))
        snapshot = report.get('evidence', {}).get('snapshot', {})
        summary = diagnostic_summary(report.get('body') or '')
        leaders, leader_cards = [], []
        for stock in snapshot.get('leaders', [])[:3]:
            rank = (stock.get('leader') or {}).get('market_rank')
            event = stock.get('daily_event') or {}
            market = stock.get('market') or {}
            state = {0: '涨停', 1: '跌停', 2: '高换手', 3: '无涨跌停事件'}.get(event.get('ch'), '事件未记录')
            parts = [stock.get('name') or stock.get('code', ''), f'第{rank:g}名' if rank is not None else '名次未记录', state]
            if event.get('n_boards'):
                parts.append(f"{event['n_boards']}板")
            if market.get('day_change_pct') is not None:
                parts.append(f"{market['day_change_pct']:+.2f}%")
            leaders.append(' · '.join(parts))
            leader_cards.append({'code': stock.get('code', ''), 'name': stock.get('name') or stock.get('code', '名称未记录'),
                                 'rank': rank, 'state': state, 'channel': event.get('ch'),
                                 'market_date': market.get('date'), 'model_key': model_key,
                                 'boards': event.get('n_boards'), 'change_pct': market.get('day_change_pct')})
        result.append({'pool_key': pool, 'name': name, 'grade': summary['grade'] if entry else '暂无报告',
                       'advice': summary.get('关注建议', ''), 'phase': snapshot.get('pool_summary', {}).get('phase', '状态未记录'),
                       'market_date': snapshot.get('pool_date', ''), 'relation_date': relation_date,
                       'report_date': entry['report_date'] if entry else '', 'leaders': leaders, 'leader_cards': leader_cards,
                       'origin': pool == str(origin_pool), 'entry': entry})
    return sorted(result, key=lambda row: (not row['origin'], row['entry'] is None, row['name']))
