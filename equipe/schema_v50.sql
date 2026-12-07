-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — Espace équipe, v50 : réponses des écoles et centres aux relances de factures.
--   · reponses_relances : une ligne par facture citée dans une réponse reçue sur la boîte de la direction
--                         (lue par le robot, reponses_relances.py). État compris par Claude : payé, paiement
--                         prévu, en cours chez la comptabilité, à déposer / déposé sur Chorus, facture demandée,
--                         contestation, autre. Le résumé est aussi recopié dans « Prochaine action » de la facture.
--                         Le contenu du mail n'est jamais stocké : seulement l'état, les dates et un résumé court.
--   · Une réponse « payé », « paiement prévu », « en cours » ou « Chorus » suspend les relances automatiques
--     de la facture (voir relances_groupes.py). Le statut « Payé » reste posé par la direction ou par le
--     rapprochement bancaire de Rodolph, jamais par la seule réponse du client.
--   Ce script crée seulement une table vide et ses règles d'accès : aucune donnée n'est écrite ici.
--   Lecture : direction et responsables. Écriture : robot seulement (clé de service).
-- À exécuter après schema_v49.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════
create table if not exists public.reponses_relances (
  id bigint generated always as identity primary key,
  message_id text not null,                    -- identifiant du mail (Microsoft Graph) : jamais lu deux fois
  numero text not null references public.factures_groupes (numero) on delete cascade,
  recu_le timestamptz not null,
  expediteur text default '',
  etat text not null check (etat in ('paye', 'paiement_prevu', 'en_cours', 'chorus', 'facture_demandee',
                                     'conteste', 'autre')),
  date_paiement date,                          -- payé : date donnée par le client
  date_prevue date,                            -- paiement prévu : date annoncée
  resume text default '',                      -- une phrase, sans copie du mail
  confiance text default '' check (confiance in ('', 'haute', 'moyenne', 'basse')),
  created_at timestamptz not null default now(),
  unique (message_id, numero)
);
create index if not exists reponses_relances_numero on public.reponses_relances (numero, recu_le desc);

-- Mails déjà examinés (même ceux qui ne parlaient d'aucune facture), pour ne jamais les relire
create table if not exists public.reponses_relances_vus (
  message_id text primary key,
  vu_le timestamptz not null default now()
);

alter table public.reponses_relances enable row level security;
alter table public.reponses_relances_vus enable row level security;
revoke all on public.reponses_relances, public.reponses_relances_vus from anon, public;
grant select on public.reponses_relances to authenticated;
grant all on public.reponses_relances, public.reponses_relances_vus to service_role;
drop policy if exists rrep_select on public.reponses_relances;
create policy rrep_select on public.reponses_relances for select to authenticated using (public.is_manager());

select 'v50 OK : reponses_relances (' || (select count(*) from public.reponses_relances) || ' réponse(s) notée(s))' as resultat;
