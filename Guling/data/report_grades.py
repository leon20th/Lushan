"""共同档位，报告之间只比较同一评级口径。"""
GRADES = "SABCDE"
SCALE = "six-v1"
LEVELS = ((90, "S"), (80, "A"), (70, "B"), (60, "C"), (40, "D"))
RISK = ("未检出负面事件", "轻微", "需留意", "高风险", "极高风险")
CATALYST = ("未检出正面催化", "初步", "实质进展", "强催化", "重大突破")


def score_grade(score):
    if score is None:
        return "待评级"
    return next((grade for threshold, grade in LEVELS if score >= threshold), "E")


def grade_change(grade, previous):
    if grade not in tuple(GRADES) or previous not in tuple(GRADES):
        return ""
    delta = GRADES.index(previous) - GRADES.index(grade)
    if not delta:
        return "与上期持平"
    return f"{previous} → {grade}  {'上调' if delta > 0 else '下调'}{abs(delta)}档"


def impact_summary(evidence, watch=(), forecast=None):
    """Only scoped evidence can reach high bands. Reposts never compound."""
    summary = evidence.get("event_summary") or {}
    impacts = {}
    if summary.get("classified"):
        impacts = {key: {"level": 0, "reason": "已分类材料中未识别明显信号"} for key in ("risk", "catalyst")}

    def offer(key, level, reason, source):
        if level > impacts.get(key, {}).get("level", -1):
            impacts[key] = dict(level=level, reason=reason, source_id=source)

    for event in watch:
        if event.get("cap") in ("C", "D", "E"):
            offer("risk", {"E":4, "D":3, "C":2}[event["cap"]], event["title"], event["source_id"])
    if any(not e.get("cap") and "结束/解除" not in e.get("status","") for e in watch):
        if impacts.get("risk",{}).get("level") == 0:
            del impacts["risk"]
    if forecast:
        offer("risk", 2, forecast["reason"], forecast["source"])
    for item in summary.get("highlights", []):
        if item.get("band"):
            offer("risk" if item["band"][0]=="R" else "catalyst", int(item["band"][1]),
                  item["headline"], item["source_id"])
    return impacts


def grade_text(impacts):
    return "   ·   ".join(
        f"{prefix}{impacts[key]['level']} {words[impacts[key]['level']]}" if key in impacts else f"{name}待核"
        for key, prefix, name, words in (("risk","R","风险",RISK),("catalyst","P","催化",CATALYST))
    )


def merge_reference(evidence, reference):
    """Do not confuse an archived fundamental source ID with this report's news IDs."""
    previous = (reference.get("rule_result") or {}).get("impact", {})
    for key in ("risk", "catalyst"):
        item = previous.get(key)
        if not item or not item["level"]:
            continue
        now = evidence.setdefault("impact", {})
        if item["level"] > now.get(key, {}).get("level", 0):
            stamp = (reference.get("generated_at") or "")[:10]
            now[key] = dict(level=item["level"], reason=f"基本面档案 {stamp} · {item['reason']}")
