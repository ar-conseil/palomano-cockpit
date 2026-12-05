-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — Espace équipe, v49 : signature des e-mails de relance des écoles et centres.
--   Ajoute la colonne relances_reglages.signature_html (HTML de la signature, images intégrées).
--   La signature elle-même n'est PAS dans ce script (dépôt public) : elle est enregistrée à part.
-- À exécuter après schema_v48.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════
alter table public.relances_reglages add column if not exists signature_html text default '';

select 'v49 OK : signature ' || case when coalesce(signature_html, '') = '' then 'pas encore enregistrée'
       else 'enregistrée (' || length(signature_html) || ' caractères)' end as resultat
from public.relances_reglages where id = 1;
