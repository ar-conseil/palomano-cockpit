-- v41 : repères mensuels d'un scénario de prévisionnel (trésorerie fin de mois, EBE, résultat, amortissements).
-- Quand le scénario est actif, ces repères remplacent ceux du business plan dans Comptabilité
-- (colonne « Prévu » de la trésorerie, lignes « Prévu » du compte de résultat).
-- Aucun montant dans ce fichier : les valeurs sont reprises du modèle Excel depuis Comptabilité › Prévisionnels.
alter table public.compta_previsionnels add column if not exists bp jsonb;   -- { "AAAA-MM": { "TRESO_FIN", "EBE", "RESULTAT", "DAP" } }
