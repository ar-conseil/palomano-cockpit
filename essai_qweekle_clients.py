#!/usr/bin/env python3
"""Essai en lecture seule : rattachement des organismes facturés aux fiches clients Qweekle.
N'affiche QUE des noms de champs, des codes HTTP et des nombres (journaux publics) : aucune valeur."""
import re
import unicodedata
import sync_commandes as sc


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


q = sc.Qweekle()
q.login()
clients = []
for page in range(1, 400):
    r = q.api("/api/clients", [("page", page)])
    d = r.get("data") or []
    clients += d
    if len(d) < 50:
        break
print("fiches clients:", len(clients))
types = {}
for c in clients:
    types[c.get("type")] = types.get(c.get("type"), 0) + 1
print("types:", types)
print("avec société:", sum(1 for c in clients if c.get("society")), "| avec e-mail:", sum(1 for c in clients if c.get("email")),
      "| avec tél:", sum(1 for c in clients if c.get("phone")), "| avec adresse:", sum(1 for c in clients if c.get("address")),
      "| avec ville:", sum(1 for c in clients if c.get("city")))
for p, prm in [("/api/clients", [("filter[search]", "ecole")]), ("/api/clients", [("search", "ecole")]),
               ("/api/clients", [("filter[type]", "company")]), ("/api/clients", [("q", "ecole")])]:
    try:
        r = q.api(p, prm + [("page", 1)])
        print(p, prm[0][0], "->", len(r.get("data") or []))
    except Exception as e:
        print(p, prm[0][0], "->", e)
for p in ["/api/sellings/sales", "/api/sales", "/api/sellings/credit-notes", "/api/accounting/invoices",
          "/api/sellings/orders/invoices", "/api/documents", "/api/sellings/documents"]:
    try:
        r = q.api(p, [("page", 1)])
        d = r.get("data") if isinstance(r, dict) else None
        print(p, "OK", list(r.keys()) if isinstance(r, dict) else "-", len(d) if isinstance(d, list) else "-")
        if isinstance(d, list) and d:
            print("   champs:", sorted(d[0].keys()))
            nums = [str(x.get("number") or x.get("invoice_number") or "") for x in d]
            print("   numéros au format AAAAMMJJ-NNNNNN:", sum(1 for n in nums if re.fullmatch(r"\d{8}-\d{6}", n)))
    except Exception as e:
        print(p, "->", e)
# Organismes du suivi de facturation (Supabase) : combien retrouvés dans Qweekle ?
try:
    rows = sc.sb("factures_groupes?select=organisme,numero", prefer="")
    orgs = {r["organisme"] for r in rows if r.get("organisme")}
    idx = {}
    for c in clients:
        for k in {norm(c.get("society")), norm(" ".join(x for x in (c.get("firstname"), c.get("lastname")) if x)),
                  norm(c.get("lastname"))}:
            if k:
                idx.setdefault(k, []).append(c)
    exact = sum(1 for o in orgs if len(idx.get(norm(o), [])) == 1)
    multi = sum(1 for o in orgs if len(idx.get(norm(o), [])) > 1)
    print("organismes facturés:", len(orgs), "| retrouvés (nom identique, 1 fiche):", exact, "| plusieurs fiches:", multi)
    nums = [r["numero"] for r in rows]
    print("n° de facture au format AAAAMMJJ-NNNNNN:", sum(1 for n in nums if re.fullmatch(r"\d{8}-\d{6}", n or "")), "/", len(nums))
except Exception as e:
    print("Supabase ->", e)
