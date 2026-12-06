"""Read-only historical reconciliation. Never infer pre-lock timestamps."""
import re
import math
from collections import Counter, defaultdict
from decimal import Decimal
import pandas as pd
from nfl.auth import get_authenticated_client, get_current_user_id
from nfl.historical_contest_store import extract_contest_id, load_archived_contest

SLOTS = Counter({'QB':1,'RB':2,'WR':3,'TE':1,'FLEX':1,'DST':1})

def norm(v):
    return ' '.join(str(v or '').lower().split())

def name(v, slot):
    n = norm(v)
    return re.sub(r'\s+dst$', '', n) if slot == 'DST' else n

def roster(rows):
    if not isinstance(rows, list) or len(rows)!=9 or not all(isinstance(p,dict) for p in rows):
        return None
    pairs = [(str(p.get('slot') or '').upper(), name(p.get('player'), str(p.get('slot') or '').upper())) for p in rows]
    if Counter(s for s,n in pairs)!=SLOTS or any(not n for s,n in pairs) or len({n for s,n in pairs})!=9:
        return None
    return tuple(sorted(pairs))

def parse_roster(text):
    parts = re.split(r'(?:^|\s+)(QB|RB|WR|TE|FLEX|DST)\s+', str(text or '').strip())
    if parts[0].strip() or len(parts)!=19:
        return None
    return roster([{'slot':s,'player':n.strip()} for s,n in zip(parts[1::2],parts[2::2])])

def signature(rows):
    r=roster(rows)
    if not r: return None
    try:
        vals=[(str(p['slot']).upper(),name(p['player'],str(p['slot']).upper()),norm(p['team']),float(p['salary'])) for p in rows]
        if any(not t or not math.isfinite(s) or s<=0 for _,_,t,s in vals): return None
        return tuple(sorted(vals))
    except (KeyError,TypeError,ValueError): return None

def number(v):
    try:
        n=float(v)
        return n if math.isfinite(n) else None
    except (TypeError,ValueError): return None

def projection_signature(record):
    rows=record.get('lineup_data')
    if not signature(rows): return None
    fields=('ll_projection','cash_projection','gpp_projection','hybrid_projection')
    vals=[(str(p['slot']).upper(),name(p['player'],str(p['slot']).upper()),*(number(p.get(k)) for k in fields)) for p in rows]
    if any(p[2] is None or p[2]<0 for p in vals): return None
    return tuple(sorted(vals))

def load_rows(table):
    user=get_current_user_id()
    if not user: raise RuntimeError('Sign in before running reconciliation.')
    client=get_authenticated_client(); result=[]; offset=0
    while True:
        page=client.table(table).select('*').eq('user_id',user).order('id').range(offset,offset+199).execute().data or []
        result.extend(page)
        if len(page)<200: return result
        offset+=200

def entry_key(v):
    try:
        d=Decimal(str(v)); return str(int(d)) if d.is_finite() and d==int(d) else ''
    except (ValueError,ArithmeticError,TypeError): return ''

def reconcile(history, finals, archive_loader=load_archived_contest, recover=True):
    by_id=defaultdict(list); by_date=defaultdict(list); cache={}; output=[]
    for f in finals:
        scope=(f.get('user_id'),str(f.get('slate_date')))
        by_id[scope+(f.get('lineup_id'),)].append(f); by_date[scope].append(f)
    for h in history:
        scope=(h.get('user_id'),str(h.get('slate_date')))
        candidates=by_id[scope+(h.get('lineup_id'),)] if h.get('lineup_id') else []
        actual=roster(h.get('player_results')); source='Logged players' if actual else 'Unavailable'
        issue=''; archive_points=None
        if recover and not actual:
            try:
                cid=extract_contest_id(str(h.get('source_file') or ''))
                if cid not in cache:
                    try: cache[cid]=archive_loader(cid)[0]
                    except Exception as exc: cache[cid]=exc
                standings=cache[cid]
                if isinstance(standings,Exception): raise ValueError('Archive unavailable or invalid')
                key=entry_key(h.get('entry_id'))
                if not key: raise ValueError('Missing entry ID')
                hit=standings[standings['EntryId'].map(entry_key)==key]
                if len(hit)!=1: raise ValueError('Entry not uniquely found')
                row=hit.iloc[0]; archive_points=number(row['Points']); logged=number(h.get('points'))
                if archive_points is None or logged is None or abs(archive_points-logged)>0.02: raise ValueError('Archived score differs from history')
                actual=parse_roster(row['Lineup'])
                if not actual: raise ValueError('Invalid archived roster')
                source='Archived entry'
            except Exception as exc: issue=str(exc)
        status='Unmatched'; selected=[]
        if candidates:
            sigs=[signature(f.get('lineup_data')) for f in candidates]
            if None in sigs or len(set(sigs))!=1: status='Roster conflict'
            elif actual and roster(candidates[0]['lineup_data'])!=actual: status='Actual roster mismatch'
            else: status='Exact' if len(candidates)==1 else 'Equivalent'; selected=candidates
        elif actual:
            secondary=[f for f in by_date[scope] if roster(f.get('lineup_data'))==actual]
            sigs=[signature(f.get('lineup_data')) for f in secondary]
            if secondary and None not in sigs and len(set(sigs))==1: status='Secondary'; selected=secondary
            elif secondary: status='Roster conflict'
        proj=[projection_signature(f) for f in selected]
        projection='Missing or invalid'
        if proj and None not in proj:
            projection='Consistent; timing unverified' if len(set(proj))==1 else 'Conflicting projections'
        slates=sorted({str(f.get('slate_name') or 'Unknown') for f in selected})
        output.append({'date':scope[1],'contest':h.get('source_file'),'entry_id':str(h.get('entry_id') or ''),'lineup_id':h.get('lineup_id'),'contest_type':h.get('contest_type'),'logged_strategy':h.get('strategy'),'match':status,'candidate_count':len(candidates),'actual_source':source,'actual_roster': ' | '.join(f'{s} {n}' for s,n in actual) if actual else '', 'actual_points':h.get('points'),'saved_slates':', '.join(slates),'projection_status':projection,'pregame_verified':False,'issue':issue})
    return pd.DataFrame(output)

def run_reconciliation(recover=True):
    return reconcile(load_rows('nfl_contest_history'),load_rows('nfl_final_lineups'),recover=recover)
