from copy import deepcopy
from datetime import datetime, timedelta
import json

from Lushan.data import fundamental_research as fundamental
from Lushan.data.theme_report import CN_TZ
from Lushan.data.research_archive import ResearchArchive
from Lushan.services.research_batch import ResearchRunner
from Lushan.services.fundamental_rules import RULE_VERSION


def snap(model='m', pool='stock'):
    now = datetime.now(CN_TZ)
    return {'report_kind': 'opportunity', 'report_format': 'diagnostic_v2', 'stock_code': '002771',
            'subject_id': f'{pool}:002771', 'pool_key': pool, 'pool_name': '算力', 'model_key': model,
            'report_date': now.date().isoformat(), 'title': '真视通 · 交易机会报告',
            'stocks': [{'code': '002771', 'name': '真视通', 'local_signal': {'action': '买入'}, 'market': {'day_change_pct': 10}}]}


def setup_pipeline(tmp_path, monkeypatch):
    now = datetime.now(CN_TZ)
    read = fundamental.announcement_fingerprint
    monkeypatch.setattr(fundamental, 'announcement_fingerprint', lambda code, cutoff, dataset=None: read(code, cutoff, tmp_path))
    monkeypatch.setattr('Lushan.services.research_batch.report_markdown', lambda report: report['body'])
    runner = ResearchRunner(ResearchArchive(tmp_path / 'archive'))
    calls = []
    def collect(snapshot, **kwargs):
        return {'snapshot': deepcopy(snapshot), 'generated_at': now.isoformat(), 'warnings': []}
    def analyze(evidence, **kwargs):
        calls.append(deepcopy(evidence))
        grade = 'B' if evidence['snapshot']['report_kind'] == 'fundamental' else 'A'
        return {'body': f'## 综合判断与关注建议\n\n综合评级：{grade}\n\n评级依据：测试依据。',
                'evidence': evidence, 'generated_at': now.isoformat()}
    def rules(evidence, **kwargs):
        report = analyze(evidence, **kwargs)
        return dict(report, markdown=report["body"], engine="rules", rule_version=RULE_VERSION)
    monkeypatch.setattr('Lushan.services.research_batch.generate_rule_report', rules)
    return runner, collect, analyze, calls


def test_opportunity_prepares_shared_fundamental_and_reuses_across_models(tmp_path, monkeypatch):
    runner, collect, analyze, calls = setup_pipeline(tmp_path, monkeypatch)
    for model in ('one', 'two'):
        runner.execute([snap(model)], key='test', collector=collect, analyzer=analyze)
    assert [e['snapshot']['report_kind'] for e in calls] == ['fundamental', 'opportunity', 'opportunity']
    assert calls[0]['snapshot']['model_key'] == fundamental.SHARED_MODEL
    assert calls[0]['snapshot']['stocks'][0]['local_signal'] is None
    assert calls[-1]['fundamental_reference']['grade'] == 'B'
    assert len(runner.archive.list(kind='fundamental')) == 1
    assert len(runner.archive.list(kind='opportunity')) == 2
    runner.execute([snap('two')], key='test', only_missing=True, collector=collect, analyzer=analyze)
    assert len(calls) == 3 and runner.state()['skipped'] == 1


def test_new_announcement_invalidates_fundamental_and_today_opportunity(tmp_path, monkeypatch):
    runner, collect, analyze, calls = setup_pipeline(tmp_path, monkeypatch)
    runner.execute([snap()], key='test', collector=collect, analyzer=analyze)
    path = tmp_path / 'scrap_data/cninfo/stock/002771.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([{'announcementId': 'new', 'announcementTitle': '2026年年度业绩预告',
                                'announcementTime': (datetime.now(CN_TZ)-timedelta(minutes=1)).timestamp()*1000}]))
    runner.execute([snap()], key='test', only_missing=True, collector=collect, analyzer=analyze)
    assert [e['snapshot']['report_kind'] for e in calls] == ['fundamental', 'opportunity'] * 2
    assert len(runner.archive.list(kind='fundamental')) == 2
    assert len(runner.archive.list(kind='opportunity')) == 2


def test_fundamental_failure_does_not_masquerade_as_updated_reference(tmp_path, monkeypatch):
    runner, collect, analyze, calls = setup_pipeline(tmp_path, monkeypatch)
    def fail_basic(evidence, **kwargs):
        if evidence['snapshot']['report_kind'] == 'fundamental':
            raise RuntimeError('资料读取失败')
        return analyze(evidence, **kwargs)
    monkeypatch.setattr('Lushan.services.research_batch.generate_rule_report', fail_basic)
    runner.execute([snap()], key='test', collector=collect, analyzer=analyze)
    reference = calls[0]['fundamental_reference']
    assert reference['body'] == '' and reference['check']['needs_update']
    assert reference['check']['error'] == '资料读取失败'
    assert calls[0]['warnings']
    assert not runner.archive.list(kind='fundamental')
    assert len(runner.archive.list(kind='opportunity')) == 1


def test_age_review_future_events_and_price_only_changes(tmp_path):
    now = datetime.now(CN_TZ)
    path = tmp_path / 'scrap_data/cninfo/stock/002771.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([
        {'announcementId': 'future', 'announcementTitle': '年度报告', 'announcementTime': (now+timedelta(days=1)).timestamp()*1000},
        {'announcementId': 'normal', 'announcementTitle': '股票交易异常波动公告', 'announcementTime': (now-timedelta(days=1)).timestamp()*1000}]))
    fingerprint = fundamental.announcement_fingerprint('002771', now, tmp_path)
    assert fingerprint['events'] == []
    report = {'generated_at': now.isoformat(), 'rule_version': RULE_VERSION, 'evidence': {'fundamental_baseline': fingerprint}}
    assert not fundamental.assess_fundamental(report, fingerprint, now)['needs_update']
    report['generated_at'] = (now-timedelta(days=1)).isoformat()
    assert fundamental.assess_fundamental(report, fingerprint, now)['needs_update']


def test_parallel_opportunities_for_same_stock_generate_one_fundamental(tmp_path, monkeypatch):
    runner, collect, analyze, calls = setup_pipeline(tmp_path, monkeypatch)
    runner.execute([snap(pool='1'), snap(pool='2')], key='test', concurrency=2, collector=collect, analyzer=analyze)
    assert sum(e['snapshot']['report_kind'] == 'fundamental' for e in calls) == 1
    assert len(runner.archive.list(kind='opportunity')) == 2


def test_direct_basic_check_reuses_but_force_creates_new_version(tmp_path, monkeypatch):
    runner, collect, analyze, calls = setup_pipeline(tmp_path, monkeypatch)
    basic = fundamental.fundamental_snapshot(snap())
    runner.execute([basic], key='test', collector=collect, analyzer=analyze)
    runner.execute([basic], key='test', collector=collect, analyzer=analyze)
    assert len(calls) == 1 and runner.state()['skipped'] == 1
    runner.execute([basic], key='test', force=True, collector=collect, analyzer=analyze)
    assert len(calls) == 2 and len(runner.archive.list(kind='fundamental')) == 2


def test_old_report_is_retained_when_basic_refresh_fails(tmp_path, monkeypatch):
    runner, collect, analyze, calls = setup_pipeline(tmp_path, monkeypatch)
    runner.execute([snap()], key='test', collector=collect, analyzer=analyze)
    old = runner.archive.read(runner.archive.list(kind='fundamental')[0])
    original_check = fundamental.assess_fundamental
    monkeypatch.setattr(fundamental, 'assess_fundamental', lambda *args: dict(original_check(*args), needs_update=True, reasons=['新财报']))
    def fail_basic(evidence, **kwargs):
        if evidence['snapshot']['report_kind'] == 'fundamental':
            raise RuntimeError('暂不可用')
        return analyze(evidence, **kwargs)
    monkeypatch.setattr('Lushan.services.research_batch.generate_rule_report', fail_basic)
    runner.execute([snap('another-model')], key='test', collector=collect, analyzer=analyze)
    ref = calls[-1]['fundamental_reference']
    assert ref['markdown_path'] == old['markdown_path']
    assert ref['check']['status'] == '更新失败，使用旧资料'
    assert len(runner.archive.list(kind='fundamental')) == 1
