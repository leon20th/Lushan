#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同花顺板块导入/导出文件读写（纯逻辑，无 UI 依赖）.

导出: {板块名}_{next_trade_date}_庐山.txt，一行一个全前缀代码（如 sh.600000）。
导入: 解析 THS 导出的 .txt（UTF-8 / GBK），提取 SHxxxxxx / SZxxxxxx 代码。
"""

import os
import re
from datetime import datetime

THS_IMPORT_DIR = "/mnt/c/Users/hi/Documents/同花顺/导入数据"
THS_EXPORT_DIR = "/mnt/c/Users/hi/Documents/同花顺/导出数据"

_CODE_RE = re.compile(r"^(SH|SZ|sh|sz)(\d{6})$")


def next_trade_date_str(latest_yyyymmdd: str) -> str:
	"""下一交易日（YYYYMMDD）。查询失败或为空时回退到输入值 / 今天。"""
	if not latest_yyyymmdd:
		return datetime.now().strftime("%Y%m%d")
	try:
		from AshareData.utils.exchanges_utils.a_open import get_next_trade_date
		next_date = get_next_trade_date(start_date=latest_yyyymmdd)
		return next_date or latest_yyyymmdd
	except Exception:
		return latest_yyyymmdd


def write_import_file(full_codes: list[str], cat_label: str, next_date: str) -> str:
	"""写同花顺导入文件，返回文件路径。"""
	os.makedirs(THS_IMPORT_DIR, exist_ok=True)
	filepath = os.path.join(THS_IMPORT_DIR, f"{cat_label}_{next_date}_庐山.txt")
	with open(filepath, "w", encoding="utf-8") as f:
		f.write("\n".join(full_codes))
	return filepath


def parse_export_file(filepath: str) -> list[str]:
	"""解析 THS 导出文件，返回 ['sh.600000', ...]；编码无法识别时抛 ValueError。"""
	raw = None
	for encoding in ("utf-8", "gbk", "gb2312"):
		try:
			with open(filepath, "r", encoding=encoding) as f:
				raw = f.read()
			break
		except UnicodeDecodeError:
			continue
	if raw is None:
		raise ValueError(f"无法识别文件编码: {filepath}")

	codes: list[str] = []
	for line in raw.splitlines():
		m = _CODE_RE.match(line.strip().strip("\t"))
		if m:
			codes.append(f"{m.group(1).lower()}.{m.group(2)}")
	return codes


def derive_watchlist_name(filepath: str) -> str:
	"""从文件名推导板块名（去掉前导数字/连字符）。"""
	basename = os.path.splitext(os.path.basename(filepath))[0]
	return re.sub(r"^[\d_\-]+", "", basename).strip() or "导入"
