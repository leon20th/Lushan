import os

import pandas as pd

from AshareData.utils.exchanges_utils import stock_utils as stocks


def test_local_names_fill_new_listings_and_beijing_without_changing_universe(tmp_path, monkeypatch):
    meta = tmp_path / 'meta.parquet'
    pd.DataFrame({'thscode': ['301583.SZ', '920092.BJ'],
                  'name': ['托伦斯', '汉鑫科技']}).to_parquet(meta)
    monkeypatch.setattr(stocks, '_local_name_sources', lambda: (str(meta),))
    universe = list(stocks.get_code_list())
    assert stocks.stock_code_to_name('301583') == '托伦斯'
    assert stocks.stock_code_to_name('SZ.301583') == '托伦斯'
    assert stocks.stock_code_to_name('301583.SZ') == '托伦斯'
    assert stocks.stock_code_to_name('920092') == '汉鑫科技'
    assert stocks.normalize_stock_code('920092') == 'bj.920092'
    assert stocks.stock_code_to_name('not-a-code') is None
    assert stocks.get_code_list() == universe


def test_metadata_refresh_and_missing_or_invalid_optional_source(tmp_path, monkeypatch):
    meta = tmp_path / 'meta.parquet'
    broken = tmp_path / 'broken.parquet'
    broken.write_text('incomplete')
    monkeypatch.setattr(stocks, '_local_name_sources', lambda: (str(meta), str(broken)))
    assert stocks.stock_code_to_name('301583') is None
    pd.DataFrame({'ts_code': ['301583.SZ'], 'name': ['旧名称']}).to_parquet(meta)
    assert stocks.stock_code_to_name('301583') == '旧名称'
    previous = meta.stat().st_mtime_ns
    pd.DataFrame({'ts_code': ['301583.SZ'], 'name': ['新名称']}).to_parquet(meta)
    os.utime(meta, ns=(previous + 1_000_000, previous + 1_000_000))
    assert stocks.stock_code_to_name('301583') == '新名称'
    meta.unlink()
    assert stocks.stock_code_to_name('301583') is None
    assert stocks.stock_code_to_name('600000')  # static metadata still works
