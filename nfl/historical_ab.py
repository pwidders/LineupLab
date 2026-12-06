"""Chronological observed-roster parameter screening; not full optimizer replay."""
from itertools import product
import numpy as np
import pandas as pd

FIELDS=('ll_projection','cash_projection','hybrid_projection','gpp_projection')

def grid_test(players, entries, fields=(FIELDS[0],), tes=(.75,.85,.95,1.), wrs=(.85,.9,.95,1.), rbs=(1.,1.05,1.1), overlaps=(4,5,6,7), size=2, train_fraction=.6, metric='mean'):
    if not 1<=size<=5 or not .3<=train_fraction<=.8 or metric not in ('mean','best') or not fields or not set(fields)<=set(FIELDS): raise ValueError('Invalid settings')
    configs=list(product(fields,tes,wrs,rbs,overlaps if size>1 else (9,)))
    if not configs or len(configs)>1000 or any(not np.isfinite(x) or x<=0 for _,t,w,r,_ in configs for x in (t,w,r)) or any(not 0<=o<=9 for *_,o in configs): raise ValueError('Invalid or oversized grid')
    # Common candidate universe across all requested objectives.
    candidates={}
    for (date,key),g in players.groupby(['date','lineup_key']):
        n=g[list(fields)+['actual','salary']].apply(pd.to_numeric,errors='coerce')
        if len(g)!=9 or g.player.nunique()!=9 or g.slot.value_counts().to_dict()!={'QB':1,'RB':2,'WR':3,'TE':1,'FLEX':1,'DST':1} or not np.isfinite(n.to_numpy()).all() or n.salary.le(0).any() or n.salary.sum()>50000: continue
        roster=' | '.join(sorted(f'{s} {p}' for s,p in zip(g.slot,g.player)))
        k=(str(date),roster)
        if k in candidates: candidates[k]=None; continue
        sums={}
        for f in fields:
            v=n[f]; te=v[g.position.eq('TE')].sum(); wr=v[g.position.eq('WR')].sum(); rb=v[g.position.eq('RB') & n.salary.ge(8000)].sum()
            sums[f]=(v.sum(),te,wr,rb)
        candidates[k]=(roster,str(key),set(zip(g.player,g.team)),float(n.actual.sum()),sums)
    pools={}; audit=[]
    for (date,contest),e in entries.groupby(['date','contest']):
        pool=[]; k=(str(date),str(contest))
        for roster,x in e.groupby('roster'):
            c=candidates.get((k[0],roster)); pts=pd.to_numeric(x.points,errors='coerce')
            if c is not None and np.isfinite(pts).all() and (pts-c[3]).abs().le(.05).all(): pool.append(c)
        if len(pool)<max(2,size): audit.append(dict(date=k[0],contest=k[1],reason='Insufficient eligible rosters',candidates=len(pool))); continue
        pools[k]=pool
    dates=sorted({k[0] for k in pools}); cut=max(1,min(len(dates)-1,int(len(dates)*train_fraction)))
    if len(dates)<2: return pd.DataFrame(),pd.DataFrame(),pd.DataFrame(audit)
    training=set(dates[:cut]); validation=set(dates[cut:])
    def choose(pool,cfg):
        f,t,w,r,o=cfg
        def score(c):
            a,b,d,e=c[4][f]; return a+(t-1)*b+(w-1)*d+(r-1)*e
        chosen=[]
        for c in sorted(pool,key=lambda c:(-score(c),c[0])):
            if all(len(c[2]&old[2])<=o for old in chosen): chosen.append(c)
            if len(chosen)==size: break
        return chosen
    control=(fields[0],1.,1.,1.,9)
    def evaluate(cfg,dateset):
        rows=[]
        for (date,contest),pool in pools.items():
            if date not in dateset: continue
            base=choose(pool,control); selected=choose(pool,cfg)
            a=[c[3] for c in selected]; b=[c[3] for c in base]
            full=len(a)==size
            rows.append(dict(date=date,contest=contest,filled=full,selected=len(a),mean_actual=np.mean(a) if full else np.nan,best_actual=max(a) if full else np.nan,mean_delta=np.mean(a)-np.mean(b) if full else np.nan,best_delta=max(a)-max(b) if full else np.nan,rosters='; '.join(c[1] for c in selected)))
        return pd.DataFrame(rows)
    def stats(d):
        # Date-balanced, and incomplete configurations cannot win.
        full=bool(d.filled.all()); daily=d.groupby('date')[['mean_delta','best_delta']].mean()
        return dict(contests=len(d),dates=d.date.nunique(),filled=int(d.filled.sum()),mean_delta=daily.mean_delta.mean() if full else np.nan,best_delta=daily.best_delta.mean() if full else np.nan)
    rows=[]; configs=list(dict.fromkeys([control]+configs))
    for i,cfg in enumerate(configs):
        s=stats(evaluate(cfg,training)); rows.append(dict(config_id=i,objective=cfg[0],te=cfg[1],wr=cfg[2],rb=cfg[3],overlap=cfg[4],**s))
    board=pd.DataFrame(rows); col=metric+'_delta'; board=board.sort_values([col,'config_id'],ascending=[False,True],na_position='last'); winner=int(board.iloc[0].config_id)
    board['selected_for_validation']=board.config_id.eq(winner)
    detail=[]
    for i in dict.fromkeys([0,winner]):
        for phase,ds in [('training',training),('validation',validation)]:
            d=evaluate(configs[i],ds); d['phase']=phase; d['config_id']=i; detail.append(d)
    return board,pd.concat(detail,ignore_index=True),pd.DataFrame(audit,columns=['date','contest','reason','candidates'])

def run_ab(**kwargs):
    from nfl.historical_lineup_matcher import load_rows,reconcile
    from nfl.historical_scoring import score_history
    from nfl.historical_strategy import classify_entries
    h=load_rows('nfl_contest_history'); f=load_rows('nfl_final_lineups')
    p,_,_=score_history(h,f)
    return grid_test(p,classify_entries(h,reconcile(h,f,recover=False)),**kwargs)
