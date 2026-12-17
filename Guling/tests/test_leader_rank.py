from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest

from AshareData.datautils.dataloaders.leader_rank import market_ranks, top_rank_mean
from Guling.app.theme_pool.data import ThemePoolData


def test_market_rank_is_daily_ordinal_with_ties_and_excludes_ineligible():
    frame = pd.DataFrame({'trade_date_idx': [1, 1, 1, 1, 1, 2],
                          'vp15_score': [100, 100, 30, 999, float('nan'), -10],
                          'vp15_rank': [.99, .99, .8, 0, .5, .2]})
    ranks = market_ranks(frame).market_rank
    assert ranks.iloc[:3].tolist() == [1, 1, 3]
    assert ranks.iloc[3:5].isna().all()
    assert ranks.iloc[5] == 1
    assert top_rank_mean([1, 100, 200, 500]) == pytest.approx(301 / 3)
    assert top_rank_mean([10, 30, None]) == 20
    assert top_rank_mean([None, float('nan')]) is None


def test_leader_history_aligns_calendar_and_preserves_missing_dates():
    data = ThemePoolData()
    data._vp15 = market_ranks(pd.DataFrame([
        {'code': code, 'trade_date_idx': day, 'vp15_score': score,
         'vp15_rank': .99, 'vp15_up': 10, 'vp15_down': 1}
        for code, day, score in [('000001', 1, 100), ('000001', 2, 50), ('000001', 3, 100),
                                  ('000002', 1, 80), ('000002', 3, 120)]]))
    data.date_of = lambda day: f'day-{day}'
    rows, series, dates, _, _ = data.leader_top(['000001', '000002'], 3, lookback=3)
    assert [r[0] for r in rows] == ['000002', '000001']
    assert dates == ['day-1', 'day-2', 'day-3']
    assert np.isnan(series['000002'][1])
    assert series['000001'].tolist() == [1, 1, 2]


def test_leader_plot_has_fixed_inverted_rank_axis_across_pools():
    from matplotlib.figure import Figure
    from Guling.app.theme_pool.chart import LeaderChart
    from Guling.ui.theme import configure_matplotlib_fonts
    configure_matplotlib_fonts()
    chart = LeaderChart.__new__(LeaderChart)
    chart.fig = Figure()
    chart.ax = chart.fig.add_subplot(111)
    chart.canvas = SimpleNamespace(draw_idle=lambda: None)
    chart._markers, chart._tip = [], None
    chart._theme = lambda: {}
    for values in ([1, 2, 10], [3000, 1000, 500]):
        chart.plot([('测试', np.array(values), 'blue')], ['a', 'b', 'c'])
        assert chart.ax.get_ylim() == (10000, 1)
        assert chart.ax.get_yscale() == 'log'


@pytest.mark.parametrize('value,text,color', [(0.1, '+10.00%', 'DANGER'), (-0.05, '-5.00%', 'SUCCESS'),
                                             (0, '0.00%', 'MUTED'), (None, '—', 'MUTED'),
                                             (float('nan'), '—', 'MUTED')])
def test_daily_change_display_keeps_market_sign_and_missing_values(value, text, color):
    from Guling.ui.helpers import daily_change_display
    from Guling.ui.theme import CTkColors
    assert daily_change_display(value) == (text, getattr(CTkColors, color))
