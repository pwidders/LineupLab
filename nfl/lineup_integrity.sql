-- Add a nullable exact-record reference; existing rows remain unchanged.
alter table public.nfl_contest_history
    add column if not exists final_lineup_record_id uuid
    references public.nfl_final_lineups(id) on delete set null;
