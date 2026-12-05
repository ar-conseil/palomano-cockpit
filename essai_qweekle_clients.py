#!/usr/bin/env python3
"""Essai en lecture seule : retrouver les factures écoles/centres dans les ventes Qweekle.
N'affiche QUE des formes (chiffres → 9), des noms de champs et des nombres : aucune valeur."""
import re
from collections import Counter
import sync_commandes as sc


def forme(s):
    return re.sub(r"[A-Za-z]", "A", re.sub(r"\d", "9", s or ""))


def digits(s):
    return re.sub(r"\D", "", s or "")


q = sc.Qweekle()
q.login()
suivi = {digits(x["numero"]) for x in sc.sb("factures_groupes?select=numero", prefer="")}
for prm in [[], [("filter[deferred]", "true")], [("filter[has_invoice]", "true")], [("filter[invoiced]", "true")]]:
    try:
        r = q.api("/api/sellings/sales", prm + [("page", 1)])
        d = r.get("data") or []
        print(prm, "->", len(d), "avec facture:", sum(1 for s in d if s.get("invoice")), "différées:", sum(1 for s in d if s.get("deferred")),
              "meta:", r.get("metadata"))
    except Exception as e:
        print(prm, "->", e)
found, inv_keys, formes, n = set(), None, Counter(), 0
for page in range(1, 120):
    d = q.api("/api/sellings/sales", [("page", page)]).get("data") or []
    n += len(d)
    for s in d:
        cand = [str(s.get("number") or "")]
        inv = s.get("invoice")
        if isinstance(inv, dict):
            inv_keys = inv_keys or sorted(inv.keys())
            cand += [str(v) for k, v in inv.items() if isinstance(v, (str, int)) and re.search(r"num|ref|code", k)]
        for c in cand:
            formes[forme(c)] += 1
            if digits(c) in suivi:
                found.add(digits(c))
    if len(d) < 30:
        break
print("ventes lues:", n, "| champs facture:", inv_keys)
print("formes des n° de vente/facture:", formes.most_common(6))
print("n° du suivi retrouvés dans Qweekle:", len(found), "/", len(suivi))
