"""按主体、程序、来源及时间判断自动限级。这里不保存个股名单。"""
from collections import defaultdict
from datetime import date
import re

# Signals must describe an action taken against the subject. A mention of a
# policy, a company's own complaint or a shareholder's civil claim is insufficient.
AUTHORITY = r'(?:中国证券监督管理委员会|证监会|证监局|监察委员会|监委|公安机关|公安局)'
ACTIONS = {
    'failure': r'(?:被法院宣告破产|被裁定破产清算|收到.{0,16}终止上市决定书|股票被终止上市)',
    'default': r'(?:债券发生实质性违约|未能按期兑付债券本息)',
    'criminal': r'(?:被|遭).{0,14}(?:司法部|检方|检察院|美方|美国|政府机构|DOJ).{0,12}(?:起诉|指控)|'
                r'(?:被|遭|面临).{0,10}(?:刑事起诉|刑事指控|提起公诉|刑事拘留|刑事强制措施|逮捕)|'
                r'(?:司法部|检方|检察院|DOJ).{0,20}(?:提起公诉|提起刑事诉讼|提起刑事指控|起诉|指控)|收到.{0,10}刑事起诉书',
    'custody': r'被.{0,14}留置|收到.{0,14}留置通知书|采取留置措施',
    'controls': r'(?:被|遭|已|正式).{0,12}(?:列入|纳入|列为|加入).{0,18}(?:实体清单|制裁名单|出口管制清单|SDN清单)|'
                r'(?:美国商务部|美国财政部).{0,25}(?:列入|纳入).{0,12}(?:实体清单|制裁名单|出口管制清单)',
    'regulator': rf'(?:被|遭|收到).{{0,14}}{AUTHORITY}.{{0,12}}(?:立案|行政处罚决定书)|'
                 rf'{AUTHORITY}(?:决定)?对.{{1,20}}立案|收到.{{0,16}}(?:立案告知书|行政处罚决定书)|被立案调查|被立案侦查',
    'lawsuit': r'作为被告.{0,12}重大诉讼|重大诉讼.{0,12}(?:为被告|作为被告)|被提起重大诉讼|被诉重大合同纠纷',
}
ENDINGS = {
    'failure': r'撤销终止上市决定|撤销破产清算裁定',
    'default': r'已全额兑付逾期债券本息',
    'criminal': r'撤销(?:全部)?指控|撤回起诉|不起诉决定书|无罪判决|宣告无罪',
    'custody': r'解除(?:对.{1,14}的)?留置|结束留置|留置措施已解除',
    'controls': r'(?:移出|移除|撤出).{0,16}(?:实体清单|制裁名单|出口管制清单|SDN清单)|(?:实体清单|制裁名单|出口管制清单).{0,10}(?:移出|移除)',
    'regulator': r'撤销立案|终止调查|不予行政处罚决定书|撤销案件决定书',
    'lawsuit': r'重大诉讼.{0,14}(?:撤诉|已结案|终结执行)',
}
ACTION = {k: re.compile(v, re.I) for k, v in ACTIONS.items()}
END = {k: re.compile(v, re.I) for k, v in ENDINGS.items()}
SIGNAL = re.compile('|'.join([*ACTIONS.values(), *ENDINGS.values()]), re.I)
LABELS = {
    'failure': ('破产或终止上市决定', '核对法院裁定、交易所决定及生效时间'),
    'default': ('债券兑付违约', '核实违约金额与兑付安排'),
    'criminal': ('刑事程序或境外指控', '核对司法程序、涉事主体及业务合规影响，指控不等于定罪'),
    'custody': ('关键人员被留置', '核对留置进展、代行职责安排及经营连续性，留置不代表已有定论'),
    'controls': ('制裁或出口管制清单', '核对清单适用范围、采购限制和订单履约情况'),
    'regulator': ('监管立案或处罚', '跟踪立案结论、处罚范围和整改进度，立案本身不代表违法已认定'),
    'lawsuit': ('重大诉讼被告', '核对涉案金额、预计负债和裁判进度，被诉不代表败诉'),
}
OFFICER = re.compile(r'实际控制人|实控人|董事长|法定代表人')
OUTSIDER = re.compile(r'前任|离任|原(?:实际控制人|实控人|董事长|控股股东)|副董事长|副总|供应商|客户|竞争对手|合作方|'
                      r'子公司|参股公司|关联公司|其他公司|股东的|一致行动人')
PERSON = re.compile(r'(?:董事长|实控人|实际控制人)(?:之一)?(?:兼(?:董事长|总经理|总裁))?'
                    r'(?!兼|近日|日前|已经|因|涉嫌|被|遭|收到)([\u4e00-\u9fa5]{2,4}?)(?:先生|女士|近日|被|遭|解除|收到)')
UNCERTAIN = re.compile(r'是否|请问|传闻|网传|传言|据传|谣言|辟谣|澄清|否认|不属实|不实|误传|可能|或将|将被|拟被|'
                       r'尚未被|尚未收到|尚未解除|并未|未曾|未被|未受|未遭|未收到|未发现|没有|不涉及|不存在|并非|并无|暂未|若被|假如|如果|'
                       r'曾被|曾公告|此前|去年|往年|历史|回顾|多年前|风险提示假设|[？?]')
HISTORY = re.compile(r'近[三五345]年|最近[三五345]年|历史|自查报告|法律意见书|募集说明书')
PRIVATE = re.compile(r'非公司事项|个人事项|与公司(?:经营|业务|日常经营)?无关|不涉及公司(?:经营|业务)')
SPLIT = re.compile(r'[。！；;\n]|(?<=？)|(?<=\?)|但是|但(?=公司|董事长|实控人|实际控制人)')


def _subject(sentence, match, names, issuer_title, officers):
    before = sentence[:match.start()]
    action = match.group()
    # An exchange news prefix identifies the issuer, not necessarily the defendant.
    context = re.split(r'[：:】。]', before)[-1][-45:]
    if re.match(r'(?:美国)?(?:司法部|检方|检察院|DOJ)', action, re.I):
        context = sentence[match.end():match.end()+20].split('，')[0]
        issuer_title = False
    if '将' in action and action.startswith(('美国商务部', '美国财政部')):
        context = re.split('列入|纳入', action.split('将', 1)[1])[0]
        issuer_title = False
    target = re.search(r'(?:决定)?对(.{1,20}?)立案', action)
    if target:
        context = target[1]
        issuer_title = False
    if re.search(r'公司(?:及|、|与)(?:其)?(?:控股股东|实控人|实际控制人|关联方)', context):
        return '公司'
    if OUTSIDER.search(context):
        return None
    if OFFICER.search(context) or any(n in context for n in officers):
        return '控制人或关键人员'
    if '控股股东' in context and '间接控股股东' not in context:
        return '控制人或关键人员'
    if re.search(r'股东|董事|监事|总经理|高管|相关方|员工|交易对方|第三方|关注到|获悉|先生|女士|针对', context):
        return None
    if re.search(r'(?:本公司|上市公司|公司)(?:近日|于.{1,15}日|已|现|被|因涉嫌[^，]{1,18})?$', context) and not re.search(r'其他|对方|关联|有限|集团|某公司', context):
        return '公司'
    if any(context.endswith(n) for n in names):
        return '公司'
    if issuer_title and re.fullmatch(r'(?:关于)?(?:因涉嫌.{1,25})?', context) and not target:
        return '公司'


def _signals(row, news, names):
    title, body = row.get('title') or '', row.get('text') or ''
    if HISTORY.search(title):
        return
    # Require an issuer-specific news headline or a local name/code in the
    # same sentence. Mere membership in a news item's stock tags is insufficient.
    scoped = not news or any(title.startswith(n + sep) for n in names for sep in ('：', ':', '（', '(', '回应', '公告', '发布'))
    if news and not any(n in title + body for n in names):
        return
    if news and not scoped and re.match(r'^[^：:]{2,12}[：:]', title):
        return
    officers = PERSON.findall(re.sub(r'\s+', '', body))
    for is_title, text in ((True, title), (False, body)):
        if not is_title:
            text = re.sub(r'\s+', '', text)
        for sentence in SPLIT.split(text):
            if not sentence or not SIGNAL.search(sentence) or UNCERTAIN.search(sentence):
                continue
            if news and not scoped and not any(n in sentence for n in names):
                continue
            if not is_title and (re.search(r'问题\d*[:：]|投资者提问|投资者问|风险因素', sentence) or
                                 re.search(r'传闻|谣言|不属实|否认|辟谣|澄清', title)):
                continue
            if not is_title and any(int(y) < int(row['date'][:4]) for y in re.findall(r'(20\d{2})年\d{1,2}月\d{1,2}日', sentence)):
                continue
            clean = re.sub(r'[《》“”\s]', '', sentence)
            for family, action in ACTION.items():
                ending = END[family].search(clean)
                match = ending or action.search(clean)
                if not match:
                    continue
                actor = _subject(clean, match, names, scoped and is_title, officers)
                if family == 'custody' and actor == '公司':
                    continue
                if family == 'regulator' and '留置' in clean and '证监' not in clean:
                    continue
                if not actor:
                    continue
                # Disclosures repeating media coverage acknowledge the report,
                # not an independent determination of the underlying allegations.
                indirect = bool(re.search(r'报道|报导|媒体称|据悉|市场流传|关注到', clean))
                yield (family, actor), bool(ending), indirect, clean[max(0, match.start()-45):match.end()+30]


def automatic_events(rows, snapshot, asof):
    """每类、每个主体只计一次。仅同主体同类的后续明确解除公告可解除自动限制。"""
    stock = (snapshot.get('stocks') or [{}])[0]
    names = tuple(n for n in (stock.get('name'), snapshot.get('stock_code')) if n and len(n) >= 2)
    groups = defaultdict(list)
    closures = {}
    for row, news in rows:
        day = row.get('date', '')
        try:
            age = (date.fromisoformat(asof) - date.fromisoformat(day)).days
        except (ValueError, TypeError):
            continue
        if not 0 <= age < (30 if news else 180) or not row.get('source_id'):
            continue
        hits = set()
        for key, closed, indirect, excerpt in _signals(row, news, names):
            if closed:
                if not news and not indirect and day > closures.get(key, {}).get('date', ''):
                    closures[key] = row
                continue
            if key in hits:
                continue
            hits.add(key)
            groups[key].append((row, news, indirect, excerpt))

    for (family, actor), hits in groups.items():
        close = closures.get((family, actor))
        if close:
            # A release notice often quotes the original detention verbatim.
            released = set(PERSON.findall(close['title']))
            previous = [h for h in hits if h[0] is close or (
                h[0]['date'] < close['date'] and
                (not released or not released.isdisjoint(PERSON.findall(h[3]))))]
            hits = [h for h in hits if h not in previous]
            if previous and not hits:
                yield dict(source_id=close['source_id'], date=close['date'], kind=LABELS[family][0],
                           title=close['title'], status='结束/解除事项披露，已取消该项自动限级',
                           details='后续公告披露该类措施已解除或结束。其他程序及经营影响仍需分别核对。',
                           automatic=True, event_type=family, priority=3,
                           references=list(dict.fromkeys([close['source_id'], *[h[0]['source_id'] for h in previous]])))
                continue
        hits.sort(key=lambda h: (not h[1] and not h[2], not h[1], h[0]['date']), reverse=True)
        row, news, indirect, excerpt = hits[0]
        direct = not news and not indirect
        private = actor != '公司' and any(PRIVATE.search((r.get('title') or '') + (r.get('text') or '')) for r, *_ in hits)
        # A named person must match in both sources. Two reposts never
        # turn a news story into a company confirmation.
        linked = family == 'criminal' and actor != '公司' and any(
            person in clip for _, is_news, _, news_clip in hits if is_news
            for person in PERSON.findall(news_clip)
            for _, from_news, reported, clip in hits if not from_news and reported)
        if linked and not direct and not private:
            cap, basis = 'E', '公司回应与新闻提到同一关键人员的指控，按高风险筛查，司法结论待核实'
        elif direct and not private and family != 'lawsuit':
            cap = 'E' if family in ('criminal', 'controls', 'failure') else 'D'
            basis = '公司公告明确披露相关程序'
        else:
            cap = 'D' if direct and family == 'lawsuit' and not private else 'C'
            basis = ('披露涉及个人事项，暂按治理风险观察' if private else
                     '重大民事纠纷，责任及损失待核实' if direct else '新闻或转述线索，尚待直接披露确认')
        label, follow = LABELS[family]
        yield dict(source_id=row['source_id'], date=row['date'], kind=label, title=f'{actor} · {label}',
                   status='规则筛查 · ' + basis, cap=cap, automatic=True, event_type=family, actor=actor,
                   priority=0, evidence=basis, body_read=bool(row.get('text')), url=row.get('url', ''),
                   details=f'{row["date"]} 原文摘录「{excerpt}」。{follow}。', follow_up=follow,
                   references=list(dict.fromkeys(h[0]['source_id'] for h in hits)))
