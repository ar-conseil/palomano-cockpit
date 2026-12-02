-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — Espace équipe, v44 : onglet « Codes et accès » (liens de connexion et identifiants des
--   sites utilisés par le parc).
--   Ce script crée seulement la table vide et ses règles d'accès : aucun identifiant n'est écrit ici.
--   Chaque ligne a un niveau de visibilité : équipe, responsables (et direction) ou direction seule.
--   Seule la direction ajoute, modifie ou supprime une ligne.
-- À exécuter après schema_v43.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════
create table if not exists public.codes_acces (
  id uuid primary key default gen_random_uuid(),
  service text not null,
  categorie text,
  lien text,
  identifiant text,
  mot_de_passe text,
  note text,
  visibilite text not null default 'responsable' check (visibilite in ('equipe', 'responsable', 'direction')),
  updated_at timestamptz not null default now(),
  updated_by uuid default auth.uid()
);

alter table public.codes_acces enable row level security;
revoke all on public.codes_acces from anon, public;
grant select, insert, update, delete on public.codes_acces to authenticated;

drop policy if exists codes_lire on public.codes_acces;
create policy codes_lire on public.codes_acces for select to authenticated
  using (case visibilite when 'equipe' then public.is_member()
                         when 'responsable' then public.is_manager()
                         else public.is_direction() end);

drop policy if exists codes_ecrire on public.codes_acces;
create policy codes_ecrire on public.codes_acces for all to authenticated
  using (public.is_direction()) with check (public.is_direction());

select 'v44 OK : table codes_acces prête (' || count(*) || ' ligne(s))' as resultat from public.codes_acces;
