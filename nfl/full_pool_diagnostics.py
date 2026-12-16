"""Read-only diagnostics of unadjusted frozen player-pool projections."""
import base64
import hashlib
import io
import math
from datetime import datetime, timezone
import pandas as pd


def evaluate_pool(row, standings, actuals, contest_id):
    from nfl.forward_testing import kickoff_from_salary
    from nfl.forward_scoring import name_key
    snap = row['snapshot']
    raw = base64.b64decode(snap['salary_csv_base64'], validate=True)
    kickoff = kickoff_from_salary(raw)
    if hashlib.sha256(raw).hexdigest() != row['slate_hash'] or pd.Timestamp(row['kickoff']) != pd.Timestamp(kickoff) or not pd.Timestamp(row['created_at']) < pd.Timestamp(kickoff) or datetime.now(timezone.utc) < kickoff:
        raise ValueError('Invalid frozen slate or timing.')
    if standings.empty or standings.EntryId.isna().any() or standings.EntryId.duplicated().any() or not pd.to_numeric(standings.TimeRemaining, errors='coerce').eq(0).all() or not pd.to_numeric(standings.Points, errors='coerce').map(math.isfinite).all():
        raise ValueError('Invalid or unfinished standings.')
    salary = pd.read_csv(io.BytesIO(raw), dtype={'ID': str})
    identities = {}
    for r in salary.to_dict('records'):
        identities.setdefault(name_key(r['Name'], r['Position']), set()).add((str(r['ID']), r['Position']))
    observed = {}
    for r in actuals.to_dict('records'):
        pos = str(r['Roster Position']).upper()
        k = name_key(r['Player'], pos)
        if k not in identities:
            raise ValueError('Player outside frozen slate: '+str(r['Player']))
        observed.setdefault(k, []).append((pos, pd.to_numeric(r['FPTS'], errors='coerce')))
    pool = pd.DataFrame(snap['pool'])
    if pool.empty or pool.dk_id.isna().any() or pool.dk_id.astype(str).duplicated().any():
        raise ValueError('Invalid frozen pool IDs.')
    selected = {str(p['dk_id']) for v in snap['variants'] for lineup in v['lineups'] for p in lineup}
    rows = []
    for p in pool.to_dict('records'):
        pos = p['position']; pid = str(p['dk_id']); k = name_key(p['player'], pos)
        vals = observed.get(k, [])
        ll = pd.to_numeric(p['ll_projection'], errors='coerce'); dk = pd.to_numeric(p['dk_avg_points'], errors='coerce')
        eligible = p.get('optimizer_eligible') is True and math.isfinite(ll) and ll > 0 and pos in {'QB','RB','WR','TE','DST'} and str(p.get('status','')).upper().strip() not in {'OUT','O','IR','D','DOUBTFUL'}
        if row['strategy']=='Cash' and pos in {'RB','WR','TE'}: eligible = eligible and p.get('cash_eligible') is True
        if pos=='QB': eligible = eligible and p.get('qb_starter_verified') is True
        allowed = {pos} | ({'FLEX'} if pos in {'RB','WR','TE'} else set())
        status = 'Matched'
        if identities.get(k) != {(pid,pos)}: status = 'Ambiguous identity'
        elif not vals: status = 'Missing result'
        elif any(a not in allowed or not math.isfinite(b) for a,b in vals) or len({b for a,b in vals}) != 1: status = 'Conflicting result'
        actual = float(vals[0][1]) if status=='Matched' else float('nan')
        rows.append(dict(run_id=row['id'],contest_id=str(contest_id),strategy=row['strategy'],dk_id=pid,player=p['player'],position=pos,team=p['team'],salary=p['salary'],pregame_status=p.get('status'),eligible=eligible,selection='Selected' if pid in selected else 'Unselected',match_status=status,ll_projection=ll,dk_avg_points=dk,actual=actual))
    detail = pd.DataFrame(rows)
    detail['salary_tier'] = pd.cut(pd.to_numeric(detail.salary),[-float('inf'),4000,6000,8000,float('inf')],right=False,labels=['Under $4k','$4k–5,999','$6k–7,999','$8k+'])
    detail['ll_error'] = detail.ll_projection-detail.actual
    detail['dk_error'] = detail.dk_avg_points-detail.actual
    detail['paired'] = detail.eligible & detail.match_status.eq('Matched') & detail.dk_avg_points.map(math.isfinite) & detail.ll_projection.map(math.isfinite)
    eligible = detail[detail.eligible]
    summaries=[]
    for dimension in ['overall','position','salary_tier','selection']:
        groups = [('All',eligible)] if dimension=='overall' else eligible.groupby(dimension,observed=True)
        for label,g in groups:
            paired=g[g.paired]; matched=g[g.match_status.eq('Matched')]
            summaries.append(dict(dimension=dimension,group=str(label),eligible=len(g),matched=len(matched),coverage_pct=100*len(matched)/len(g) if len(g) else 0,paired=len(paired),ll_bias=paired.ll_error.mean(),dk_bias=paired.dk_error.mean(),ll_mae=paired.ll_error.abs().mean(),dk_mae=paired.dk_error.abs().mean(),ll_rmse=(paired.ll_error.pow(2).mean())**.5,dk_rmse=(paired.dk_error.pow(2).mean())**.5))
    return pd.DataFrame(summaries),detail


def render_pool_diagnostics(row,uid,contest,confirmed):
    import streamlit as st
    from nfl.historical_contest_store import load_archived_contest
    st.markdown('### Full-Pool Projection Diagnostics — v3.2.7')
    st.caption('Frozen baseline LL projections, one observation per player. Paired LL/DK comparisons use identical matched eligible players. Missing results are never zero-filled; zero scores do not establish late scratches.')
    key=(str(uid),row['id'],contest)
    if st.button('Analyze frozen player pool',disabled=not(contest and confirmed),key='pool_diagnostics_run'):
        st.session_state.pop('pool_diagnostics_result',None)
        try:
            standings,players=load_archived_contest(contest)
            st.session_state['pool_diagnostics_result']=(key,evaluate_pool(row,standings,players,contest))
        except Exception as exc:
            st.error(f'Pool diagnostics failed: {exc}')
    saved=st.session_state.get('pool_diagnostics_result')
    if not confirmed or not saved or saved[0]!=key: return
    summary,detail=saved[1]
    overall=summary.iloc[0]; cols=st.columns(4)
    cols[0].metric('Frozen pool',len(detail)); cols[1].metric('Eligible',int(overall.eligible)); cols[2].metric('Matched eligible',int(overall.matched)); cols[3].metric('Coverage',f'{overall.coverage_pct:.1f}%')
    st.warning('Contest files only cover observed players. Missing actuals and late-scratch status require independent evidence. Eligibility reflects frozen role flags and basic optimizer filters, not lineup feasibility.')
    st.dataframe(summary,hide_index=True)
    matched=detail[detail.eligible & detail.match_status.eq('Matched')]
    for label,frame in [('Largest overprojections',matched.sort_values('ll_error',ascending=False).head(20)),('Largest underprojections',matched.sort_values('ll_error').head(20)),('Full pool audit',detail)]:
        with st.expander(label): st.dataframe(frame,hide_index=True)
    for label,frame in [('summary',summary),('players',detail)]:
        st.download_button('Download pool '+label+' CSV',frame.to_csv(index=False).encode('utf-8-sig'),f'pool_{row["id"]}_{contest}_{label}.csv','text/csv',key='pool_dl_'+label,on_click='ignore')
