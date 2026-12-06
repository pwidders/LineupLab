"""Descriptive saved-projection audit; not a validated pre-lock backtest."""
from collections import defaultdict
import pandas as pd
from nfl.historical_lineup_matcher import load_rows, roster, signature, projection_signature, number, name

FIELDS = ('ll_projection', 'cash_projection', 'hybrid_projection', 'gpp_projection')

def score_history(history, finals):
    by_date = defaultdict(list)
    for f in finals:
        by_date[(f.get('user_id'), str(f.get('slate_date')))].append(f)
    groups = defaultdict(list)
    excluded = []
    for h in history:
        scope = (h.get('user_id'), str(h.get('slate_date')))
        actual = roster(h.get('player_results'))
        def skip(reason):
            excluded.append({'date':scope[1], 'entry_id':h.get('entry_id'), 'reason':reason})
        if not actual:
            skip('Missing complete logged player results'); continue
        candidates = [f for f in by_date[scope] if h.get('lineup_id') and f.get('lineup_id') == h.get('lineup_id')]
        if not candidates:
            candidates = [f for f in by_date[scope] if roster(f.get('lineup_data')) == actual]
        if not candidates:
            skip('No saved projection'); continue
        sigs = [signature(f.get('lineup_data')) for f in candidates]
        projs = [projection_signature(f) for f in candidates]
        if None in sigs or len(set(sigs)) != 1 or any(roster(f['lineup_data']) != actual for f in candidates):
            skip('Roster conflict'); continue
        if None in projs or len(set(projs)) != 1:
            skip('Missing or conflicting projections'); continue
        saved = candidates[0]['lineup_data']
        actual_map = {(str(p['slot']).upper(),name(p['player'],str(p['slot']).upper())):p for p in h['player_results']}
        rows = []
        for p in saved:
            slot = str(p['slot']).upper(); key = (slot,name(p['player'],slot)); a = actual_map[key]
            pts = number(a.get('fpts')); salary = number(p.get('salary'))
            if pts is None or salary is None or salary != number(a.get('salary')) or str(p.get('team','')).strip().upper() != str(a.get('team','')).strip().upper():
                break
            pos = str(p.get('position') or slot).upper()
            if pos not in ('QB','RB','WR','TE','DST') or (slot != 'FLEX' and pos != slot) or (slot == 'FLEX' and pos not in ('RB','WR','TE')):
                break
            rows.append({'date':scope[1], 'player':key[1], 'team':str(p['team']).upper(), 'position':pos,'slot':slot,'salary':salary,'actual':pts, **{k:number(p.get(k)) for k in FIELDS}})
        total = number(h.get('points'))
        if len(rows)!=9 or total is None or abs(sum(r['actual'] for r in rows)-total)>0.05:
            skip('Player data or total score mismatch'); continue
        groups[(scope,actual)].append((rows,h,candidates))
    players=[]; lineups=[]
    for (scope,actual), records in groups.items():
        def fingerprint(rows):
            return tuple(sorted(tuple(r[k] for k in ('slot','player','team','position','salary','actual',*FIELDS)) for r in rows))
        if len({fingerprint(r[0]) for r in records})!=1:
            for _,h,_ in records: excluded.append({'date':scope[1],'entry_id':h.get('entry_id'),'reason':'Conflicting observations across entries'})
            continue
        rows,h,_ = records[0]
        # No arbitrary projection version selection: all candidate projection values agree.
        lineup_key = str(h.get('lineup_id') or '') + ':' + scope[1]
        strategies = {str(x[1].get('strategy') or 'Unknown') for x in records}
        strategy = next(iter(strategies)) if len(strategies)==1 else 'Mixed labels'
        for r in rows: players.append(dict(r,lineup_key=lineup_key))
        lineups.append({'date':scope[1],'lineup_key':lineup_key,'entries':len(records),'logged_strategy':strategy,'actual':sum(r['actual'] for r in rows),'salary':sum(r['salary'] for r in rows),**{k:sum(r[k] for r in rows) if all(r[k] is not None for r in rows) else None for k in FIELDS},'pregame_verified':False})
    return pd.DataFrame(players),pd.DataFrame(lineups),pd.DataFrame(excluded,columns=['date','entry_id','reason'])

def summarize(df, field, group=None):
    if df.empty: return pd.DataFrame()
    d=df.dropna(subset=[field,'actual']).copy()
    if d.empty: return pd.DataFrame()
    d['error']=d[field]-d['actual']; d['absolute_error']=d.error.abs(); d['squared_error']=d.error**2
    if group is None: d['group']='All'; group='group'
    out=d.groupby(group,dropna=False).agg(observations=('actual','size'),projected=(field,'mean'),actual=('actual','mean'),bias=('error','mean'),mae=('absolute_error','mean'),rmse=('squared_error','mean')).reset_index()
    out['rmse']=out.rmse**0.5
    return out.round(2)

def run_scoring():
    return score_history(load_rows('nfl_contest_history'),load_rows('nfl_final_lineups'))
