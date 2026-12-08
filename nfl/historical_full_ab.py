"""Single-slate matched-pool experiments. No outcome data enters generation."""
import math
import re
from collections import Counter
import pandas as pd
import numpy as np
from nfl.historical_pool_replay import prepare_pool, generate, score, archive_timing


def experiments(te=.85, wr=.90, rb=1.05, exposure=60):
    return [('DK control',1,1,1,100),('LL control',1,1,1,100),
            ('TE calibration',te,1,1,100),('WR calibration',1,wr,1,100),
            ('Premium RB',1,1,rb,100),('Exposure cap',1,1,1,exposure),
            ('Combined',te,wr,rb,exposure)]


def run_experiments(pool, approved, base, reconstructed, audit, strategies, size, overlap, floor, stack, dst_rb, te=.85, wr=.90, rb=1.05, exposure=60, optimizer=None):
    if optimizer is None:
        from nfl.optimizer import optimize_lineup as optimizer
    results=[]; logs=[]; pools=[]
    for strategy in strategies:
        rec=reconstructed.copy()
        if strategy=='Cash': rec=rec[rec.cash_eligible].copy()
        ids=set(rec.dk_id.astype(str))
        dk=base[base.dk_id.astype(str).isin(ids)].copy()
        if set(dk.dk_id.astype(str))!=ids: raise ValueError('Matched pool identity mismatch.')
        pools.append(rec[['dk_id','player','position','team','salary']].assign(strategy=strategy))
        for label,t,w,r,e in experiments(te,wr,rb,exposure):
            candidate=(dk if label=='DK control' else rec).copy()
            multiplier=np.select([candidate.position.eq('TE'),candidate.position.eq('WR'),candidate.position.eq('RB') & candidate.salary.ge(8000)],[t,w,r],default=1.)
            # Adjust objective projections only; retain unadjusted LL for score diagnostics.
            for col in ['cash_projection','gpp_projection']: candidate[col]=candidate[col]*multiplier
            cap=math.floor(size*e/100)
            if cap<1: raise ValueError('Exposure cap allows no appearances at this portfolio size.')
            def limited(players, **kwargs):
                counts=Counter(str(i) for lineup in kwargs.get('previous_lineups',[]) for i in lineup.dk_id)
                blocked={i for i,n in counts.items() if n>=cap}
                return optimizer(players,excluded_dk_ids=blocked,**kwargs)
            try:
                lineups,_=generate(pool,approved,size,overlap,floor,stack,dst_rb,optimizer=limited,prepared=(candidate,audit),strategy=strategy)
                count=lineups.replay_lineup.nunique()
                if lineups.dk_id.astype(str).value_counts().max()>cap: raise ValueError('Exposure constraint violated.')
                lineups=lineups.assign(strategy=strategy,experiment=label,exposure_cap_count=cap)
                results.append(lineups)
                logs.append(dict(strategy=strategy,experiment=label,requested=size,generated=count,eligible=len(ids),cap_count=cap,status='Complete' if count==size else 'Incomplete'))
            except Exception as exc:
                logs.append(dict(strategy=strategy,experiment=label,requested=size,generated=0,eligible=len(ids),cap_count=cap,status=str(exc)))
    return (pd.concat(results,ignore_index=True) if results else pd.DataFrame(),pd.DataFrame(logs),pd.concat(pools,ignore_index=True))


def evaluate(lineups, logs, standings, players):
    summaries=[]; details=[]; benchmarks=[]
    for row in logs.to_dict('records'):
        s=row['strategy']; e=row['experiment']; g=lineups[(lineups.strategy==s)&(lineups.experiment==e)] if not lineups.empty else lineups
        row.update(scored=0,mean_actual=np.nan,best_actual=np.nan,best_rank=np.nan,max_exposure_pct=np.nan)
        if not g.empty:
            d,b=score(g,standings,players)
            details.append(d); benchmarks.append(b.assign(strategy=s,experiment=e))
            row['scored']=int(b.actual.notna().sum())
            row['max_exposure_pct']=100*g.dk_id.value_counts().max()/row['generated']
            if row['generated']==row['requested']==row['scored']:
                row.update(mean_actual=b.actual.mean(),best_actual=b.actual.max(),best_rank=b.hypothetical_rank.min())
        summaries.append(row)
    summary=pd.DataFrame(summaries)
    for s in summary.strategy.unique():
        mask=summary.strategy.eq(s); control=summary.loc[mask & summary.experiment.eq('LL control'),'mean_actual'].iloc[0]
        summary.loc[mask,'delta_vs_ll']=summary.loc[mask,'mean_actual']-control
    return summary,pd.concat(details,ignore_index=True) if details else pd.DataFrame(),pd.concat(benchmarks,ignore_index=True) if benchmarks else pd.DataFrame()


def render_full_ab(pool,path,approved):
    import streamlit as st
    from nfl.historical_projection import reconstruct,load_stats
    from nfl.historical_contest_store import list_archived_contests,load_archived_contest
    st.markdown('### Full-Pool Algorithm A/B Testing — single slate')
    st.caption('Uses the QB approvals above. Same eligible IDs within each strategy; Cash may have a smaller pool. Generation is separate from actual scoring. Exploratory, not a holdout or payout simulation.')
    strategies=st.multiselect('A/B strategies',['Hybrid','Cash','GPP'],default=['Hybrid'],key='fullab_strategies')
    size=st.number_input('A/B portfolio size',2,5,5,key='fullab_size')
    overlap=st.number_input('A/B maximum overlap',0,8,6,key='fullab_overlap')
    floor=st.number_input('A/B minimum salary',0,50000,49000,step=100,key='fullab_floor')
    stack=st.checkbox('A/B require QB stack',True,key='fullab_stack')
    dst=st.checkbox('A/B require RB/DST correlation',False,key='fullab_dst')
    te=st.number_input('A/B TE multiplier',.5,1.5,.85,step=.05,key='fullab_te')
    wr=st.number_input('A/B WR multiplier',.5,1.5,.90,step=.05,key='fullab_wr')
    rb=st.number_input('A/B premium RB multiplier ($8k+)',.5,1.5,1.05,step=.05,key='fullab_rb')
    exposure=st.number_input('A/B maximum individual exposure (%)',50,100,60,step=5,key='fullab_exp')
    st.caption(f'Exposure experiments allow at most {math.floor(size*exposure/100)} appearances per player. Sequential optimizer; incomplete portfolios are not ranked.')
    config=(path,tuple(sorted(approved)),tuple(strategies),size,overlap,floor,stack,dst,te,wr,rb,exposure)
    if st.button('Generate A/B portfolios',disabled=not approved or not strategies,key='fullab_run'):
        st.session_state.pop('fullab_result',None); st.session_state.pop('fullab_scores',None)
        try:
            archive_timing(path,pool)
            m=re.search(r'/([0-9]{4})/week_([0-9]+)/',path)
            if not m: raise ValueError('Cannot determine archive season/week.')
            season,week=map(int,m.groups())
            if week<2: raise ValueError('Week 1 unsupported.')
            base,audit=prepare_pool(pool,approved)
            with st.spinner('Reconstructing historical projections and generating portfolios...'):
                p,d=load_stats(season); rec,diag,meta=reconstruct(base,season,week,p,d)
                lineups,logs,pools=run_experiments(pool,approved,base,rec,audit,strategies,size,overlap,floor,stack,dst,te,wr,rb,exposure)
            st.session_state['fullab_result']=(config,lineups,logs,pools,meta)
        except Exception as exc: st.error(str(exc))
    saved=st.session_state.get('fullab_result')
    if not saved or saved[0]!=config: return
    _,lineups,logs,pools,meta=saved
    st.write(meta); st.dataframe(logs,hide_index=True)
    def dl(label,df,name): st.download_button(label,df.to_csv(index=False).encode('utf-8-sig'),name,'text/csv',key=name,on_click='ignore')
    dl('Download A/B lineups',lineups,'nfl_full_ab_lineups.csv'); dl('Download A/B generation audit',logs,'nfl_full_ab_generation.csv'); dl('Download A/B matched pools',pools,'nfl_full_ab_pools.csv')
    contest=st.selectbox('A/B same-slate contest ID',['']+[x.removesuffix('.csv') for x in list_archived_contests()],key='fullab_contest')
    confirmed=st.checkbox('I verified this A/B contest uses the exact same slate and player pool',key='fullab_confirm_'+path+'_'+contest)
    if st.button('Score A/B portfolios',disabled=not(contest and confirmed) or lineups.empty,key='fullab_score'):
        st.session_state.pop('fullab_scores',None)
        try:
            standings,players=load_archived_contest(contest)
            st.session_state['fullab_scores']=(config,contest,*evaluate(lineups,logs,standings,players))
        except Exception as exc: st.error(str(exc))
    scored=st.session_state.get('fullab_scores')
    if confirmed and scored and scored[:2]==(config,contest):
        st.dataframe(scored[2],hide_index=True)
        dl('Download A/B summary',scored[2],'nfl_full_ab_summary.csv'); dl('Download A/B actuals',scored[3],'nfl_full_ab_actuals.csv'); dl('Download A/B benchmarks',scored[4],'nfl_full_ab_benchmarks.csv')
