#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""训练 tab 共享数据结构."""

from dataclasses import dataclass


@dataclass
class TradeRecord:
	buy_price: float
	sell_price: float
	pnl_rate: float
