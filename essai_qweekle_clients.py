#!/usr/bin/env python3
"""Essai en lecture seule : rattachement des organismes facturés aux fiches clients Qweekle.
N'affiche QUE des formes (chiffres → 9, lettres → A), des noms de champs et des nombres : aucune valeur."""
import re
import unicodedata
from collections import Counter
import sync_commandes as sc

GROUPES = {"ecole-enseignement", "association", "collectivite-alsh", "entreprise", "comite-dentreprise"}
VIDES = {"de", "la", "le", "les", "du", "des", "d", "l", "et", "a", "au", "aux", "en"}


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def toks(s):
    return {t for t in norm(s).split() if t not in VIDES and len(t) > 1}


def forme(s):
    return re.sub(r"[A-Za-z]", "A", re.sub(r"\d", "9", s or ""))


q = sc.Qweekle()
q.login()
r = q.api("/api/sellings/sales", [("page", 1)])
s0 = next((s for s in r.get("data") or [] if s.get("invoice")), None)
print("vente avec facture:", bool(s0))
if s0:
    inv = s0["invoice"]
    print("champs de la facture:", sorted(inv.keys()) if isinstance(inv, dict) else type(inv).__name__)
    if isinstance(inv, dict):
        print("forme du n°:", forme(str(inv.get("number") or inv.get("num") or "")))
rows = sc.sb("factures_groupes?select=organisme,numero,annee", prefer="")
print("formes des n° du suivi:", Counter(forme(x["numero"]) for x in rows).most_common(5))
clients = []
for typ in sorted(GROUPES):
    for page in range(1, 50):
        d = q.api("/api/clients", [("page", page), ("filter[type]", typ)]).get("data") or []
        clients += d
        if len(d) < 50:
            break
print("filtre par type -> fiches groupe:", len(clients))
for prm in ["type", "filter[types]", "filter[client_type]", "types[]"]:
    try:
        print(prm, "->", len(q.api("/api/clients", [("page", 1), (prm, "association")]).get("data") or []))
    except Exception as e:
        print(prm, "->", e)
