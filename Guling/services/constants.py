#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Numeric and path constants for the K-line boot camp app."""

from pathlib import Path

from env_setting import ROOT

HISTORY_FILE = Path(ROOT) / "Guling" / ".user_data" / "training_history.json"

INITIAL_BARS = 60
FUTURE_BARS = 30
TOTAL_BARS = INITIAL_BARS + FUTURE_BARS

START_CASH = 1000000.0

ROBOT_ACCOUNT_KEY = "__robot_agent__"  # legacy single-bucket key (dropped on load)
ROBOTS_KEY = "__robots__"  # nested dict of {robot_account_name: {"rounds": [...]}}
META_KEY = "__meta__"
DEFAULT_ROBOT_ACCOUNT = "default"

MAX_HISTORY_ROUNDS = 3000
