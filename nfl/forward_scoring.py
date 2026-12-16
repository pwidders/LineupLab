"""Read-only scoring of frozen forward runs against one finalized contest."""
import base64
import hashlib
import io
import math
import re
from datetime import datetime, timezone
from collections import Counter
import pandas as pd


def name_key(name, position):
    name = ' '.join(str(name).casefold().split())
    return re.sub(r'\s+dst$', '', name) if position == 'DST' else name


def evaluate_run(row, standings, players, contest_id):
    from nfl.forward_testing import kickoff_from_salary
    snap = row['snapshot']
    raw = base64.b64decode(snap['salary_csv_base64'], validate=True)
    kickoff = kickoff_from_salary(raw)
    if hashlib.sha256(raw).hexdigest() != row['slate_hash']:
        raise ValueError('Frozen salary hash mismatch.')
    stamp = pd.Timestamp(row['created_at'])
    if not stamp < pd.Timestamp(kickoff) or pd.Timestamp(row['kickoff']) != pd.Timestamp(kickoff):
        raise ValueError('Invalid pregame snapshot timing.')
    if datetime.now(timezone.utc) < kickoff:
        raise ValueError('Slate has not started.')
    salary = pd.read_csv(io.BytesIO(raw), dtype={'ID': str})
    identities = {}
    for r in salary.to_dict('records'):
        k = name_key(r['Name'], r['Position'])
        identities.setdefault(k, set()).add(str(r['ID']))
    scores = pd.to_numeric(standings['Points'], errors='coerce')
    remaining = pd.to_numeric(standings['TimeRemaining'], errors='coerce')
    if scores.empty or not scores.map(math.isfinite).all() or not remaining.eq(0).all() or standings.EntryId.isna().any() or standings.EntryId.duplicated().any():
        raise ValueError('Contest standings incomplete or not finalized.')
    # Reject names outside the frozen slate. A subset can still be the wrong slate;
    # explicit user confirmation is required by the UI.
    actuals = {}
    for r in players.to_dict('records'):
        pos = str(r['Roster Position']).upper()
        k = name_key(r['Player'], pos)
        if k not in identities:
            raise ValueError(f'Contest player absent from frozen salary slate: {r["Player"]}')
        actuals.setdefault(k, []).append((pos, pd.to_numeric(r['FPTS'], errors='coerce')))
    variants = snap['variants']
    if {v['name'] for v in variants} != {'Control','TE calibration','Uncapped comparison','TE uncapped'} or len(variants)!=4:
        raise ValueError('Expected four frozen experiments.')
    detail, totals = [], []
    context = dict(run_id=row['id'], contest_id=str(contest_id), slate_hash=row['slate_hash'], kickoff=row['kickoff'], strategy=row['strategy'])
    for v in variants:
        if len(v['lineups']) != 5:
            raise ValueError('Expected five lineups per experiment.')
        for n, lineup in enumerate(v['lineups'], 1):
            if len(lineup)!=9 or len({str(p['dk_id']) for p in lineup})!=9:
                raise ValueError('Invalid frozen roster.')
            rows=[]
            for p in lineup:
                k=name_key(p['player'],p['position'])
                vals=actuals.get(k, [])
                allowed={p['position']} | ({'FLEX'} if p['position'] in {'RB','WR','TE'} else set())
                status='Matched'
                if identities.get(k)!= {str(p['dk_id'])}: status='Ambiguous salary identity'
                elif not vals: status='Missing result'
                elif any(pos not in allowed or not math.isfinite(f) for pos,f in vals) or len({f for _,f in vals})!=1: status='Conflicting result'
                actual=float(vals[0][1]) if status=='Matched' else float('nan')
                projected=float(p['ll_projection'])
                rows.append(dict(p, **context, experiment=v['name'], lineup_number=n, actual_fpts=actual, match_status=status, ll_error=projected-actual))
            detail.extend(rows)
            matched=sum(r['match_status']=='Matched' for r in rows)
            total=round(sum(r['actual_fpts'] for r in rows),2) if matched==9 else float('nan')
            rank=1+int((scores.round(2)>total).sum()) if matched==9 else float('nan')
            pct=100*rank/(len(scores)+1)
            totals.append(dict(**context, experiment=v['name'], lineup_number=n, matched_players=matched, projected_ll=sum(r['ll_projection'] for r in rows), actual=total, hypothetical_rank=rank, field_size=len(scores), tied_field_entries=int((scores.round(2)==total).sum()) if matched==9 else float('nan'), rank_pct=pct))
    detail=pd.DataFrame(detail); totals=pd.DataFrame(totals)
    complete=totals.actual.notna().all()
    summary=[]
    for v in variants:
        g=totals[totals.experiment.eq(v['name'])]
        summary.append(dict(**context, experiment=v['name'], scored=int(g.actual.notna().sum()), requested=5, mean_actual=g.actual.mean() if complete else None, best_actual=g.actual.max() if complete else None, top20=int(g.rank_pct.le(20).sum()) if complete else None, top40=int(g.rank_pct.le(40).sum()) if complete else None, best_rank=g.hypothetical_rank.min() if complete else None))
    summary=pd.DataFrame(summary)
    summary['delta_vs_control']=summary.mean_actual.astype(float)-float(summary.loc[summary.experiment.eq('Control'),'mean_actual'].astype(float).iloc[0])
    exposure=detail.groupby(['experiment','dk_id','player','position','team'],dropna=False).agg(lineups=('lineup_number','nunique'),actual_fpts=('actual_fpts','first'),match_status=('match_status','first')).reset_index()
    exposure['exposure_pct']=20*exposure.lineups
    accuracy=detail[detail.match_status.eq('Matched')].assign(abs_error=lambda d:d.ll_error.abs()).groupby(['experiment','position']).agg(selections=('ll_error','size'),bias=('ll_error','mean'),mae=('abs_error','mean')).reset_index()
    return summary, totals, detail, exposure, accuracy


def render_forward_scoring(row, uid):
    import streamlit as st
    from nfl.historical_contest_store import list_archived_contests, load_archived_contest
    st.markdown('### Forward Testing Results & Scoring — v3.2.4')
    st.caption('Read-only scoring of saved paper runs. No optimizer rerun or payout simulation.')
    if datetime.now(timezone.utc) < pd.Timestamp(row['kickoff']):
        st.info('Pregame snapshot saved. Scoring opens after kickoff and requires finalized contest results.')
        return
    ids=['']+[x.removesuffix('.csv') for x in list_archived_contests()]
    contest=st.selectbox('Forward same-slate contest ID',ids,key='forward_score_contest_'+row['id'])
    confirmed=st.checkbox('I verified this finalized contest uses the exact same slate and player pool.',key='forward_score_confirm_'+row['id']+'_'+contest)
    key=(str(uid),row['id'],contest)
    if st.button('Score frozen paper portfolios',disabled=not(contest and confirmed),key='forward_score_button'):
        st.session_state.pop('forward_scored',None)
        try:
            with st.spinner('Matching frozen selections to actual results...'):
                standings,players=load_archived_contest(contest)
                st.session_state['forward_scored']=(key,evaluate_run(row,standings,players,contest))
        except Exception as exc:
            st.error(f'Forward scoring failed: {exc}')
    from nfl.full_pool_diagnostics import render_pool_diagnostics
    render_pool_diagnostics(row, uid, contest, confirmed)
    saved=st.session_state.get('forward_scored')
    if not confirmed or not saved or saved[0]!=key: return
    summary,totals,detail,exposure,accuracy=saved[1]
    st.metric('Complete lineups',f'{totals.actual.notna().sum()}/20')
    if not totals.actual.notna().all(): st.warning('Incomplete coverage: portfolio comparisons withheld. Try a larger same-slate contest.')
    st.caption('Rank inserts one hypothetical entry into the existing field; ties share best rank. Top 20%/40% are rank benchmarks, not cash rates. Accuracy uses adjusted LL projections and lineup-weighted matched selections.')
    for label,frame in [('summary',summary),('lineup scores',totals),('player actuals',detail),('exposures',exposure),('accuracy',accuracy)]:
        with st.expander(label.title(),expanded=label=='summary'):
            st.dataframe(frame,hide_index=True)
            st.download_button('Download '+label+' CSV',frame.to_csv(index=False).encode('utf-8-sig'),f'forward_{row["id"]}_{contest}_{label.replace(" ","_")}.csv','text/csv',key='forward_score_dl_'+label,on_click='ignore')
