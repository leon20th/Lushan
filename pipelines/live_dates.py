"""实盘默认截止日按已发布的数据选择，不以收盘时间使 14:30 快照失效。"""

from bisect import bisect_left, bisect_right
from datetime import datetime
import json
import logging
from pathlib import Path

import numpy as np

from AshareData.datautils.dataloaders.feature_build.loader_tables import load_key_table
from AshareData.datautils.dataloaders.feature_build.model_ready import LOADER_NPY_DIR
from AshareData.utils.exchanges_utils.a_open import get_trade_date_list


logger = logging.getLogger(__name__)


def get_live_prediction_target(completed_date, *, loader_root=None, now=None):
    """返回 (YYYY-MM-DD, use_c1430)。market_c1430 在快照更新收尾时发布。

    完整日线追上快照时使用完整日线；尚无快照时不凭时间推断今天已有数据。
    每次读发布表，避免 Lushan 会话缓存令默认日期滞后。
    """
    completed = str(completed_date).replace('-', '')[:8]
    end = completed
    use_c1430 = False
    try:
        keys, values = load_key_table('market_c1430', loader_root)
    except FileNotFoundError:
        keys, values = (), ()
    if len(keys) != len(values):
        logger.warning('market_c1430 键值行数不一致，默认日期暂用完整日线')
    elif len(keys):
        calendar = get_trade_date_list()
        today = (now or datetime.now()).strftime('%Y%m%d')
        stop = bisect_right(calendar, today)
        status_path = Path(loader_root or LOADER_NPY_DIR) / 'c1430_status.json'
        if status_path.exists():
            status = json.loads(status_path.read_text(encoding='utf-8'))
            if status.get('state') in ('running', 'failed'):
                stop = min(stop, bisect_left(calendar, str(status['date'])))
        # key = trade_date_idx * 100000；不选未来日期或非法负索引。
        pos = int(np.searchsorted(keys, stop * 100000, side='left')) - 1
        if pos >= 0:
            tdi = int(keys[pos]) // 100000
            if 0 <= tdi < stop:
                snapshot = calendar[tdi]
                if snapshot > completed:
                    end, use_c1430 = snapshot, True
    return f'{end[:4]}-{end[4:6]}-{end[6:]}', use_c1430
