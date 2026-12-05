#!/usr/bin/env python3
"""Essai en lecture seule : repère où le back-office Qweekle range les coordonnées des clients.
N'affiche QUE des noms de champs, des codes HTTP et des nombres (journaux publics) : aucune valeur."""
import datetime as dt
import sync_commandes as sc


def keys(o, depth=0):
    if isinstance(o, dict):
        return {k: (keys(v, depth + 1) if depth < 2 and isinstance(v, (dict, list)) else type(v).__name__) for k, v in o.items()}
    if isinstance(o, list):
        return [keys(o[0], depth + 1)] if o else []
    return type(o).__name__


q = sc.Qweekle()
q.login()
print("connexion OK")
for p in ["/api/clients", "/api/customers", "/api/contacts", "/api/crm/clients", "/api/sellings/clients",
          "/api/sellings/invoices", "/api/invoices", "/api/sellings/orders", "/api/companies", "/api/groups"]:
    try:
        r = q.api(p, [("page", 1)])
        d = r.get("data") if isinstance(r, dict) else r
        print(p, "OK", "clés:", list(r.keys()) if isinstance(r, dict) else type(r).__name__,
              "| nb:", len(d) if isinstance(d, list) else "-", "| meta:", (r.get("metadata") if isinstance(r, dict) else None))
        if isinstance(d, list) and d:
            print("   champs d'une ligne:", keys(d[0]))
    except Exception as e:
        print(p, "->", e)
today = dt.date.today()
acts = {}
first_client = None
for page in range(1, 40):
    r = q.api("/api/bookings", [("page", page), ("filter[activated]", "true"),
                                ("filter[agenda.starts_between]", f"{today - dt.timedelta(days=200):%Y-%m-%d}T00:00:00"),
                                ("filter[agenda.starts_between]", f"{today:%Y-%m-%d}T23:59:59")])
    rows = r.get("data") or []
    for b in rows:
        for a in (b.get("activities") or [b.get("activity")] if (b.get("activities") or b.get("activity")) else []):
            lab = (a or {}).get("label") if isinstance(a, dict) else str(a)
            acts[lab] = acts.get(lab, 0) + 1
        if first_client is None and b.get("client"):
            first_client = b
    if len(rows) < 30:
        break
print("activités (200 derniers jours):", acts)
if first_client:
    print("champs d'une réservation:", keys(first_client))
    oid = first_client.get("order_id") or (first_client.get("order") or {}).get("id")
    if oid:
        o = q.order(oid)
        print("champs d'une commande:", keys(o))
