"""Read-only full salary-pool replay, archive-average baseline (not production projections)."""
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import pandas as pd
import numpy as np


def archive_timing(path, pool):
    stamp = re.search(r'(\d{8}T\d{12}Z)_', path)
    if not stamp:
        raise ValueError('Archive filename has no recognized UTC timestamp.')
    imported = datetime.strptime(stamp[1], '%Y%m%dT%H%M%S%fZ').replace(tzinfo=timezone.utc)
    games = pool['game_info'].astype(str).str.extract(r'(\d{2}/\d{2}/\d{4}\s+\d{1,2}:\d{2}[AP]M)\s+ET\s*$')[0]
    if games.isna().any():
        raise ValueError('Cannot parse every kickoff; replay blocked.')
    lock = min(datetime.strptime(s, '%m/%d/%Y %I:%M%p').replace(tzinfo=ZoneInfo('America/New_York')).astimezone(timezone.utc) for s in games.unique())
    if imported >= lock:
        raise ValueError('Archive was imported at or after first kickoff; replay blocked.')
    return imported, lock


def prepare_pool(pool, approved_qbs):
    df = pool.copy()
    df['dk_id'] = df['dk_id'].astype(str)
    if df['dk_id'].duplicated().any() or df[['player','position','team']].duplicated().any():
        raise ValueError('Duplicate player identities in salary pool.')
    df['ll_projection'] = pd.to_numeric(df['dk_avg_points'], errors='coerce')
    df['salary'] = pd.to_numeric(df['salary'], errors='coerce')
    valid = np.isfinite(df['ll_projection']) & df['ll_projection'].gt(0) & np.isfinite(df['salary']) & df['salary'].gt(0)
    status_ok = ~df['status'].fillna('').str.upper().isin(['O','OUT','IR','D','DOUBTFUL','PUP','SUSP'])
    qb_ok = df['position'].ne('QB') | df['dk_id'].isin(set(map(str,approved_qbs)))
    df['reason'] = np.select([~valid,~status_ok,~qb_ok],['Missing/nonpositive archive average or salary','Excluded archived status','QB not manually approved'],default='Eligible')
    eligible = df[df['reason'].eq('Eligible')].copy()
    if eligible[eligible.position.eq('QB')].team.duplicated().any():
        raise ValueError('Approve at most one QB per team.')
    eligible['qb_starter_verified'] = eligible.position.eq('QB')
    eligible['cash_eligible'] = True
    eligible['optimizer_eligible'] = True
    for c in ['cash_projection','gpp_projection','cash_score','gpp_score']:
        eligible[c] = eligible['ll_projection']
    return eligible, df


def generate(pool, approved_qbs, size, overlap, min_salary, stack, dst_rb, optimizer=None, prepared=None, strategy="Hybrid"):
    if optimizer is None:
        from nfl.optimizer import optimize_lineup as optimizer
    eligible, audit = prepare_pool(pool, approved_qbs) if prepared is None else prepared
    lineups = []
    for _ in range(size):
        lineup = optimizer(eligible, strategy=strategy, min_salary=min_salary, require_qb_stack=stack, require_dst_rb=dst_rb, previous_lineups=lineups, max_overlap=overlap, te_flex_penalty=0)
        if lineup is None:
            break
        if len(lineup)!=9 or lineup.dk_id.nunique()!=9 or not min_salary<=lineup.salary.sum()<=50000:
            raise ValueError('Optimizer returned invalid roster.')
        if any(len(set(lineup.dk_id)&set(old.dk_id))>overlap for old in lineups):
            raise ValueError('Optimizer violated overlap constraint.')
        lineups.append(lineup)
    if not lineups:
        raise ValueError('No feasible lineup. Review QB approvals and constraints.')
    return pd.concat([x.assign(replay_lineup=i+1) for i,x in enumerate(lineups)],ignore_index=True), audit


def key(name, pos):
    n = ' '.join(str(name).lower().split())
    return re.sub(r'\s+dst$', '', n) if pos=='DST' else n


def score(lineups, standings, players):
    # Match only exact normalized names; ambiguous/missing results remain unknown.
    p = players.copy()
    p['key'] = [key(n, 'DST' if str(s).upper()=='DST' else '') for n,s in zip(p.Player,p['Roster Position'])]
    lookup = {}
    for k,g in p.groupby('key'):
        vals = pd.to_numeric(g.FPTS,errors='coerce')
        if vals.notna().all() and np.isfinite(vals).all() and vals.nunique()==1:
            lookup[k]=float(vals.iloc[0])
    result = lineups.copy()
    result['actual_fpts'] = [lookup.get(key(n,s),np.nan) for n,s in zip(result.player,result.position)]
    # Duplicate normalized names in the generated pool cannot be safely scored.
    scores = pd.to_numeric(standings.Points,errors='coerce').dropna()
    rows=[]
    for i,g in result.groupby('replay_lineup'):
        total = g.actual_fpts.sum() if g.actual_fpts.notna().all() else np.nan
        rows.append(dict(replay_lineup=i, salary=g.salary.sum(), projected=g.ll_projection.sum(), matched_players=g.actual_fpts.notna().sum(), actual=total, field_size=len(scores), hypothetical_rank=1+int((scores>total).sum()) if pd.notna(total) and len(scores) else np.nan, tied_field_entries=int((scores==total).sum()) if pd.notna(total) else np.nan))
    return result,pd.DataFrame(rows)


def render_pool_replay(pool, path):
    import streamlit as st
    from nfl.historical_contest_store import list_archived_contests, load_archived_contest
    st.markdown('### Full Player-Pool Replay — archive baseline')
    st.caption('Uses only archived DK average points and archived statuses. No current stats, actual scores or production role overrides enter lineup selection.')
    try:
        imported,lock=archive_timing(path,pool)
    except ValueError as exc:
        st.warning(str(exc)); return
    st.write(f'Archive import: {imported.isoformat()} | First kickoff: {lock.isoformat()}')
    st.warning('Import timestamp precedes kickoff; original publication time and historical starter status are not independently verified. DK averages are a baseline, not LineupLab projections.')
    qbs=pool[pool.position.eq('QB')].copy()
    labels={str(r.dk_id):f'{r.team} — {r.player} (${r.salary:,.0f}) [{r.status}]' for r in qbs.itertuples()}
    approved=st.multiselect('Manually approve historical starting QBs (one per team)',list(labels),format_func=lambda x:labels[x],key='pool_qbs_'+path)
    size=st.number_input('Portfolio size',1,5,2,key='pool_size')
    overlap=st.number_input('Maximum shared players',0,8,6,key='pool_overlap')
    floor=st.number_input('Minimum salary',0,50000,49000,step=100,key='pool_floor')
    stack=st.checkbox('Require QB stack',value=True,key='pool_stack')
    dst_rb=st.checkbox('Require RB/DST correlation',value=False,key='pool_dst_rb')
    mode=st.selectbox('Projection source',['Archived DK averages','Reconstructed LL (neutral environment)','DK averages — matched reconstruction pool'],key='pool_mode')
    strategy=st.selectbox('Optimizer strategy',['Hybrid','Cash','GPP'],key='pool_strategy')
    config=(path,tuple(sorted(approved)),size,overlap,floor,stack,dst_rb,mode,strategy)
    if st.button('Generate historical lineups',disabled=not approved,key='pool_generate'):
        st.session_state.pop('pool_replay_result',None)
        try:
            prepared=None
            if mode!='Archived DK averages':
                from nfl.historical_projection import reconstruct, load_stats
                match=re.search(r'/([0-9]{4})/week_([0-9]+)/',path)
                if not match: raise ValueError('Cannot determine season/week from archive path.')
                season,week=map(int,match.groups())
                if week<2: raise ValueError('Week 1 reconstruction not supported yet.')
                base,audit=prepare_pool(pool,approved)
                with st.spinner('Loading historical weekly stats and applying cutoff...'):
                    p,d=load_stats(season)
                    reconstructed,diagnostics,meta=reconstruct(base,season,week,p,d)
                if strategy=='Cash': reconstructed=reconstructed[reconstructed.cash_eligible].copy()
                keep=set(reconstructed.dk_id)
                audit.loc[audit.reason.eq('Eligible') & ~audit.dk_id.isin(keep),'reason']='Excluded from matched reconstruction pool'
                chosen=reconstructed if mode.startswith('Reconstructed') else base[base.dk_id.isin(keep)].copy()
                prepared=(chosen,audit)
                st.session_state['pool_reconstruction']=(config,diagnostics,meta)
            lineups,audit=generate(pool,approved,size,overlap,floor,stack,dst_rb,prepared=prepared,strategy=strategy)
            st.session_state['pool_replay_result']=(config,lineups,audit)
        except Exception as exc: st.error(str(exc))
    saved=st.session_state.get('pool_replay_result')
    if not saved or saved[0]!=config: return
    _,lineups,audit=saved
    st.write(f'Generated {lineups.replay_lineup.nunique()} of {size} requested lineups; {audit.reason.eq("Eligible").sum()} eligible players of {len(audit)} archived.')
    st.dataframe(lineups,hide_index=True)
    st.dataframe(audit.groupby('reason').size().rename('players').reset_index(),hide_index=True)
    def download(label,df,filename):
        st.download_button(label,df.to_csv(index=False).encode('utf-8-sig'),filename,'text/csv',key=filename,on_click='ignore')
    download('Download generated lineups',lineups,'nfl_pool_lineups.csv')
    download('Download pool audit',audit,'nfl_pool_audit.csv')
    reconstruction=st.session_state.get('pool_reconstruction')
    if reconstruction and reconstruction[0]==config:
        st.write(reconstruction[2])
        st.caption('Reconstruction uses prior regular-season weeks only; neutral odds, no production role priors. Matched control uses the same eligible IDs.')
        download('Download reconstruction audit',reconstruction[1],'nfl_pool_reconstruction.csv')
    st.markdown('#### Score against finalized contest (optional)')
    contest=st.selectbox('Same-slate contest ID',['']+[x.removesuffix('.csv') for x in list_archived_contests()],key='pool_contest')
    confirmed=st.checkbox('I verified this contest uses the exact same slate and player pool',key='pool_confirm_'+path+'_'+contest)
    if st.button('Score generated lineups',disabled=not(contest and confirmed),key='pool_score'):
        try:
            standings,players=load_archived_contest(contest)
            detail,summary=score(lineups,standings,players)
            st.session_state['pool_scores']=(config,contest,detail,summary)
        except Exception as exc: st.error(str(exc))
    scored=st.session_state.get('pool_scores')
    if confirmed and scored and scored[:2]==(config,contest):
        st.caption('Missing actuals are not zero. Hypothetical rank uses existing field scores; no payout estimate.')
        st.dataframe(scored[3],hide_index=True)
        download('Download actual scoring',scored[2],'nfl_pool_actuals.csv')
        download('Download contest benchmark',scored[3],'nfl_pool_benchmark.csv')
