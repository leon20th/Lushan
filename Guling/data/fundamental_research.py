"""独立基本面档案、公告变更检测和可解释的更新决策。"""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import re

from Guling.data.theme_report import DATASET, CN_TZ
from Guling.data.fundamental_risks import RISK, risk_fingerprint_events

SHARED_MODEL = 'fundamental-shared-v1'
IMPORTANT = re.compile(r'年度报告|半年度报告|季度报告|业绩预告|业绩快报|业绩.*修正|审计|重大.*重组|重大.*诉讼|仲裁|违约|破产|退市|重大合同|签订.*合同|项目.*中标|对外投资|重大.*订单|收购|出售.*资产|主营.*变更|控制权.*变更|立案调查|行政处罚|资金占用|风险警示|会计.*更正|分红|利润分配|权益分派|回购|增持|减持|质押|解禁')
IGNORE = re.compile(r'预约|披露时间|管理制度|摘要英文|英文版')


def fundamental_snapshot(snapshot):
    result = deepcopy(snapshot)
    code = result['stock_code']
    result.update(report_kind='fundamental', subject_id=code, model_key=SHARED_MODEL, model_meta={},
                  pool_key='fundamental', pool_name='公司基本面', pool_context=None, related_themes=[],
                  title=f"{result['stocks'][0]['name']} {code} · 规则基本面体检", keywords=[],
                  model_mode='不依赖交易模型', model_updated_at='', feature_notes=['基本面独立评级，财报期、公告日期与估值日期分别标注。'], model_date=None, model_intraday_1430=False)
    for stock in result['stocks']:
        stock.update(local_signal=None, leader=None, pool_event=None, daily_event=None, market={})
    result['focus_rule'] = '公司经营、财务质量、现金流、负债、竞争力、估值与重大公告；独立基本面评级。'
    return result


def announcement_fingerprint(code, cutoff, dataset=DATASET):
    path = Path(dataset) / 'scrap_data/cninfo/stock' / f'{code}.json'
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(raw, list):
            raise ValueError('公告索引格式错误')
    except (OSError, ValueError):
        return {'available': False, 'events': risk_fingerprint_events(code, '', cutoff, dataset), 'latest_date': None}
    events = []
    latest = None
    for item in raw:
        try:
            stamp = datetime.fromtimestamp(float(item['announcementTime']) / 1000, CN_TZ)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        if stamp > cutoff or stamp < cutoff - timedelta(days=550):
            continue
        latest = max(latest or '', stamp.date().isoformat())
        title = str(item.get('announcementTitle') or '')
        if not (IMPORTANT.search(title) or RISK.search(title) or re.search(r'董事长.*辞职|业绩说明会.*召开情况', title)) or IGNORE.search(title):
            continue
        identity = str(item.get('announcementId') or title)
        digest = hashlib.sha256(json.dumps([identity, title, item.get('adjunctUrl'), stamp.isoformat()], ensure_ascii=False).encode()).hexdigest()
        events.append({'id': identity, 'fingerprint': digest, 'title': title, 'date': stamp.date().isoformat(),
                       'url': 'https://static.cninfo.com.cn/' + str(item.get('adjunctUrl') or '')})
    name = next((str(r['secName']) for r in raw if isinstance(r, dict) and r.get('secName')), '')
    events.extend(risk_fingerprint_events(code, name, cutoff, dataset))
    return {'available': True, 'events': sorted(events, key=lambda e: (e['date'], e['id']), reverse=True), 'latest_date': latest}


def latest_fundamental(archive, code, date):
    for entry in archive.list(kind='fundamental', subject=code, model_key=SHARED_MODEL):
        if entry['report_date'] <= date:
            report = archive.read(entry)
            if report and report.get('body'):
                return report
    return None


def assess_fundamental(report, fingerprint, now):
    from Guling.services.fundamental_rules import RULE_VERSION
    reasons = []
    if report and report.get('rule_version') != RULE_VERSION:
        reasons.append('基本面数据源或评级规则已更新')
    if report and report.get('rule_version') == RULE_VERSION and report.get('generated_at', '')[:10] < now.date().isoformat():
        reasons.append('规则基本面每日复核估值与结构化资料')
    old = (report or {}).get('evidence', {}).get('fundamental_baseline', {})
    seen = {event['fingerprint'] for event in old.get('events', [])}
    new = [event for event in fingerprint['events'] if event['fingerprint'] not in seen]
    if not report:
        reasons.append('尚无基本面报告')
    elif not old:
        reasons.append('旧档案缺少公告基准，需要建立更新依据')
    elif new:
        reasons.extend('新增或修订资料：' + event['title'] for event in new[:6])
    age = 0
    if report:
        age = (now.date() - datetime.fromisoformat(report['generated_at']).date()).days
        if age >= 90:
            reasons.append('基本面报告已超过90天，需重新复核')
        elif age >= 30 and (not fingerprint['available'] or not fingerprint['latest_date'] or
                            (now.date() - datetime.fromisoformat(fingerprint['latest_date']).date()).days >= 30):
            reasons.append('30天复查：本地公告覆盖不足，需要复核结构化资料')
    return {'needs_update': bool(reasons), 'reasons': reasons,
            'status': '待更新' if reasons else '已检查，无需更新', 'age_days': age,
            'checked_at': now.isoformat(timespec='seconds'), 'source_available': fingerprint['available'],
            'new_events': new}


def check_fundamental(archive, code, now, dataset=DATASET):
    report = latest_fundamental(archive, code, now.date().isoformat())
    fingerprint = announcement_fingerprint(code, now, dataset)
    if not fingerprint['available'] and report:
        stocks = (report or {}).get('evidence', {}).get('snapshot', {}).get('stocks') or [{}]
        fingerprint['events'] = risk_fingerprint_events(code, stocks[0].get('name', ''), now, dataset)
    decision = assess_fundamental(report, fingerprint, now)
    evidence = (report or {}).get("evidence", {})
    if "market_digest" in evidence and not decision["needs_update"]:
        from AshareData.datautils.dataloaders.fundamentals import market_snapshot
        current = market_snapshot(dataset, code, now.date(), metadata_only=True)
        if current and current[1] != evidence["market_digest"]:
            decision.update(needs_update=True, status="待更新")
            decision["reasons"].append("本地财务数据已更新")
    return report, fingerprint, decision
