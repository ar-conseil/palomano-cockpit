-- v40 : prévisionnels de la société (scénarios de chiffre d'affaires par année).
-- Le scénario « actif » d'une année devient l'objectif de CA de tout le dashboard financier
-- (objectifs mensuels, journaliers et annuel). Réservé à la direction. Aucun montant dans ce fichier :
-- les scénarios se créent depuis Comptabilité › Prévisionnels.
create table if not exists public.compta_previsionnels (
  id bigint generated always as identity primary key,
  annee int not null check (annee between 2025 and 2040),
  nom text not null default '',
  ca_annuel numeric not null,
  mois jsonb not null,                 -- 12 montants HT, janvier → décembre
  ebe numeric,                         -- repères facultatifs repris du modèle financier
  resultat numeric,
  tresorerie numeric,
  note text not null default '',
  actif boolean not null default false,
  cree_le timestamptz not null default now()
);
create unique index if not exists compta_prev_actif on public.compta_previsionnels (annee) where actif;

alter table public.compta_previsionnels enable row level security;
drop policy if exists compta_previsionnels_dir on public.compta_previsionnels;
create policy compta_previsionnels_dir on public.compta_previsionnels
  for all using (public.is_direction()) with check (public.is_direction());
grant select, insert, update, delete on public.compta_previsionnels to authenticated;
