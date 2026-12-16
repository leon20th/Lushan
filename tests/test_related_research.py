from Lushan.data.related_research import related_theme_reports


class Archive:
    def __init__(self):
        self.entries, self.reports = [], {}

    def add(self, pool, date, model='m', grade='A', members=('600001',)):
        entry = {'pool_key': str(pool), 'report_date': date, 'model_key': model,
                 'json_path': f'{model}/{pool}/{date}'}
        self.entries.insert(0, entry)
        self.reports[entry['json_path']] = {
            'body': f'## 综合判断与关注建议\n\n综合评级：{grade}\n\n关注建议：条件关注',
            'evidence': {'snapshot': {'pool_name': f'题材{pool}', 'pool_date': date, 'pool_summary': {'phase': '分歧'},
                'stocks': [{'code': code} for code in members], 'leaders': [
                    {'name': '甲', 'leader': {'market_rank': 3}, 'daily_event': {'ch': 0, 'n_boards': 2},
                     'market': {'day_change_pct': 10.01}}]}}}

    def list(self, *, kind, model_key):
        assert kind == 'theme'
        return sorted((e for e in self.entries if e['model_key'] == model_key), key=lambda e: e['report_date'], reverse=True)

    def read(self, entry):
        return self.reports[entry['json_path']]


class Themes:
    def ensure_base(self): pass
    def latest_tdi(self): return 15
    def date_of(self, _): return '2026-12-15'
    def display_pools(self, _): return {1: 10, 2: 10, 3: 10}
    def wave_pool(self, pool, *_): return [('600001' if pool != 3 else '600002', 10)]
    def pool_name(self, pool): return f'题材{pool}'


def test_related_reports_are_scoped_and_preserve_origin_and_missing_reports():
    archive = Archive()
    archive.add(1, '2026-12-14', grade='B')
    archive.add(1, '2026-12-16', grade='S')
    archive.add(1, '2026-12-15', model='another-model', grade='C')
    rows = related_theme_reports(archive, 'sh.600001', 'm', '2026-12-15', origin_pool=2, theme_data=Themes())
    assert [r['pool_key'] for r in rows] == ['2', '1']
    assert rows[0]['grade'] == '暂无报告' and rows[0]['entry'] is None
    assert rows[1]['grade'] == 'B' and rows[1]['report_date'] == '2026-12-14'
    assert '第3名' in rows[1]['leaders'][0] and '涨停' in rows[1]['leaders'][0]
    assert '2板' in rows[1]['leaders'][0]
    assert related_theme_reports(archive, '600999', 'm', '2026-12-15', theme_data=Themes()) == []


def test_historical_relation_does_not_use_future_membership():
    archive = Archive()
    archive.add(4, '2026-12-12', grade='C')
    archive.add(4, '2026-12-14', members=('600002',))
    rows = related_theme_reports(archive, '600001', 'm', '2026-12-13', theme_data=Themes())
    assert [r['pool_key'] for r in rows] == ['4']
    assert rows[0]['grade'] == 'C'
    assert related_theme_reports(archive, '600001', 'm', '2026-12-14', theme_data=Themes()) == []
