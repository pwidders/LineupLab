"""Read-only descriptive performance and selected-player diagnostics."""
from collections import defaultdict
import pandas as pd
from nfl.historical_lineup_matcher import load_rows, reconcile, number, entry_key
from nfl.historical_scoring import score_history, summarize, FIELDS


def classify_entries(history, reconciliation):
    # Reconciliation preserves input order; verify identifiers before joining.
    if len(history) != len(reconciliation):
        raise ValueError('Reconciliation row count differs from history')
    rows = []
    for h, r in zip(history, reconciliation.to_dict('records') if isinstance(reconciliation,pd.DataFrame) else reconciliation):
        if entry_key(h.get('entry_id')) != entry_key(r.get('entry_id')) or str(h.get('slate_date')) != str(r.get('date')):
            raise ValueError('Reconciliation order differs from history')
        fee, win = number(h.get('entry_fee')), number(h.get('winnings'))
        valid = fee is not None and fee > 0 and win is not None and win >= 0
        label = str(h.get('strategy') or '').strip().lower()
        label = {'cash':'Cash','hybrid':'Hybrid','gpp':'GPP'}.get(label,'Unknown')
        rows.append(dict(date=str(h.get('slate_date')), contest=str(h.get('source_file') or ''), entry_id=entry_key(h.get('entry_id')), contest_type=str(h.get('contest_type') or 'Unknown'), logged_strategy=label, strategy=label, classification='Logged label' if label!='Unknown' else 'Missing label', roster=r.get('actual_roster') or '', roster_source=r.get('actual_source'), fee=fee, winnings=win, financial_valid=valid, points=number(h.get('points'))))
    d=pd.DataFrame(rows)
    if d.empty: return d
    # Never double-count duplicate contest entries; flag every duplicate.
    duplicate=d.duplicated(['contest','entry_id'],keep=False) & d.entry_id.ne('')
    d.loc[duplicate,'financial_valid']=False
    d['financial_issue']=''
    d.loc[~d.financial_valid,'financial_issue']='Missing/invalid fee or winnings, or duplicate entry'
    for _, g in d[d.roster.ne('') & d.roster.notna()].groupby(['date','roster']):
        types=g.contest_type.str.lower()
        if types.str.contains('gpp',regex=False).any() and types.str.contains('double-up',regex=False).any():
            d.loc[g.index,'strategy']='Hybrid'
            d.loc[g.index,'classification']='Shared GPP / Double-Up roster on date'
    d['week_ending']=pd.to_datetime(d.date,errors='coerce').dt.to_period('W-MON').dt.end_time.dt.strftime('%Y-%m-%d')
    return d


def performance(d, groups):
    if d.empty: return pd.DataFrame()
    out=[]
    for key,g in d.groupby(groups,dropna=False):
        key=key if isinstance(key,tuple) else (key,)
        v=g[g.financial_valid]; fees=v.fee.sum(); wins=v.winnings.sum()
        out.append(dict(zip(groups,key)) | dict(entries=len(g),financial_entries=len(v),excluded=len(g)-len(v),fees=fees,winnings=wins,profit=wins-fees if len(v) else None,roi_pct=100*(wins-fees)/fees if fees else None,cash_rate_pct=100*v.winnings.gt(0).mean() if len(v) else None))
    return pd.DataFrame(out).round(2)


def player_diagnostics(players, field):
    if players.empty: return pd.DataFrame(),pd.DataFrame(),pd.DataFrame(),pd.DataFrame()
    p=players.copy(); keys=['date','player','team','position']
    p['salary_band']=pd.cut(p.salary,[0,3999,5999,7999,float('inf')],labels=['Under $4k','$4k–$5,999','$6k–$7,999','$8k+'])
    p["salary_band"]=p["salary_band"].astype("string")
    cross=summarize(p,field,['position','salary_band'])
    cross=cross[cross.observations.gt(0)] if not cross.empty else cross
    unique=[]; conflicts=[]
    for key,g in p.groupby(keys,dropna=False):
        vals=g[[field,'actual']].drop_duplicates()
        if len(vals)!=1 or vals.isna().any().any():
            conflicts.append(dict(zip(keys,key)) | {'reason':'Missing or conflicting projection/actual'}); continue
        unique.append(g.iloc[0].to_dict())
    u=pd.DataFrame(unique)
    accuracy=summarize(u,field,'position') if not u.empty else pd.DataFrame()
    # Exposure is within the scored lineup sample, not contest ownership.
    exposure=[]
    for date,g in p.groupby('date'):
        denominator=g.lineup_key.nunique()
        for (player,team,pos),x in g.groupby(['player','team','position']):
            exposure.append(dict(date=date,player=player,team=team,position=pos,lineups=x.lineup_key.nunique(),sample_lineups=denominator,exposure_pct=100*x.lineup_key.nunique()/denominator,projected=x[field].mean(),actual=x.actual.mean(),bias=(x[field]-x.actual).mean()))
    return cross,accuracy,pd.DataFrame(exposure).round(2),pd.DataFrame(conflicts)


def run_strategy():
    history=load_rows('nfl_contest_history'); finals=load_rows('nfl_final_lineups')
    rec=reconcile(history,finals,recover=True)
    return classify_entries(history,rec),score_history(history,finals)[0]
