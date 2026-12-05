-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — v47 : onglet « Heures sup. » de l'espace équipe (direction seulement).
--   · profiles.suivi_hsup : les personnes dont la direction suit les heures supplémentaires dans cet onglet.
--     Coché ou décoché dans l'onglet (bouton « Choisir les personnes ») ; aucun nom dans le code.
--   · Seule la direction peut changer ce choix (même garde que pour les rôles et les accès).
--   Les calculs réutilisent le compteur d'heures existant (schema_v34 : compteur_ajust) : rien d'autre ne change.
-- À exécuter après schema_v46.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════
alter table public.profiles add column if not exists suivi_hsup boolean not null default false;

create or replace function public.guard_profile() returns trigger
language plpgsql as $$
begin
  if not public.is_direction() and auth.uid() is not null and
     (new.role is distinct from old.role or new.active is distinct from old.active
      or new.can_validate_planning is distinct from old.can_validate_planning
      or new.colorhisto is distinct from old.colorhisto
      or new.suivi_hsup is distinct from old.suivi_hsup) then
    raise exception 'Seule la direction peut modifier les rôles et les accès';
  end if;
  return new;
end $$;

select 'v47 OK : ' || count(*) filter (where suivi_hsup) || ' personne(s) suivie(s) en heures sup.' as resultat from public.profiles;
