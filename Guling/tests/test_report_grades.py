import pytest

from Guling.app.theme_pool.report_content import diagnostic_summary
from Guling.data.event_insights import impact_band
from Guling.data.report_grades import SCALE, grade_change, impact_summary, merge_reference, score_grade
from Guling.data.research_archive import ResearchArchive
from Guling.services.fundamental_rules import score_evidence
from Guling.tests.test_research_workflow import snapshot, collector, analyzer
from Guling.tests.test_fundamental_risks import _case


@pytest.mark.parametrize("score, grade", [
    (90, "S"), (89.9, "A"), (80, "A"), (79.9, "B"), (70, "B"), (69.9, "C"),
    (60, "C"), (59.9, "D"), (40, "D"), (39.9, "E"), (0, "E"), (None, "待评级"),
])
def test_grade_boundaries(score, grade):
    assert score_grade(score) == grade
    assert diagnostic_summary("## 综合判断\n\n综合评级：" + grade)["grade"] == grade


def test_same_scale_trend_and_date_isolation(tmp_path):
    archive = ResearchArchive(tmp_path)

    def save(day, grade, model="a", scale=SCALE):
        snap = snapshot(date=day, model=model)
        body = "## 综合判断\n\n综合评级：" + grade
        report = dict(analyzer(collector(snap)), rating_scale=scale, body=body, markdown=body)
        return archive.save(snap, report)

    save("2026-12-10", "C", scale=None)
    save("2026-12-11", "B", model="other")
    assert "grade_trend" not in save("2026-12-12", "D")
    assert "grade_trend" not in save("2026-12-12", "E")
    change = save("2026-12-13", "C")
    assert "上调2档" in change["grade_trend"] and "E → C" in change["markdown"]
    assert grade_change("E", "S") == "S → E  下调5档"
    assert not grade_change("待评级", "B")


@pytest.mark.parametrize("title,level,cap",[
    ("关于公司收到终止上市决定书的公告",4,"E"),
    ("关于公司被法院宣告破产的公告",4,"E"),
    ("关于公司债券发生实质性违约的公告",3,"D"),
    ("关于公司被证监会立案的公告",3,"D"),
])
def test_evidence_required_for_high_risk(title,level,cap):
    result=score_evidence(_case([("2026-12-14",title,"")]))
    assert result["impact"]["risk"]["level"]==level
    assert result["grade"]==cap
    assert result["raw_grade"]=="S"


def test_contract_stage_ratio_and_scope():
    snap=dict(stock_code="600001",stocks=[dict(name="示例科技")])
    item=dict(source_id="公告-600001-1", title="重大合同", text="公司已签订合同，占上年营业收入的52%",
              event=dict(kind="业务进展",tone="偏正面",intensity=3.9,direction_score=.91))
    assert impact_band(item,snap)=="P4"
    assert impact_band(dict(item,text="中标金额占营收的25%"),snap)=="P3"
    assert impact_band(dict(item,text="拟签订合同，占营业收入的80%"),snap)=="P1"
    assert impact_band(dict(item,source_id="新闻1"),snap)==""
    assert impact_band(dict(item,text="已签订合同，金额未披露"),snap)=="P2"
    assert impact_band(dict(item,text="该合同传闻不属实"),snap)==""


def test_missing_data_and_no_duplicate_compounding():
    assert not impact_summary({})
    signal=dict(band="P1",source_id="新闻1",headline="计划")
    result=impact_summary(dict(event_summary=dict(classified=5,highlights=[signal]*5)))
    assert result["catalyst"]["level"]==1
    assert result["risk"]["level"]==0
    ev={"impact":result}
    merge_reference(ev,dict(rule_result=dict(impact=dict(risk=dict(level=4,source_id="新闻1",reason="风险")))))
    assert ev["impact"]["risk"]["level"]==4
    assert "source_id" not in ev["impact"]["risk"]


def test_legacy_verified_fact_uses_current_policy_without_rewriting_archive():
    from Guling.data.fundamental_risks import reviewed_events
    ev = _case()
    ev["snapshot"]["stock_code"] = "603629"
    event = reviewed_events("603629", "2026-12-16")[0]
    event["cap"] = "C"
    ev["reviewed_risk_events"] = [event]
    result = score_evidence(ev)
    assert result["impact"]["risk"]["level"] == 4
    assert result["grade"] == "E"
    assert event["cap"] == "C"
