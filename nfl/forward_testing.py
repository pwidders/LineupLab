"""Append-only pregame paper portfolios; never writes official lineups."""
import base64
import hashlib
import io
import json
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
import pandas as pd
import streamlit as st
from nfl.auth import get_authenticated_client, get_current_user_id
from nfl.optimizer import optimize_portfolio

TABLE = 'nfl_forward_runs'
VERSION = '3.2.8'


def kickoff_from_salary(raw):
    df = pd.read_csv(io.BytesIO(raw))
    games = df['Game Info'].dropna().astype(str).unique()
    if not len(games) or df['Game Info'].isna().any():
        raise ValueError('Missing game times in original salary CSV.')
    times = []
    for game in games:
        import re
        m = re.search(r'(\d{2}/\d{2}/\d{4} \d{1,2}:\d{2}[AP]M) ET$', game.strip())
        if not m:
            raise ValueError(f'Unrecognized game time: {game}')
        times.append(pd.Timestamp(datetime.strptime(m[1], '%m/%d/%Y %I:%M%p')).tz_localize('America/New_York').tz_convert('UTC'))
    return min(times).to_pydatetime()


def records(df):
    return json.loads(df.to_json(orient='records', date_format='iso', double_precision=15))


def generate(pool, settings):
    if pool['dk_id'].isna().any() or pool['dk_id'].astype(str).duplicated().any():
        raise ValueError('Missing or duplicate DraftKings player IDs.')
    result = []
    for name, te, cap in [('Control', 1., 3), ('Conservative exposure', 1., 2),
                          ('Moderate exposure', 1., 4), ('Uncapped comparison', 1., None),
                          ('TE calibration', .85, 3), ('TE uncapped', .85, None)]:
        p = pool.copy(deep=True)
        mask = p['position'].eq('TE')
        for col in ('ll_projection', 'cash_projection', 'gpp_projection'):
            p.loc[mask, col] = pd.to_numeric(p.loc[mask, col], errors='raise') * te
        args = dict(settings, num_lineups=5, use_auto_exposure_tiers=(cap == 3),
                    max_auto_core_players=0, player_exposure_limits={str(pid): cap for pid in p["dk_id"]} if cap in (2, 4) else {})
        lineups = optimize_portfolio(p, **args)
        ids = [set(x['dk_id'].astype(str)) for x in lineups]
        counts = Counter(k for s in ids for k in s)
        if len(lineups) != 5 or any(len(x) != 9 or x['dk_id'].isna().any() for x in lineups) or any(len(s) != 9 for s in ids):
            raise ValueError(f'{name}: incomplete portfolio; nothing saved.')
        if any(len(a & b) > args['max_overlap'] for a,b in combinations(ids,2)):
            raise ValueError(f'{name}: overlap violation.')
        qb_counts = Counter(str(r.dk_id) for x in lineups for r in x[x['position'].eq('QB')].itertuples())
        if any(n > args['max_qb_exposure'] for n in qb_counts.values()):
            raise ValueError(f'{name}: QB exposure violation.')
        if cap is not None and max(counts.values()) > cap:
            raise ValueError(f'{name}: exposure violation.')
        if any(not args['min_salary'] <= x['salary'].sum() <= 50000 for x in lineups):
            raise ValueError(f'{name}: salary violation.')
        result.append(dict(name=name, te_multiplier=te, player_cap=cap, settings=args,
                           lineups=[records(x) for x in lineups], unique_players=len(counts),
                           max_exposure=max(counts.values())/5))
    return result


def portfolio_tables(variants):
    summary, rows = [], []
    for v in variants:
        summary.append({'Experiment': v['name'], 'TE multiplier': v['te_multiplier'],
                        'Player cap': (f"{v['player_cap']*20}%" if v['player_cap'] is not None else 'Off') if 'player_cap' in v else ('60%' if v['settings']['use_auto_exposure_tiers'] else 'Off'),
                        'Lineups': len(v['lineups']), 'Unique players': v['unique_players'],
                        'Max exposure %': 100 * v['max_exposure']})
        for n, lineup in enumerate(v['lineups'], 1):
            rows.extend(dict(r, experiment=v['name'], lineup_number=n) for r in lineup)
    detail = pd.DataFrame(rows)
    exposure = (detail.groupby(['experiment', 'dk_id', 'player', 'position', 'team'], dropna=False)
                ['lineup_number'].nunique().reset_index(name='lineups'))
    exposure['exposure_pct'] = exposure['lineups'] * 20
    exposure = exposure.sort_values(['experiment', 'lineups', 'player'], ascending=[True, False, True])
    return pd.DataFrame(summary), detail, exposure


def show_portfolios(variants, prefix):
    summary, detail, exposure = portfolio_tables(variants)
    st.dataframe(summary, hide_index=True, use_container_width=True)
    experiment = st.selectbox('Inspect experiment', summary['Experiment'].tolist(), key=prefix+'_experiment')
    subset = detail[detail['experiment'].eq(experiment)]
    with st.expander('Individual lineups', expanded=True):
        for n, lineup in subset.groupby('lineup_number'):
            st.markdown(f"**Lineup {n} — ${lineup['salary'].sum():,.0f}**")
            st.dataframe(lineup.drop(columns=['experiment', 'lineup_number']), hide_index=True, use_container_width=True)
    with st.expander('Player exposures'):
        st.dataframe(exposure[exposure['experiment'].eq(experiment)], hide_index=True, use_container_width=True)
    for label, frame in [('summary', summary), ('lineups', detail), ('exposures', exposure)]:
        st.download_button(f'Download {label} CSV', frame.to_csv(index=False).encode('utf-8-sig'),
                           file_name=f'{prefix}_{label}.csv', mime='text/csv',
                           key=prefix+'_csv_'+label, on_click='ignore')


def render_forward_testing(pool, raw, settings, metadata):
    st.subheader('Forward Testing Center')
    st.caption('Paper only • six five-lineup portfolios • one immutable run per salary-file hash and strategy.')
    st.caption('Control uses the production 60% cap. Research-only 40% and 80% caps use uniform manual limits; uncapped variants remove the player cap. Separate QB cap stays unchanged (40% also limits QBs). Production manual overrides are not used.')
    try:
        kickoff = kickoff_from_salary(raw)
        digest = hashlib.sha256(raw).hexdigest()
        st.write(f'First scheduled kickoff: {kickoff:%Y-%m-%d %H:%M UTC} | {settings["strategy"]}')
        client = get_authenticated_client()
        uid = get_current_user_id()
        existing = client.table(TABLE).select('id,created_at,kickoff,slate_hash,strategy').eq('user_id',uid).order('created_at',desc=True).limit(100).execute().data or []
    except Exception as exc:
        st.error(f'Forward testing unavailable: {exc}')
        return
    locked = datetime.now(timezone.utc) >= kickoff
    duplicate = any(r['slate_hash']==digest and r['strategy']==settings['strategy'] for r in existing)
    with st.expander('Experiment settings', expanded=True):
        st.dataframe(pd.DataFrame([{'Setting': k.replace('_', ' ').title(), 'Value': str(v)}
                                  for k, v in settings.items()]), hide_index=True, use_container_width=True)
        st.caption(f"Odds source: {metadata.get('odds_source')} | Refreshed: {metadata.get('odds_refreshed_at')} | Exclusions: {len(metadata.get('excluded_ids', []))}")
    # Bind session-only previews to the exact inputs and signed-in account.
    fingerprint = hashlib.sha256(json.dumps([str(uid), digest, settings, metadata, records(pool)],
                                           sort_keys=True, default=str).encode()).hexdigest()
    preview_key = 'forward_preview_session'
    if st.session_state.get(preview_key, {}).get('fingerprint') != fingerprint or locked:
        st.session_state.pop(preview_key, None)
    if st.button('Preview Paper Portfolios', disabled=locked, key='forward_preview_generate'):
        st.session_state.pop(preview_key, None)
        try:
            with st.spinner('Generating preview — no forward run will be saved...'):
                variants = generate(pool, settings)
            if datetime.now(timezone.utc) >= kickoff:
                raise ValueError('Kickoff passed during preview generation.')
            st.session_state[preview_key] = dict(fingerprint=fingerprint, variants=variants)
        except Exception as exc:
            st.error(f'Preview failed: {exc}')
    if preview_key in st.session_state:
        st.info('PREVIEW ONLY — not saved to the forward-run database. Official save regenerates from current inputs.')
        show_portfolios(st.session_state[preview_key]['variants'], 'forward_preview')
    confirmed = st.checkbox('I verified the salary slate, kickoff, QB starters, injuries, exclusions and odds snapshot.', key='forward_confirm_'+fingerprint[:24])
    if st.button('Generate and permanently save paper portfolios', disabled=locked or duplicate or not confirmed, key='forward_generate'):
        try:
            started = datetime.now(timezone.utc)
            with st.spinner('Generating six paper portfolios...'):
                variants = generate(pool, settings)
                snapshot = dict(version=VERSION, generation_started=started.isoformat(),
                    salary_csv_base64=base64.b64encode(raw).decode('ascii'),
                    optimizer_sha256=hashlib.sha256(Path(__file__).with_name('optimizer.py').read_bytes()).hexdigest(),
                    pool=records(pool), metadata=metadata, variants=variants)
                if datetime.now(timezone.utc) >= kickoff:
                    raise ValueError('Kickoff passed during generation; nothing saved.')
                saved = client.table(TABLE).insert(dict(user_id=uid,kickoff=kickoff.isoformat(),slate_hash=digest,strategy=settings['strategy'],snapshot=snapshot)).execute().data
                if not saved:
                    raise RuntimeError('No save confirmation returned.')
            st.success('Saved all 30 paper lineups.')
            st.rerun()
        except Exception as exc:
            st.error(f'Forward run failed: {exc}')
    if locked: st.info('This salary slate is past kickoff; generation is locked.')
    if duplicate: st.info('A run already exists for this salary file and strategy.')
    if existing:
        labels = {r['id']: f"{r['created_at']} | {r['strategy']} | {r['slate_hash'][:10]}" for r in existing}
        chosen = st.selectbox('Saved paper runs', list(labels), format_func=labels.get, key='forward_saved_run')
        try:
            row = client.table(TABLE).select('*').eq('user_id',uid).eq('id',chosen).single().execute().data
            snap = row['snapshot']
            show_portfolios(snap['variants'], 'forward_saved_'+chosen)
            st.download_button('Download complete frozen run (JSON)', json.dumps(row,indent=2), file_name=f'forward_{chosen}.json', mime='application/json', key='forward_download', on_click='ignore')
            from nfl.forward_scoring import render_forward_scoring
            render_forward_scoring(row, uid)
        except Exception as exc:
            st.error(f'Could not load saved run: {exc}')
