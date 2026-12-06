"""Restricted observed-roster replay. No full-pool or pre-lock claims."""
import math
import pandas as pd

SCENARIOS = ('Control','TE calibration','WR calibration','Premium RB','Exposure protection','Combined')


def replay(players, entries, field='ll_projection', portfolio_size=1, te_factor=.85, wr_factor=.90, rb_factor=1.05, max_overlap=6):
    if field not in ('ll_projection','cash_projection','hybrid_projection','gpp_projection'):
        raise ValueError('Invalid projection field')
    if not 1 <= portfolio_size <= 5 or not 0 <= max_overlap <= 8:
        raise ValueError('Invalid portfolio settings')
    if not all(math.isfinite(x) and x > 0 for x in (te_factor,wr_factor,rb_factor)):
        raise ValueError('Invalid calibration factors')
    if players.empty or entries.empty:
        return pd.DataFrame(),pd.DataFrame(),pd.DataFrame()
    candidates={}; invalid=[]
    for (date,key),g in players.groupby(['date','lineup_key']):
        g=g.copy(); date=str(date)
        roster=' | '.join(sorted(f'{s} {n}' for s,n in zip(g.slot,g.player)))
        nums=g[[field,'actual','salary']].apply(pd.to_numeric,errors='coerce')
        if len(g)!=9 or g.player.nunique()!=9 or g.slot.value_counts().to_dict()!={'QB':1,'RB':2,'WR':3,'TE':1,'FLEX':1,'DST':1} or not nums.apply(lambda col: col.map(math.isfinite)).all().all() or nums.salary.sum()>50000 or nums.salary.le(0).any():
            invalid.append(dict(date=date,contest='',reason=f'Invalid scored roster: {key}')); continue
        if (date,roster) in candidates:
            candidates[(date,roster)]=None; continue
        candidates[(date,roster)]=(str(key),g,nums)
    results=[]; audit=invalid
    for (date,contest),e in entries.groupby(['date','contest']):
        date=str(date)
        pool=[]
        for r,x in e.groupby('roster'):
            c=candidates.get((date,r))
            if c is None: continue
            key,g,nums=c
            # Actuals are used only for eligibility and evaluation, never ranking.
            pts=pd.to_numeric(x.points,errors='coerce')
            if pts.isna().any() or (pts-nums.actual.sum()).abs().gt(.05).any(): continue
            pool.append((r,key,g,nums))
        if len(pool)<2:
            audit.append(dict(date=date,contest=contest,reason='Fewer than two eligible observed rosters',candidates=len(pool))); continue
        k=min(portfolio_size,len(pool))
        selections={}
        for scenario in SCENARIOS:
            ranked=[]
            for r,key,g,nums in pool:
                weights=pd.Series(1.,index=g.index)
                if scenario in ('TE calibration','Combined'): weights.loc[g.position.eq('TE')]=te_factor
                if scenario in ('WR calibration','Combined'): weights.loc[g.position.eq('WR')]=wr_factor
                if scenario in ('Premium RB','Combined'): weights.loc[g.position.eq('RB') & nums.salary.ge(8000)]=rb_factor
                ranked.append((float((nums[field]*weights).sum()),r,key,g,nums))
            ranked.sort(key=lambda z:(-z[0],z[1]))
            chosen=[]
            for obj,r,key,g,nums in ranked:
                names=set(zip(g.player,g.team))
                if scenario in ('Exposure protection','Combined') and any(len(names & old)>max_overlap for old in [v[-1] for v in chosen]): continue
                chosen.append((obj,r,key,g,nums,names))
                if len(chosen)==k: break
            selections[scenario]=chosen
        # Compare only contests where every scenario can fill the same portfolio.
        if any(len(v)!=k for v in selections.values()):
            audit.append(dict(date=date,contest=contest,reason='Overlap constraint cannot fill equal portfolio',candidates=len(pool))); continue
        for scenario,chosen in selections.items():
            for rank,(obj,r,key,g,nums,names) in enumerate(chosen,1):
                results.append(dict(date=date,contest=contest,scenario=scenario,rank=rank,lineup_key=key,roster=r,candidates=len(pool),portfolio_size=k,objective=obj,original_projection=nums[field].sum(),actual=nums.actual.sum(),salary=nums.salary.sum()))
    d=pd.DataFrame(results); a=pd.DataFrame(audit,columns=['date','contest','reason','candidates'])
    if d.empty: return d,pd.DataFrame(),a
    per=d.groupby(['date','contest','scenario']).agg(mean_actual=('actual','mean'),best_actual=('actual','max')).reset_index()
    control=per[per.scenario.eq('Control')][['date','contest','mean_actual','best_actual']].rename(columns={'mean_actual':'control_mean','best_actual':'control_best'})
    per=per.merge(control,on=['date','contest'],validate='many_to_one'); per['delta']=per.mean_actual-per.control_mean
    summary=per.groupby('scenario',sort=False).agg(contests=('contest','size'),mean_actual=('mean_actual','mean'),mean_best=('best_actual','mean'),mean_delta=('delta','mean'),improved=('delta',lambda x:int((x>1e-8).sum())),worse=('delta',lambda x:int((x< -1e-8).sum()))).reset_index()
    return d,summary.round(3),a


def run_replay(**kwargs):
    from nfl.historical_lineup_matcher import load_rows, reconcile
    from nfl.historical_scoring import score_history
    from nfl.historical_strategy import classify_entries
    history=load_rows('nfl_contest_history'); finals=load_rows('nfl_final_lineups')
    players,_,_=score_history(history,finals)
    entries=classify_entries(history,reconcile(history,finals,recover=False))
    return replay(players,entries,**kwargs)
