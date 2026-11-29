"""Un fichier par site fournisseur. Chaque module définit NOM, FICHE (nom de la fiche dans le coffre 1Password
« Rodolph ») et collecter(page, ident, mois, dossier), qui renvoie la liste des factures téléchargées :
[{"fichier": chemin du PDF, "numero": ..., "date": "AAAA-MM-JJ", "montant": "texte affiché par le site"}].
Un module ne devine jamais : s'il ne reconnaît pas la page, il lève collecte_portails.Bloque."""
