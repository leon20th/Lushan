from Guling.app.theme_pool.report_content import PARSER, inline_spans, sections, source_catalog, stock_rows


def spans(markdown):
    return inline_spans(PARSER.parseInline(markdown)[0].children)


def test_sections_preserve_paragraphs_tables_and_headings_inside_code():
    text = "## 核心结论（短期与中期）\n\n**判断**：观察。\n\n```text\n## 不是章节\n```\n\n## 个股\n\n| 股名 | PE |\n| --- | ---: |\n| 甲 | -5 |"
    result = sections(text)
    assert [s.title for s in result] == ["核心结论", "个股"]
    assert result[0].subtitle == "短期与中期"
    assert any(t.type == "fence" and "不是章节" in t.content for t in result[0].tokens)
    assert any(t.type == "table_open" for t in result[1].tokens)


def test_inline_bold_and_chinese_citations_become_clickable_without_markdown_noise():
    result = spans("**经营现金流**下降[网络1]，需观察【新闻2】和【公告-600001-123】。")
    assert result[0] == ("经营现金流", "bold", "")
    assert [r[2] for r in result if r[2]] == ["source:网络1", "source:新闻2", "source:公告-600001-123"]
    assert "**" not in "".join(r[0] for r in result)


def test_links_are_text_only_unless_http_and_images_are_not_loaded():
    result = spans('[资料](<https://example.org/a>) [文件](file:///etc/passwd) ![图片](https://example.org/a.png) <script>x</script>')
    assert [r[2] for r in result if r[2]] == ["https://example.org/a"]
    assert "图片" in "".join(r[0] for r in result)


def test_legacy_source_ids_remain_resolvable_and_announcements_preserve_evidence_level():
    report = {"sources": [{"title": "政策原文", "url": "https://example.org/policy"}],
              "evidence": {"news": [{"title": "新闻", "date": "2026-12-14", "text": "新闻摘录"}],
                           "snapshot": {"stocks": [{"name": "甲公司", "code": "600001", "announcements": [
                               {"id": "123", "title": "季度报告", "date": "2026-10-30", "text": "公告正文", "evidence_level": "前8页"}]}]}}}
    sources = {s["id"]: s for s in source_catalog(report)}
    assert list(sources) == ["网络1", "新闻1", "公告-600001-123"]
    assert sources["新闻1"]["text"] == "新闻摘录"
    assert sources["公告-600001-123"]["note"] == "前8页"


def test_stock_comparison_keeps_dates_negative_values_and_missing_signals():
    report = {"evidence": {"snapshot": {"focus_codes": ["600001"], "stocks": [
        {"code": "600001", "name": "甲公司", "valuation": {"pe": -5.9, "pe_ttm": None, "date": "2026-12-12"},
         "local_signal": {"action": "买入", "date": "2026-12-15"}},
        {"code": "600002", "name": "乙公司", "valuation": None, "local_signal": None}]}}}
    rows = stock_rows(report)
    assert rows[0]["pe"] == "-5.90" and rows[0]["pe_ttm"] == "—"
    assert rows[0]["valuation_date"] == "2026-12-12"
    assert rows[0]["signal_date"] == "2026-12-15"
    assert rows[0]["focus"]
    assert rows[1]["action"] == "缺失"


def test_diagnostic_extracts_explicit_conclusion_without_inventing_grade():
    from Guling.app.theme_pool.report_content import diagnostic_summary
    result = diagnostic_summary('## 综合判断与关注建议\n\n**综合评级：A**\n\n评级依据：催化有证据，但需确认。\n\n积极信号：订单披露[网络1]\n\n重点风险：量能不足。\n\n## 历史对照\n\n综合评级：S')
    assert result['grade'] == 'A'
    assert result['重点风险'] == '量能不足。'
    assert '[网络1]' in result['积极信号']
    for body in ('关注建议：重点关注', '综合评级：S / A', '综合评级：A\n\n综合评级：C', '```\n综合评级：S\n```'):
        assert diagnostic_summary('## 综合判断与关注建议\n\n' + body)['grade'] == '未评级'


def test_diagnostic_colors_only_explicit_labels():
    from Guling.app.theme_pool.report_content import diagnostic_tone
    assert diagnostic_tone('• 重点风险：业绩不及预期') == 'risk'
    assert diagnostic_tone('积极信号：暂无足够积极证据') == 'positive'
    assert diagnostic_tone('没有重大风险，积极信号尚待验证') == ''


def test_grade_accepts_punctuation_and_explanation_but_not_alternatives():
    from Guling.app.theme_pool.report_content import diagnostic_summary
    for raw in ('**综合评级：B。** 政策可核实，但不足以支撑A级。',
                '**综合评级：B级（观察）**', '综合评级：B；评级依据：资金待确认。',
                '**综合评级：** B，评级依据：关注验证。'):
        assert diagnostic_summary('## 综合判断与关注建议\n\n'+raw)['grade'] == 'B'
    for raw in ('综合评级：B/A', '综合评级：B 或 A', '综合评级：B+','综合评级：B\n\n综合评级：C'):
        assert diagnostic_summary('## 综合判断与关注建议\n\n'+raw)['grade'] == '未评级'


def test_explicit_grade_at_end_or_in_heading_is_supported_without_history_leak():
    from Guling.app.theme_pool.report_content import diagnostic_summary
    for ending in ('## 后续观察与风险\n\n**综合评级：B。** 信号分化。',
                   '## 综合评级：B\n\n评级依据：交易信号分化。'):
        assert diagnostic_summary('## 综合判断与关注建议\n\n关注建议：条件关注。\n\n' + ending)['grade'] == 'B'
    for ending in ('## 历史对照\n\n综合评级：S', '## 风险\n\n> 综合评级：S'):
        assert diagnostic_summary('## 综合判断与关注建议\n\n关注建议：条件关注。\n\n' + ending)['grade'] == '未评级'
