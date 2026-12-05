-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — v48 : onglet « Heures sup. », saisie à la main.
--   · hsup_saisie : heures sup. notées par la direction, par personne et par mois, pour les personnes qui ne
--     pointent pas et ne sont pas au planning. Elles s'ajoutent aux heures calculées par le compteur.
--   Lecture et écriture : direction uniquement. Aucun nom dans le code.
-- À exécuter après schema_v47.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════
create table if not exists public.hsup_saisie (
  user_id uuid not null references public.profiles on delete cascade,
  mois text not null check (mois ~ '^\d{4}-\d{2}$'),
  hs25 numeric not null default 0 check (hs25 >= 0),   -- heures majorées à 25 %
  hs50 numeric not null default 0 check (hs50 >= 0),   -- heures majorées à 50 %
  note text not null default '',
  by_user uuid references public.profiles on delete set null default auth.uid(),
  updated_at timestamptz not null default now(),
  primary key (user_id, mois)
);

alter table public.hsup_saisie enable row level security;
revoke all on public.hsup_saisie from anon, public;
grant select, insert, update, delete on public.hsup_saisie to authenticated;
drop policy if exists hsup_saisie_direction on public.hsup_saisie;
create policy hsup_saisie_direction on public.hsup_saisie for all to authenticated
  using (public.is_direction()) with check (public.is_direction());

select 'v48 OK : table hsup_saisie prête (' || count(*) || ' ligne(s))' as resultat from public.hsup_saisie;
