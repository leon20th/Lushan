from AshareData.datautils.dataloaders.feature_build.theme_wave_build.build_daily import build_pool

def run(events, channels=None, end=8):
    return build_pool(1,events,channels or {},{(d,'600001'):10 for d in range(end+1)},dict.fromkeys(range(end+1),100),0,end)

def test_quiet_days_are_dense_and_close_after_five():
    rows,pos,shares=run({0:{'600001'}})
    assert [r['tdi'] for r in rows]==list(range(6))
    assert rows[1]['w_ratio']==0 and rows[1]['w_pool']==1
    assert rows[5]['w_gap']==5 and rows[5]['w_age']==6
    assert len(pos)==6 and all(s['amt_share']==.1 for s in shares)

def test_limit_down_resets_gap_without_adding_members():
    rows,pos,_=run({0:{'600001'}},{5:{'600001':(1,0)}},end=10)
    assert len(rows)==11
    assert rows[5]['continuation']=='limit_down' and rows[5]['w_gap']==0
    assert rows[5]['w_ratio']==0 and rows[5]['w_pool']==1
    assert pos[5]['p_ld']==1

def test_new_wave_resets_members_and_transition_history():
    rows,pos,_=run({0:{'600001'},7:{'000002'}},end=8)
    assert rows[-1]['w_idx']==2 and rows[-1]['w_pool']==1
    assert {r['code'] for r in pos if r['tdi']==7}=={'000002'}
    assert sum(rows[-2][f'm{i}{j}'] for i in range(4) for j in range(4))==0

def test_daily_transitions_and_new_share_do_not_bridge_missing_rows():
    rows,_,_=run({0:{'600001'},2:{'600001'}},{0:{'600001':(0,1)}},end=2)
    assert rows[1]['m03']==1
    assert rows[2]['w_newshare']==0
    assert rows[1]['w_retain']==0

def test_prefix_is_causal():
    short=run({0:{'600001'}},end=3)[0]
    long=run({0:{'600001'},5:{'000002'}},end=8)[0]
    assert short==long[:4]

def test_missing_member_amount_is_unknown():
    _,_,shares=build_pool(1,{0:{'x'}},{},{},{0:100},0,0)
    assert shares[0]['amt_share'] is None
