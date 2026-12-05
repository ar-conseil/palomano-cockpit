-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — v45 : onglet « Primes » du dashboard financier (/pilotage), réservé à la direction.
--   · primes_fiches : une fiche par personne qui touche une prime (nom, poste, active ou non).
--   · primes_regles : les règles de calcul d'une fiche (base de CA, taux, palier éventuel, période).
--   · primes_mois   : par personne et par mois, les montants saisis à la main (bases non automatiques)
--                     et la prime versée (montant figé, date, note).
--   La prime est recalculée chaque mois par la page à partir du CA de la saisie du jour et des ventes de caisse.
--   Ce script crée seulement des tables vides et leurs règles d'accès : aucun nom, aucun taux n'est écrit ici.
--   Lecture et écriture : direction uniquement.
-- À exécuter après schema_v44.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════
create table if not exists public.primes_fiches (
  id bigint generated always as identity primary key,
  nom text not null,
  poste text,
  note text,
  actif boolean not null default true,
  ordre int not null default 0,
  updated_at timestamptz not null default now(),
  updated_by uuid default auth.uid()
);

create table if not exists public.primes_regles (
  id bigint generated always as identity primary key,
  fiche_id bigint not null references public.primes_fiches on delete cascade,
  libelle text not null default '',
  -- base de calcul : total (CA global HT), ecoles (écoles + centres), ecoles_evol (hausse écoles + centres
  -- par rapport au même mois un an avant), event (rubrique Évènements), privat (privatisations confirmées
  -- ou terminées du mois, TTC ramené en HT), motcle (ventes de caisse dont le
  -- libellé contient un des mots-clés), manuel (montant saisi chaque mois)
  base text not null default 'total' check (base in ('total', 'ecoles', 'ecoles_evol', 'event', 'privat', 'motcle', 'manuel')),
  mots_cles text,
  taux numeric not null default 0,          -- en %, ex. 2 pour 2 %
  seuil numeric,                            -- palier facultatif (€ HT)
  taux_au_dela numeric,                     -- en %, au-delà du palier
  mode_palier text not null default 'tranches' check (mode_palier in ('tranches', 'total')),
  debut date,                               -- règle valable à partir de ce mois (vide = toujours)
  fin date,                                 -- jusqu'à ce mois inclus (vide = sans fin)
  ordre int not null default 0,
  updated_at timestamptz not null default now(),
  updated_by uuid default auth.uid()
);
create index if not exists primes_regles_fiche on public.primes_regles (fiche_id);

create table if not exists public.primes_mois (
  fiche_id bigint not null references public.primes_fiches on delete cascade,
  mois text not null check (mois ~ '^\d{4}-\d{2}$'),
  saisies jsonb not null default '{}',      -- { "<id de règle>": montant de la base saisi à la main }
  montant_verse numeric,                    -- prime arrêtée et versée (figée)
  verse_le date,
  note text,
  updated_at timestamptz not null default now(),
  updated_by uuid default auth.uid(),
  primary key (fiche_id, mois)
);

do $$
declare t text;
begin
  foreach t in array array['primes_fiches', 'primes_regles', 'primes_mois'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from anon, public', t);
    execute format('grant select, insert, update, delete on public.%I to authenticated', t);
    execute format('drop policy if exists %I on public.%I', t || '_direction', t);
    execute format('create policy %I on public.%I for all to authenticated using (public.is_direction()) with check (public.is_direction())',
                   t || '_direction', t);
  end loop;
end $$;

select 'v45 OK : tables des primes prêtes (' || (select count(*) from public.primes_fiches) || ' fiche(s), '
       || (select count(*) from public.primes_regles) || ' règle(s))' as resultat;
