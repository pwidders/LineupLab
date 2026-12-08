"""Week-cutoff reconstruction; no live odds, depth charts or actuals."""
import numpy as np
import pandas as pd


def cutoff(df, season, week):
    required={'season','week','season_type'}
    if not required.issubset(df):
        raise ValueError(f'Missing time fields: {required-set(df)}')
    s=pd.to_numeric(df.season,errors='coerce'); w=pd.to_numeric(df.week,errors='coerce')
    return df.loc[df.season_type.astype(str).str.upper().eq('REG') & w.between(1,18) & ((s.eq(season-1)) | (s.eq(season)&w.lt(week)))].assign(season=s,week=w).copy()


def reconstruct(eligible, season, week, player_stats, team_stats):
    from nfl.projections import build_recent_player_baselines, weighted_recent_average, add_ll_projections, add_optimizer_scores, add_strategy_projections
    from nfl.data_loader import normalize_player_name
    from nfl.role_adjustments import add_workload_confidence
    p=cutoff(player_stats,season,week)
    p=p[p.position.isin(['QB','RB','WR','TE'])].copy()
    if not p.season.eq(season).any():
        raise ValueError('No current-season pre-week player data; reconstruction blocked.')
    cols=['attempts','completions','carries','targets','receptions','passing_yards','passing_tds','passing_interceptions','rushing_yards','rushing_tds','receiving_yards','receiving_tds']
    if not set(cols).issubset(p): raise ValueError(f'Missing player stats: {set(cols)-set(p)}')
    keys=['player_display_name','position','season','week']
    p=p.drop_duplicates()
    if p.duplicated(keys).any(): raise ValueError('Conflicting weekly player records; inspect source.')
    b=build_recent_player_baselines(p)
    b['match']=b.player.map(normalize_player_name)
    b=b.loc[~b.duplicated(['match','position'],keep=False)].drop(columns='player')
    df=eligible.copy(); df['match']=df.player.map(normalize_player_name)
    df=df.merge(b,on=['match','position'],how='left',validate='many_to_one')
    d=cutoff(team_stats,season,week)
    dc=['def_sacks','def_interceptions','fumble_recovery_opp','def_tds','special_teams_tds','def_safeties']
    if not set(dc).issubset(d): raise ValueError(f'Missing defense stats: {set(dc)-set(d)}')
    d=d.drop_duplicates()
    if d.duplicated(['team','season','week']).any(): raise ValueError('Conflicting weekly team records.')
    rows=[]
    for team,g in d.sort_values(['season','week']).groupby('team'):
        rows.append({'team':team,'dst_history':len(g),**{'recent_'+c:weighted_recent_average(g[c]) for c in dc}})
    if not rows: raise ValueError('No historical defense records.')
    df=df.merge(pd.DataFrame(rows),on='team',how='left',validate='many_to_one')
    df['reconstruction_reason']=np.where(df.position.eq('DST'),np.where(df.dst_history.notna(),'Matched','Missing DST history'),np.where(df.baseline_games.notna(),'Matched','Missing/ambiguous player history'))
    df['game_script_score']=50.0
    for c in ['spread','team_implied_total','opponent_implied_total','game_total']: df[c]=np.nan
    df['optimizer_eligible']=df.reconstruction_reason.eq('Matched')
    df=add_workload_confidence(df)
    valid=df[df.optimizer_eligible].copy()
    if valid.empty: raise ValueError('No matched historical players.')
    valid=add_strategy_projections(add_optimizer_scores(add_ll_projections(valid)))
    valid['hybrid_projection']=.6*valid.cash_projection+.4*valid.gpp_projection
    fields=['ll_projection','cash_projection','gpp_projection','cash_score','gpp_score']
    ok=np.isfinite(valid[fields]).all(axis=1)&valid.ll_projection.gt(0)
    df.loc[df.dk_id.isin(valid.loc[~ok,'dk_id']),'reconstruction_reason']='Invalid reconstructed projection'
    final=valid.loc[ok].copy()
    report_fields=fields+['hybrid_projection']
    df=df.merge(final[['dk_id']+report_fields].rename(columns={c:'reconstructed_'+c for c in report_fields}),on='dk_id',how='left',validate='one_to_one')
    return final,df,{'player_rows':len(p),'team_rows':len(d),'latest_player_week':int(p.loc[p.season.eq(season),'week'].max())}


def load_stats(season):
    from nfl.nflverse_loader import load_weekly_player_stats
    import nflreadpy
    p=load_weekly_player_stats([season-1,season]); d=nflreadpy.load_team_stats([season-1,season])
    return p,d.to_pandas() if hasattr(d,'to_pandas') else d
