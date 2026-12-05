#!/usr/bin/env python3
"""Essai en lecture seule : retrouver une facture Qweekle par son n°. Nombres seulement."""
import re
import sync_commandes as sc


def digits(s):
    return re.sub(r"\D", "", s or "")


q = sc.Qweekle()
q.login()
rows = sc.sb("factures_groupes?select=numero,date_facture&order=date_facture.desc", prefer="")
ex = next(x for x in rows if len(digits(x["numero"])) == 14)
num, d = digits(ex["numero"]), ex["date_facture"]
fmt = f"{num[:8]}-{num[8:]}"
tests = [("search", fmt), ("search", num), ("filter[search]", fmt), ("q", fmt), ("filter[number]", fmt), ("filter[invoice.number]", fmt),
         ("filter[created_between]", f"{d}T00:00:00"), ("filter[created_at_between]", f"{d}T00:00:00"),
         ("filter[date_between]", f"{d}T00:00:00"), ("filter[created_at]", d), ("date_start", d)]
base = len(q.api("/api/sellings/sales", [("page", 1)]).get("data") or [])
for k, v in tests:
    try:
        dd = q.api("/api/sellings/sales", [(k, v), ("page", 1)]).get("data") or []
        hit = sum(1 for s in dd if isinstance(s.get("invoice"), dict) and digits(s["invoice"].get("number")).endswith(num))
        print(k, "->", len(dd), "lignes, dont la facture cherchée:", hit)
    except Exception as e:
        print(k, "->", e)
for p in ["/api/sellings/invoices/search", "/api/sellings/sales/invoices", "/api/invoicing/invoices", "/api/sellings/invoice"]:
    try:
        r = q.api(p, [("page", 1)])
        print(p, "OK", list(r.keys()) if isinstance(r, dict) else "-")
    except Exception as e:
        print(p, "->", e)
