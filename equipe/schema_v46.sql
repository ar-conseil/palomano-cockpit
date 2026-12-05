-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — v46 : l'onglet « Primes » passe dans l'espace équipe (direction seulement).
--   · primes_calcul : la prime de chaque personne et de chaque mois, recalculée par le robot à chaque
--     actualisation (primes.py, d'après le CA du dashboard), avec le détail règle par règle.
--   Lecture : direction uniquement. Écriture : le robot seulement (clé de service).
--   · Une règle, une fiche ou un montant saisi modifié → actualisation demandée tout de suite (comme la saisie
--     du jour) : la prime est recalculée en quelques minutes.
--   Les tables primes_fiches, primes_regles et primes_mois (schema_v45.sql) ne changent pas.
-- À exécuter après schema_v45.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════
create table if not exists public.primes_calcul (
  fiche_id bigint not null references public.primes_fiches on delete cascade,
  mois text not null check (mois ~ '^\d{4}-\d{2}$'),
  total numeric not null default 0,
  lignes jsonb not null default '[]',      -- [{regle_id, base, note, warn, manuel, detail, prime}]
  statut text,                             -- cours (mois en cours) · prov (journées à valider) · fini
  calcule_at timestamptz not null default now(),
  primary key (fiche_id, mois)
);

alter table public.primes_calcul enable row level security;
revoke all on public.primes_calcul from anon, public;
grant select on public.primes_calcul to authenticated;
drop policy if exists primes_calcul_direction on public.primes_calcul;
create policy primes_calcul_direction on public.primes_calcul for select to authenticated using (public.is_direction());

create or replace function public.dash_refresh_primes() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  perform public.dash_refresh('primes', interval '1 minute');
  return null;
exception when others then return null;          -- ne jamais bloquer l'enregistrement
end $$;
do $$
declare t text;
begin
  foreach t in array array['primes_fiches', 'primes_regles', 'primes_mois'] loop
    execute format('drop trigger if exists dash_refresh_primes on public.%I', t);
    execute format('create trigger dash_refresh_primes after insert or update or delete on public.%I for each statement execute function public.dash_refresh_primes()', t);
  end loop;
end $$;

select 'v46 OK : table primes_calcul prête (' || count(*) || ' ligne(s))' as resultat from public.primes_calcul;
