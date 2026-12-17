"""风险正文筛查与人工核验事件台账；关键词只产生线索，不自动认定违法。"""
from datetime import date, datetime, timedelta
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

from Lushan.data.theme_report import check_cancel, fetch_announcement
from Lushan.data.material_events import SIGNAL, automatic_events

RISK = re.compile(r"诉讼|仲裁|起诉|指控|出口管制|制裁|实体清单|SDN清单|立案|留置|刑事|逮捕|公诉|终止调查|撤销案件|宣告无罪|处罚|监管措施|警示函|口头警示|公开谴责|通报批评|冻结|违约|资金占用|担保")
ROUTINE = re.compile(r"管理制度|管理办法|章程|工作细则|议事规则|会计师事务所.*评估|律师.*法律意见")
NEGATIVE = re.compile(r"(?:不存在|未发生|无重大|没有|未涉及|不涉及|未受到|未收到|未被).{0,12}?(?:诉讼|仲裁|起诉|指控|处罚|监管措施|冻结|违约|资金占用)")
CLOSED = re.compile(r"撤诉|结案|履行完毕|终结执行|解除冻结|解除留置|终止调查|撤销立案|撤销指控|移出.{0,10}实体清单")
EVENTS_PATH = Path(__file__).with_name('fundamental_risk_events.json')
EVENT_CAPS = {"controller_criminal_export_controls": "E"}


def risk_clauses(text):
    # Evaluate clauses independently: a denial in one sentence must not erase another event.
    return [s.strip() for s in re.split(r'[。！？!?；;，,\n]|但是|但|然而', text or '')
            if RISK.search(s) and not ROUTINE.search(s) and not NEGATIVE.search(s)]


def candidate(text):
    return bool(risk_clauses(text))


def kind_of(text):
    if re.search(r"起诉|指控|出口管制|制裁|实体清单|留置|刑事|公诉|逮捕", text):
        return "司法/出口管制"
    if re.search(r"诉讼|仲裁", text):
        return "诉讼/仲裁"
    if re.search(r"处罚|监管|警示|谴责|批评|立案", text):
        return "监管/合规"
    if "担保" in text:
        return "对外担保"
    return "其他重大事项"


def reviewed_events(code, asof, path=None):
    """仅加载可追溯的核验记录；未解除事件不会因新闻超过30日自动变安全。"""
    try:
        rows = json.loads(Path(path or EVENTS_PATH).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return []
    result = []
    for row in rows:
        if row.get('code') != code or not row.get('date') or not row.get('reviewed_on'):
            continue
        if max(row['date'], row['reviewed_on']) > asof:
            continue
        if row.get('event_type') not in EVENT_CAPS or not row.get('sources'):
            continue
        if not any(s.get('primary') and s.get('url', '').startswith('https://') for s in row['sources']):
            continue
        event = dict(row)
        event['active'] = not row.get('resolved_on') or row['resolved_on'] > asof
        event['cap'] = EVENT_CAPS[row['event_type']] if event['active'] else None
        event['review_overdue'] = (date.fromisoformat(asof) - date.fromisoformat(row['reviewed_on'])).days > 7
        result.append(event)
    return result


@lru_cache(maxsize=128)
def _risk_file(path, mtime, size):
    try:
        rows = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ()
    result = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        text = str(row.get('title') or '') + '\n' + str(row.get('content') or row.get('summary') or row.get('brief') or '')
        if RISK.search(text) and (candidate(text) or SIGNAL.search(text)):
            result.append((str(row.get('id') or row.get('code') or ''), str(row.get('title') or ''), text))
    return tuple(result)


def risk_fingerprint_events(code, name, cutoff, dataset):
    """缓存已解析风险新闻；同日新消息/正文修订/核验台账变化也触发复查。"""
    events, seen = [], set()
    today = cutoff.date().isoformat()
    for row in reviewed_events(code, today):
        digest = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        events.append({'id': row['id'], 'fingerprint': digest, 'title': row['title'], 'date': row['date']})
    from Lushan.data.daily_events import lookup
    indexed = lookup(dataset, cutoff.date(), [code, name], risk=True)
    for folder in ('news_cls', 'news_em724'):
        for i in range(30):
            path = Path(dataset) / 'scrap_data' / folder / f"{cutoff.date()-timedelta(days=i)}.json"
            try:
                if indexed is not None and path in indexed:
                    items = ((ident, title, text) for title, text, ident in indexed[path])
                else:
                    stat = path.stat()
                    items = _risk_file(str(path), stat.st_mtime_ns, stat.st_size)
            except OSError:
                continue
            for identity, title, text in items:
                if code not in text and (not name or name not in text):
                    continue
                digest = hashlib.sha256((path.stem + text).encode()).hexdigest()
                if digest in seen:
                    continue
                seen.add(digest)
                events.append({'id': '风险新闻-' + (identity or digest[:16]), 'fingerprint': digest,
                               'title': title or text[:80], 'date': path.stem})
    return events


def read_risk_bodies(announcements, cache, cancel=None, online=True, news=()):
    """最多6份专项公告（含新闻指向的近期说明会），每份最多8页，缓存正文。"""
    from Lushan.data.fundamental_inputs import _atomic
    from Lushan.data.theme_report import CN_TZ
    today = datetime.now(CN_TZ).date().isoformat()
    news_dates = [n.get('date', '') for n in news if candidate(n.get('title', '') + '\n' + n.get('text', ''))]
    latest_news = max(news_dates, default='')
    def briefing(a):
        return (latest_news and re.search(r'业绩说明会.*(召开情况|投资者)|投资者.*关系.*记录', a.get('title', ''))
                and 0 <= (date.fromisoformat(latest_news) - date.fromisoformat(a['date'])).days <= 30)
    selected = sorted((a for a in announcements if candidate(a.get('title', '')) or briefing(a)),
                      key=lambda a: (0 if briefing(a) or SIGNAL.search(a['title']) else 2 if kind_of(a['title']) == '对外担保' else 1,
                                     -int(a['date'].replace('-', ''))))
    for ann in selected[:6]:
        check_cancel(cancel)
        if not re.fullmatch(r'https://static\.cninfo\.com\.cn/finalpage/[\w./-]+\.pdf', ann.get('url', ''), re.I):
            continue
        key = hashlib.sha256((str(ann['id']) + ann['url']).encode()).hexdigest()
        path = Path(cache) / 'risk_bodies' / (key + '.json')
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = {}
        if online and not saved.get('text') and saved.get('checked_date') != today:
            saved = dict(fetch_announcement(ann, cancel), checked_date=today)
            _atomic(path, saved)
        ann.update({k: v for k, v in saved.items() if k != 'checked_date'})


def risk_watchlist(evidence):
    events, seen = [], set()
    snapshot = evidence['snapshot']
    asof = (evidence.get('rule_inputs') or {}).get('asof') or evidence['generated_at'][:10]
    for reviewed in evidence.get('reviewed_risk_events', []):
        if reviewed.get('event_type') not in EVENT_CAPS or reviewed.get('code') != snapshot.get('stock_code'):
            continue
        # Archived evidence can include a cap from the older four-grade scale.
        event = dict(reviewed, cap=EVENT_CAPS[reviewed['event_type']] if reviewed['active'] else None,
                     source_id=reviewed['sources'][0]['id'], kind='司法/出口管制', priority=0,
                     evidence='人工核验：司法原文及公司回应；指控不等于定罪', body_read=True)
        event['details'] = reviewed['facts'] + '\n公司回应：' + reviewed['response'] + '\n潜在影响：' + reviewed['impact']
        event['status'] = '指控已核实，司法结论及经营影响待跟踪' if event['active'] else '结束/解除事项已核验'
        event['details'] += '\n核验日期：' + reviewed['reviewed_on']
        if event.get('review_overdue'):
            event['details'] += '；超过7天未复核，维持原风险限制并提示重新核验，不能据此认为已有最新结论。'
        events.append(event)
    rows = [(a, False) for s in snapshot.get('stocks', []) for a in s.get('announcements', [])]
    rows += [(n, True) for n in evidence.get('news', [])]
    rows = [(r, news) for r, news in rows if (r.get('date') or '') <= asof and (news or not ROUTINE.search(r.get('title') or ''))]
    for event in automatic_events(rows, snapshot, asof):
        seen.update(event['references'])
        reviewed = next((e for e in events if e.get('person') and e['person'] in event['details']
                         and event['event_type'] == 'criminal' and event['date'] >= e['date']
                         and event['date'] <= e['reviewed_on']), None)
        if reviewed:
            reviewed['references'] = event['references']
            reviewed['details'] += '\n自动筛查依据：' + event['details']
            continue
        events.append(event)
    for row, is_news in rows:
        title, body = row.get('title') or '', row.get('text') or ''
        clauses = risk_clauses(title + '\n' + body)
        if not clauses:
            continue
        identity = row.get('source_id') or row.get('id') or hashlib.sha256((title + body).encode()).hexdigest()[:16]
        if identity in seen:
            continue
        seen.add(identity)
        content = '；'.join(clauses)
        kind = kind_of(content)
        closed = bool(CLOSED.search(title) and not re.search(r'未.{0,3}(?:' + CLOSED.pattern + ')', title))
        state = '结束/解除事项披露，仍需核对最新进展' if closed else ('新闻线索，主体及事实待核实' if is_news else '公告涉及风险事项，主体及当前状态需核验')
        if '最近五年' in title:
            state = '历史监管情况披露；不等于当前受罚或正在涉诉'
        details = '风险内容：' + content[:380] + '。'
        details += ('资讯命中只作风险提示，不作为违法、败诉或损失的事实认定。' if is_news else
                    '公告含问答、否认或历史事项时，应分别核对；仅凭关键词不认定责任或损失。')
        if kind == '对外担保':
            details += '担保额度不等于实际余额或已发生代偿。'
        events.append({'source_id': identity, 'title': title or content[:80], 'date': row.get('date', ''), 'kind': kind,
                       'status': state, 'details': details, 'url': row.get('url', ''), 'body_read': bool(body),
                       'priority': 1 if not closed and kind == '司法/出口管制' else 3 if kind == '对外担保' else 2,
                       'evidence': '资讯正文线索' if is_news else row.get('evidence_level', '公告标题或正文线索')})
    events.sort(key=lambda e: e['date'] or '', reverse=True)
    return sorted(events, key=lambda e: (e['priority'], {'E':0,'D':1,'C':2}.get(e.get('cap'),3), bool(e.get('automatic'))))
