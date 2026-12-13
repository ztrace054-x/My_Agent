create table if not exists public.agency_talent_data (
  id integer primary key check (id = 1),
  agency_name text not null default 'Mission',
  records jsonb not null default '[]'::jsonb,
  updated_at timestamptz not null default now()
);
alter table public.agency_talent_data enable row level security;
drop policy if exists "Public read" on public.agency_talent_data;
drop policy if exists "Public insert" on public.agency_talent_data;
drop policy if exists "Public update" on public.agency_talent_data;
create policy "Public read" on public.agency_talent_data for select to anon, authenticated using (true);
create policy "Public insert" on public.agency_talent_data for insert to anon, authenticated with check (true);
create policy "Public update" on public.agency_talent_data for update to anon, authenticated using (true) with check (true);
grant select, insert, update on public.agency_talent_data to anon, authenticated;
