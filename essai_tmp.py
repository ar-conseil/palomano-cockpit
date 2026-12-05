import re, sync_commandes as sc
q = sc.Qweekle(); q.login()
for prm in [[], [("sort", "-created_at")], [("sort", "created_at")], [("order", "desc")], [("sort", "-id")]]:
    try:
        d = q.api("/api/sellings/sales", prm + [("page", 1)]).get("data") or []
        ds = sorted(s["created_at"][:10] for s in d if s.get("created_at"))
        print("ventes", prm, len(d), ds[0] if ds else "", ds[-1] if ds else "")
    except Exception as e:
        print("ventes", prm, e)
rows = sc.sb("factures_groupes?select=organisme", prefer="")
mots = [w for w in re.findall(r"[A-Za-zÀ-ÿ]{6,}", " ".join(r["organisme"] for r in rows))][:3]
for w in mots:
    for k in ["search", "q", "filter[q]", "filter[name]", "filter[society]", "filter[lastname]"]:
        try:
            d = q.api("/api/clients", [(k, w), ("page", 1)]).get("data") or []
            ok = sum(1 for c in d if w.lower() in " ".join(str(c.get(x) or "") for x in ("society", "firstname", "lastname", "email")).lower())
            print("clients", k, "->", len(d), "dont contenant le mot:", ok)
        except Exception as e:
            print("clients", k, e)
    break
r = q.api("/api/clients", [("page", 1)])
print("meta clients:", r.get("metadata"))
for k in ["per_page", "perPage", "limit"]:
    print(k, len(q.api("/api/clients", [("page", 1), (k, 500)]).get("data") or []))
