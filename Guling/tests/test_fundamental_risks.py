"""真实遗漏模式：正文藏有指控、标题是回应、财务高分掩盖事件风险。"""
from copy import deepcopy
from datetime import datetime
import json

from Guling.data import fundamental_risks as risks
from Guling.data.fundamental_research import announcement_fingerprint, assess_fundamental
from Guling.data.theme_report import CN_TZ
from Guling.services.fundamental_rules import score_evidence, generate_rule_report, RULE_VERSION
from Guling.tests.test_fundamental_rules import evidence
from Guling.app.theme_pool.report_content import source_catalog


def test_body_only_accusation_and_denial_are_visible_but_not_verdicts():
    ev = evidence()
    before = score_evidence(ev)
    ev['news'] = [{'source_id': '新闻1', 'title': '公司称经营正常', 'date': '2026-12-15',
                   'text': '公司没有重大诉讼。董事长被美国司法部起诉，公司表示坚持合法经营。', 'category': 'governance'}]
    result = score_evidence(ev)
    assert result['risk_watchlist'][0]['kind'] == '司法/出口管制'
    assert '董事长被美国司法部起诉' in result['risk_watchlist'][0]['details']
    assert result['risk_watchlist'][0]['priority'] == 1
    assert result['score'] == before['score'] and result['caps'] == before['caps']
    assert '不能仅据财务分数排除事件风险' in result['opinion']


def test_no_risk_from_boilerplate_negation_but_do_not_erase_other_sentence():
    assert not risks.candidate('对外担保管理制度')
    assert not risks.candidate('公司不存在资金占用')
    assert not risks.candidate('公司未被起诉')
    assert risks.candidate('公司未被起诉，但董事长被美方起诉')
    ev = evidence()
    ev['news'] = [{'source_id': '新闻1', 'title': '公司诉讼尚未结案', 'date': '2026-12-15', 'category': 'governance'}]
    assert '结束/解除' not in risks.risk_watchlist(ev)[0]['status']


def test_verified_event_caps_high_financial_score_and_preserves_sources():
    ev = evidence()
    ev['snapshot']['stock_code'] = ev['snapshot']['stocks'][0]['code'] = '603629'
    before = score_evidence(ev)
    ev['reviewed_risk_events'] = risks.reviewed_events('603629', '2026-12-16')
    report = generate_rule_report(ev)
    result = report['rule_result']
    assert before['grade'] == 'S' and result['grade'] == 'E'
    assert result['score'] == before['score']
    assert result['opinion'].startswith('重大事件风险优先')
    assert result['weakness'].startswith('实际控制人')
    assert '司法' in result['follow_up'][0] or '法院' in result['follow_up'][0]
    assert result['risks'][0].startswith('司法/出口管制')
    catalog = {s['id']: s for s in source_catalog(report)}
    for source in ev['reviewed_risk_events'][0]['sources']:
        assert catalog[source['id']]['url'].startswith('https://')
        assert catalog[source['id']]['category'] == 'governance'
        assert f'(source:{source["id"]})' in report['body']
    assert '指控不等于定罪' in result['rating_policy'] or '不是定罪' in result['rating_policy']


def test_verified_risk_can_rate_without_financials():
    ev = evidence()
    ev['snapshot']['stock_code'] = ev['snapshot']['stocks'][0]['code'] = '603629'
    ev['rule_inputs'] = {'asof': '2026-12-16'}
    ev['reviewed_risk_events'] = risks.reviewed_events('603629', '2026-12-16')
    result = score_evidence(ev)
    assert result['score'] is None and result['grade'] == 'E'


def test_reviewed_events_cutoff_expiry_and_explicit_resolution(tmp_path):
    assert not risks.reviewed_events('603629', '2026-12-07')
    assert not risks.reviewed_events('603629', '2026-12-15')  # no future verification leaked into history
    assert not risks.reviewed_events('002771', '2026-12-16')
    later = risks.reviewed_events('603629', '2027-02-01')[0]
    assert later['review_overdue'] and later['cap'] == 'E'
    row = deepcopy(later)
    row['resolved_on'] = '2027-02-01'
    path = tmp_path / 'events.json'
    path.write_text(json.dumps([row]))
    assert risks.reviewed_events('603629', '2027-01-31', path)[0]['cap'] == 'E'
    assert risks.reviewed_events('603629', '2027-02-01', path)[0]['cap'] is None


def test_risk_news_body_revision_triggers_same_day_refresh(tmp_path):
    now = datetime(2026, 12, 16, 12, tzinfo=CN_TZ)
    ann = tmp_path / 'scrap_data/cninfo/stock/002771.json'
    ann.parent.mkdir(parents=True)
    ann.write_text(json.dumps([{'secName': '测试公司', 'announcementTitle': '普通资料',
                               'announcementTime': now.timestamp()*1000}]))
    old = announcement_fingerprint('002771', now, tmp_path)
    report = {'generated_at': now.isoformat(), 'rule_version': RULE_VERSION, 'evidence': {'fundamental_baseline': old}}
    assert not assess_fundamental(report, old, now)['needs_update']
    path = tmp_path / 'scrap_data/news_cls/2026-12-16.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([{'id': 'abc', 'title': '测试公司回应', 'content': '公司董事长遭起诉，公司称经营正常'}]))
    new = announcement_fingerprint('002771', now, tmp_path)
    assert assess_fundamental(report, new, now)['needs_update']
    report['evidence']['fundamental_baseline'] = new
    assert not assess_fundamental(report, new, now)['needs_update']
    path.write_text(json.dumps([{'id': 'abc', 'title': '测试公司回应', 'content': '公司董事长被指控违反出口管制，公司回应经营正常'}]))
    assert assess_fundamental(report, announcement_fingerprint('002771', now, tmp_path), now)['needs_update']
    future = path.with_name('2026-12-17.json')
    future.write_text(json.dumps([{'title': '测试公司被起诉'}]))
    assert all(e['date'] <= '2026-12-16' for e in announcement_fingerprint('002771', now, tmp_path)['events'])


def test_local_bodies_include_briefing_and_are_bounded(tmp_path, monkeypatch):
    anns = [{'id': str(i), 'title': '关于诉讼进展的公告', 'date': '2026-12-11',
             'url': f'https://static.cninfo.com.cn/finalpage/2026-12-11/{i}.PDF'} for i in range(10)]
    anns.append(dict(anns[0], id='briefing', title='关于2026年第三季度业绩说明会召开情况的公告',
                     url='https://static.cninfo.com.cn/finalpage/2026-12-11/briefing.PDF'))
    import hashlib
    import json
    folder = tmp_path / "scrap_data/cninfo/risk_bodies"
    folder.mkdir(parents=True)
    for ann in anns:
        key = hashlib.sha256((ann['id'] + ann['url']).encode()).hexdigest()
        (folder / (key + ".json")).write_text(json.dumps({"text": "董事长被指控事项的公司回应"}))
    news = [{'title': '公司正常履职', 'text': '董事长被美方起诉', 'date': '2026-12-15'}]
    risks.read_risk_bodies(anns, tmp_path, news=news)
    assert sum(bool(x.get('text')) for x in anns) == 6
    assert anns[-1]['text']


def _case(announcements=(), news=()):
    ev = evidence()
    ev['snapshot']['stocks'][0]['name'] = '示例科技'
    ev['snapshot']['stocks'][0]['announcements'] = [
        dict(source_id=f'公告-{i}', category='governance', date=day, title=title, text=body)
        for i, (day, title, body) in enumerate(announcements)]
    ev['news'] = [dict(source_id=f'新闻{i}', category='governance', date='2026-12-15', title=title, text=body)
                  for i, (title, body) in enumerate(news)]
    return ev


def test_new_issuer_same_person_in_response_and_body_without_registry():
    announcement = ('2026-12-11', '业绩说明会召开情况',
                    '公司董事长林远山先生参加会议。问题1：董事长是否被美方起诉？'
                    '回答：公司关注到有关林远山先生被国外政府机构指控的报道。公司经营正常。')
    news = ('示例科技：生产经营正常', '公司董事长林远山被美国司法部起诉，公司表示会跟踪事件进展。')
    ev = _case([announcement], [news])
    report = generate_rule_report(ev)
    result = report['rule_result']
    assert result['grade'] == 'E' and result['raw_grade'] == 'S'
    assert result['score'] == score_evidence(evidence())['score']
    assert len(result['risk_watchlist']) == 1
    event = result['risk_watchlist'][0]
    assert event['automatic'] and event['actor'] != '公司'
    assert '司法结论待核实' in event['status']
    assert set(event['references']) == {'公告-0', '新闻0'}
    for ref in event['references']:
        assert f'(source:{ref})' in report['body']
    other = (news[0], news[1].replace('林远山', '钱大海'))
    assert score_evidence(_case([announcement], [other]))['grade'] == 'C'


def test_reposted_news_limits_grade_without_claiming_official_confirmation():
    news = ('示例科技：回应经营情况', '公司实际控制人被美国司法部起诉。')
    result = score_evidence(_case(news=[news] * 5))
    assert result['grade'] == 'C' and len(result['caps']) == 1
    assert '上限 C' in result['opinion']
    assert '新闻或转述' in result['caps'][0]['reason']
    assert '司法结论' not in result['opinion']
    assert '限至 C' in next(c for c in result['categories'] if c['key'] == 'governance')['opinion']


def test_separate_procedures_and_closure_with_recap():
    active = ('2026-12-04', '关于公司实际控制人被留置的公告', '')
    end = ('2026-12-08', '关于实际控制人解除留置的公告', '公司于12月4日披露了关于实际控制人被留置的公告。')
    separate = ('2026-12-03', '关于公司收到中国证券监督管理委员会《立案告知书》的公告', '')
    assert score_evidence(_case([active]))['grade'] == 'D'
    closed = score_evidence(_case([active, end]))
    assert closed['grade'] == 'S' and not closed['risks']
    result = score_evidence(_case([end, separate, active]))
    assert result['grade'] == 'D' and len(result['caps']) == 1
    assert '监管' in result['caps'][0]['reason']
    assert score_evidence(_case([end, active, ('2026-12-15', active[1], '')]))['grade'] == 'D'


def test_procedural_events_use_scope_dates_and_strongest_cap():
    for title, grade in [('关于公司被列入美国商务部实体清单的公告', 'E'),
                         ('关于董事长被采取刑事强制措施的公告', 'E'),
                         ('关于公司作为被告涉及重大诉讼的公告', 'D'),
                         ('关于控股股东因个人事项被证监会立案的公告', 'C'),
                         ('关于公司起诉客户的重大诉讼公告', 'S'),
                         ('关于公司未被列入实体清单的声明', 'S'),
                         ('关于实际控制人是否被美方起诉的回应', 'S'),
                         ('关于公司客户被列入制裁名单的公告', 'S'),
                         ('关于最近五年公司被证监会立案和监管措施的公告', 'S')]:
        assert score_evidence(_case([('2026-12-09', title, '')]))['grade'] == grade, title
    for day in ('2026-12-17', '2025-12-16'):
        assert score_evidence(_case([(day, '公司被证监会立案', '')]))['grade'] == 'S'
    assert score_evidence(_case(news=[('其他公司：董事长被美方起诉', '示例科技为同行')]))['grade'] == 'S'
    assert score_evidence(_case(news=[('示例科技：证监会决定对交易方集团立案', '')]))['grade'] == 'S'


def test_reviewed_entry_cannot_be_applied_to_another_issuer():
    ev = evidence()
    ev['reviewed_risk_events'] = risks.reviewed_events('603629', '2026-12-16')
    assert score_evidence(ev)['grade'] == 'S'


def test_release_with_multiple_titles_and_named_earlier_news():
    release = ('2026-12-16', '关于实际控制人、董事长兼总经理解除留置的公告', '此前实控人被留置。')
    news = ('示例科技：实控人兼董事长林远山被实施留置', '')
    assert score_evidence(_case([release], [news]))['grade'] == 'S'
    other = ('2026-12-16', '关于实际控制人钱大海解除留置的公告', '')
    assert score_evidence(_case([other], [news]))['grade'] == 'C'
