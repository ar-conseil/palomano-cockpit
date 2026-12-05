-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — Espace équipe, v47 : coordonnées des écoles et centres de loisirs, et relances
--   des factures impayées (Facturation › Écoles & centres).
--   · contacts_groupes  : téléphone, e-mail, adresse de chaque organisme facturé. Rempli par le robot
--                         depuis les fiches clients Qweekle ; corrigeable à la main sur le site
--                         (une fiche corrigée à la main n'est plus écrasée par le robot).
--   · relances_groupes  : journal des relances (manuelles ou automatiques). Le bouton « Relancer »
--                         du site ajoute une ligne « a_envoyer » ; le robot envoie l'e-mail au passage
--                         suivant et note le résultat.
--   · relances_reglages : une seule ligne. Relances automatiques DÉSACTIVÉES par défaut ; la direction
--                         les active dans le site.
--   Ce script crée seulement des tables vides et leurs règles d'accès : aucune donnée n'est écrite ici.
--   Lecture : direction et responsables. Écriture : direction et responsables (journal : ajout seulement).
-- À exécuter après schema_v46.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════
create table if not exists public.contacts_groupes (
  organisme text primary key,                  -- tel qu'écrit dans le suivi de facturation
  qweekle_id text,                             -- fiche client Qweekle rattachée
  qweekle_nom text default '',                 -- nom de la fiche Qweekle (pour contrôler le rattachement)
  telephone text default '',
  email text default '',
  adresse text default '',
  manuel boolean not null default false,       -- corrigé sur le site : le robot ne l'écrase plus
  fiabilite text default '',                   -- 'certain' (nom identique) / 'a_verifier' / ''
  updated_by uuid references public.profiles on delete set null,
  updated_at timestamptz not null default now(),
  synced_at timestamptz
);

create or replace function public.guard_contact_groupe() returns trigger
language plpgsql as $$
begin
  if auth.uid() is null then return new; end if;        -- robot (clé de service)
  if not public.is_manager() then raise exception 'Accès refusé'; end if;
  new.manuel := true; new.updated_by := auth.uid(); new.updated_at := now();
  return new;
end $$;
drop trigger if exists guard_contact_groupe on public.contacts_groupes;
create trigger guard_contact_groupe before insert or update on public.contacts_groupes
  for each row execute function public.guard_contact_groupe();

alter table public.contacts_groupes enable row level security;
revoke all on public.contacts_groupes from anon, public;
grant select, insert, update on public.contacts_groupes to authenticated;
drop policy if exists cg_select on public.contacts_groupes;
create policy cg_select on public.contacts_groupes for select to authenticated using (public.is_manager());
drop policy if exists cg_insert on public.contacts_groupes;
create policy cg_insert on public.contacts_groupes for insert to authenticated with check (public.is_manager());
drop policy if exists cg_update on public.contacts_groupes;
create policy cg_update on public.contacts_groupes for update to authenticated using (public.is_manager());

create table if not exists public.relances_groupes (
  id bigint generated always as identity primary key,
  numero text not null references public.factures_groupes (numero) on delete cascade,
  type text not null default 'manuelle' check (type in ('manuelle', 'auto')),
  statut text not null default 'a_envoyer' check (statut in ('a_envoyer', 'envoyee', 'erreur', 'annulee')),
  destinataire text default '',
  message text default '',                     -- résultat de l'envoi (jamais le contenu du mail)
  demande_par uuid default auth.uid() references public.profiles on delete set null,
  demande_le timestamptz not null default now(),
  envoye_le timestamptz
);
create index if not exists relances_groupes_numero on public.relances_groupes (numero, demande_le desc);

alter table public.relances_groupes enable row level security;
revoke all on public.relances_groupes from anon, public;
grant select, insert, update on public.relances_groupes to authenticated;
drop policy if exists rg_select on public.relances_groupes;
create policy rg_select on public.relances_groupes for select to authenticated using (public.is_manager());
drop policy if exists rg_insert on public.relances_groupes;
create policy rg_insert on public.relances_groupes for insert to authenticated
  with check (public.is_manager() and type = 'manuelle' and statut = 'a_envoyer');
drop policy if exists rg_update on public.relances_groupes;   -- le site peut seulement annuler une relance pas encore partie
create policy rg_update on public.relances_groupes for update to authenticated
  using (public.is_manager() and statut = 'a_envoyer') with check (statut = 'annulee');

create table if not exists public.relances_reglages (
  id int primary key default 1 check (id = 1),
  auto boolean not null default false,         -- relances automatiques actives ?
  premier_delai int not null default 15,       -- jours après la date de facture
  intervalle int not null default 15,          -- jours entre deux relances
  copie text default '',                       -- adresse en copie cachée de chaque relance (facultatif)
  expediteur text default '',                  -- boîte d'envoi si ce n'est pas celle du compte connecté
  updated_by uuid references public.profiles on delete set null,
  updated_at timestamptz not null default now()
);
alter table public.relances_reglages add column if not exists expediteur text default '';
insert into public.relances_reglages (id) values (1) on conflict (id) do nothing;   -- expediteur vide = lille@palomano.com (compte connecté)

alter table public.relances_reglages enable row level security;
revoke all on public.relances_reglages from anon, public;
grant select, update on public.relances_reglages to authenticated;
drop policy if exists rr_select on public.relances_reglages;
create policy rr_select on public.relances_reglages for select to authenticated using (public.is_manager());
drop policy if exists rr_update on public.relances_reglages;
create policy rr_update on public.relances_reglages for update to authenticated
  using (public.is_direction()) with check (public.is_direction());

select 'v47 OK : contacts_groupes (' || (select count(*) from public.contacts_groupes) || '), relances_groupes ('
       || (select count(*) from public.relances_groupes) || '), relances automatiques '
       || (select case when auto then 'ACTIVÉES' else 'désactivées' end from public.relances_reglages) as resultat;
