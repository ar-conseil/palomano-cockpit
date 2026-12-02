-- ═══════════════════════════════════════════════════════════════════════════
-- PALOMANO — Espace équipe, v43 : webhooks de la nouvelle plateforme Qweekle (palomano.qweekle.app).
--   Depuis le 30/11/2026, Qweekle envoie l'état « partially_sold » (acompte versé) au lieu de
--   « partially_paid ». Non reconnu, il laissait le statut de paiement vide sur les anniversaires,
--   groupes et privatisations arrivés par webhook.
--   On traduit l'état reçu vers l'ancien vocabulaire avant de traiter l'événement : qweekle_event() et
--   les déclencheurs qui relisent l'événement enregistré (privatisations, créneaux) restent inchangés.
--   L'état d'origine est gardé dans le payload (« global_status_qweekle »).
-- À exécuter après schema_v42.sql (Supabase › SQL Editor › Run). Ré-exécutable.
-- ═══════════════════════════════════════════════════════════════════════════

-- 1) L'ancienne fonction devient le cœur du traitement (une seule fois)
do $$
begin
  if to_regprocedure('public.qweekle_event_coeur(text, jsonb)') is null then
    alter function public.qweekle_event(text, jsonb) rename to qweekle_event_coeur;
  end if;
end $$;
revoke all on function public.qweekle_event_coeur(text, jsonb) from public, anon, authenticated;

-- 2) Nouvelle porte d'entrée, appelée par la fonction Edge « qweekle-webhook »
create or replace function public.qweekle_event(k text, p jsonb) returns text
language plpgsql security definer set search_path = public as $$
declare
  gs text := p->>'global_status';
  norm text := case gs when 'partially_sold' then 'partially_paid'
                       when 'unsold' then 'accepted'
                       else gs end;
begin
  if gs is not null and norm is distinct from gs then
    p := p || jsonb_build_object('global_status', norm, 'global_status_qweekle', gs);
  end if;
  return public.qweekle_event_coeur(k, p);
end $$;
revoke all on function public.qweekle_event(text, jsonb) from public, anon, authenticated;
grant execute on function public.qweekle_event(text, jsonb) to service_role;

-- 3) Réparation : statut de paiement des réservations reçues depuis le 30/11 avec « partially_sold »
--    (seulement là où il est resté vide ; la lecture des commandes le corrige ensuite si besoin)
update anniversaires a set paiement = 'acompte', updated_at = now()
  from (select distinct order_id from qweekle_events
         where received_at >= '2026-11-30' and payload->>'global_status' = 'partially_sold') e
 where a.qweekle_order = e.order_id and a.paiement is null and a.statut <> 'annule';
update groupes g set paiement = 'acompte', updated_at = now()
  from (select distinct order_id from qweekle_events
         where received_at >= '2026-11-30' and payload->>'global_status' = 'partially_sold') e
 where g.qweekle_order = e.order_id and g.paiement is null and g.statut <> 'annule';

select 'v43 OK : ' || (select count(*) from anniversaires where paiement is null and statut <> 'annule' and date >= current_date)
       || ' anniversaire(s) à venir sans statut de paiement' as resultat;
