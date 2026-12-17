"""把已保存的研报转换为阅读视图；保持原始结论、日期与引用编号。"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from urllib.parse import urlsplit, unquote

from markdown_it import MarkdownIt

from Guling.services.deepseek_report import safe_url

PARSER = MarkdownIt("commonmark", {"html": False}).enable("table")
REFERENCE = re.compile(r"[\[【](网络\d+|新闻\d+|公告-[\w-]+)[\]】]")


@dataclass
class Section:
    title: str
    subtitle: str
    tokens: list


def sections(markdown):
    """按真正的一级/二级标题分章，代码块中的 # 不作为章节。"""
    result, current = [], Section("研究正文", "", [])
    tokens = PARSER.parse(markdown or "")
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token.type == "heading_open" and token.tag in ("h1", "h2"):
            if current.tokens:
                result.append(current)
            title = tokens[i + 1].content
            match = re.fullmatch(r"(.+?)[（(](.+)[）)]", title)
            current = Section(match[1].strip(), match[2].strip(), []) if match else Section(title, "", [])
            i += 3
        else:
            current.tokens.append(token)
            i += 1
    if current.tokens:
        result.append(current)
    return result


def inline_spans(tokens):
    """返回 (文字, 样式, 链接)；HTML/图片不执行、不联网加载。"""
    result, bold, italic, link = [], 0, 0, ""
    for token in tokens or []:
        if token.type == "strong_open":
            bold += 1
        elif token.type == "strong_close":
            bold = max(0, bold - 1)
        elif token.type == "em_open":
            italic += 1
        elif token.type == "em_close":
            italic = max(0, italic - 1)
        elif token.type == "link_open":
            href = unquote(token.attrGet("href") or "")
            link = href if re.fullmatch(r"source:[\w-]+", href) else safe_url(token.attrGet("href"))
        elif token.type == "link_close":
            link = ""
        elif token.type in ("text", "code_inline", "softbreak", "hardbreak", "image", "html_inline"):
            text = "\n" if token.type == "hardbreak" else " " if token.type == "softbreak" else token.content
            style = "code" if token.type == "code_inline" else "bold_italic" if bold and italic else "bold" if bold else "italic" if italic else "body"
            if link:
                result.append((text, style, link))
                continue
            pos = 0
            for match in REFERENCE.finditer(text):
                if match.start() > pos:
                    result.append((text[pos:match.start()], style, ""))
                result.append((match[0], "citation", "source:" + match[1]))
                pos = match.end()
            if pos < len(text):
                result.append((text[pos:], style, ""))
    return result


def source_catalog(report):
    result = []
    for i, source in enumerate(report.get("sources") or [], 1):
        url = safe_url(source.get("url"))
        result.append({"id": f"网络{i}", "kind": "联网资料", "title": source.get("title") or url,
                       "date": source.get("published_at") or "日期未提供", "url": url,
                       "publisher": urlsplit(url).hostname or "", "text": source.get("snippet") or "点击原文查看完整资料。"})
    evidence = report.get("evidence") or {}
    for i, news in enumerate(evidence.get("news") or [], 1):
        result.append({"id": news.get("source_id") or f"新闻{i}", "kind": "本地新闻",
                       "title": news.get("title") or news.get("text", ""), "date": news.get("date", ""),
                       "publisher": news.get("publisher", ""), "url": safe_url(news.get("url")),
                       "text": news.get("text", ""), "local_file": news.get("local_file", ""), "item_id": news.get("item_id", "")})
    for stock in (evidence.get("snapshot") or {}).get("stocks", []):
        for ann in stock.get("announcements") or []:
            result.append({"id": ann.get("source_id") or f"公告-{stock['code']}-{ann['id']}", "kind": "公司公告",
                           "title": ann.get("title", ""), "date": ann.get("date", ""),
                           "publisher": f"{stock['name']} · {stock['code']} · 巨潮资讯", "url": safe_url(ann.get("url")),
                           "text": ann.get("text") or ann.get("body_error") or "本地仅保存公告标题和链接，未读取正文。",
                           "note": ann.get("evidence_level", "")})
    result.extend(evidence.get("structured_sources") or [])
    if report.get("engine") == "rules":
        category_by_id = {identity: cat["key"] for cat in report.get("rule_result", {}).get("categories", [])
                          for identity in cat["materials"]}
        for item in result:
            item["category"] = category_by_id.get(item["id"], item.get("category"))
    return result


def number(value):
    try:
        value = float(value)
        return f"{value:,.2f}" if math.isfinite(value) else "—"
    except (TypeError, ValueError):
        return "—"


def stock_rows(report):
    """展示值沿用证据快照，缺失/负PE不改写为有利估值。"""
    snapshot = (report.get("evidence") or {}).get("snapshot") or {}
    focus = set(snapshot.get("focus_codes") or [])
    result = []
    for stock in snapshot.get("stocks") or []:
        valuation, signal = stock.get("valuation") or {}, stock.get("local_signal") or {}
        result.append({"code": stock["code"], "name": stock["name"], "focus": stock["code"] in focus,
                       "pe": number(valuation.get("pe")), "pe_ttm": number(valuation.get("pe_ttm")),
                       "valuation_date": valuation.get("date") or "日期缺失", "action": signal.get("action") or "缺失",
                       "signal_date": signal.get("date") or "日期缺失"})
    return result


DIAGNOSTIC_FIELDS = ("综合评级", "评级依据", "积极信号", "重点风险", "升级条件", "失效条件", "关注建议")


def diagnostic_summary(markdown):
    """读取本次结论的显式标签；排除历史对照，不猜评级，冲突评级拒绝展示。"""
    fields = {}
    for section in sections(markdown):
        if "综合判断" not in section.title:
            continue
        for token in section.tokens:
            if token.type != "inline":
                continue
            plain = "".join(text for text, _, _ in inline_spans(token.children))
            # 同一段内的 Markdown 换行也可分隔字段。
            pattern = r"(?:^|\s)(" + "|".join(DIAGNOSTIC_FIELDS) + r")\s*[：:]\s*"
            matches = list(re.finditer(pattern, plain))
            for i, match in enumerate(matches):
                value = plain[match.end():matches[i + 1].start() if i + 1 < len(matches) else len(plain)].strip()
                key = match[1]
                if key in fields and fields[key] != value:
                    fields[key] = "信息冲突" if key == "综合评级" else fields[key] + "；" + value
                else:
                    fields[key] = value
        break
    if "综合评级" not in fields:
        # 部分旧生成结果把本次评级放在文末或独立标题；不读取历史对照和来源章节。
        for section in sections(markdown):
            if any(word in section.title for word in ("综合判断", "前次", "历史", "昨日", "来源", "参考", "引用")):
                continue
            texts = [section.title]
            quoted = 0
            for token in section.tokens:
                if token.type == "blockquote_open":
                    quoted += 1
                elif token.type == "blockquote_close":
                    quoted -= 1
                elif token.type == "inline" and not quoted:
                    texts.append("".join(text for text, _, _ in inline_spans(token.children)))
            for text in texts:
                match = re.match(r"^(综合评级|评级依据)\s*[：:]\s*(.+)", text)
                if match:
                    key, value = match.groups()
                    if key == "综合评级" and key in fields and fields[key] != value:
                        fields[key] = "信息冲突"
                    elif key not in fields:
                        fields[key] = value
    raw = fields.get("综合评级", "")
    match = re.match(r"^(S|A|B|C|D|E|待评级)(?:级)?(?:\s*$|\s*[。；;，,：:（(])", raw)
    fields["grade"] = match[1] if match else "未评级"
    return fields


def diagnostic_tone(text):
    """按明确语义标签着色，不把含有‘风险’的否定句猜成利空。"""
    text = re.sub(r"^[\s•\d.、]+", "", text)
    if re.match(r"(?:重点风险|失效条件)\s*[：:]", text):
        return "risk"
    if re.match(r"积极信号\s*[：:]", text):
        return "positive"
    if re.match(r"(?:升级条件|评级依据|关注建议)\s*[：:]", text):
        return "attention"
    return ""
