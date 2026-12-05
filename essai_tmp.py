import sync_commandes as sc
q = sc.Qweekle(); q.login()
for t in ["collectivite-alsh", "ecole-enseignement"]:
    tot, bons, pages = 0, 0, 0
    for p in range(1, 30):
        d = q.api("/api/clients", [("filter[type]", t), ("page", p)]).get("data") or []
        tot += len(d); bons += sum(1 for c in d if c.get("type") == t); pages = p
        if len(d) < 50:
            break
    print("type", t, "pages", pages, "lignes", tot, "du bon type", bons)
d = q.api("/api/clients", [("page", 1)]).get("data") or []
cid = d[0]["id"]
try:
    r = q.api(f"/api/clients/{cid}")
    print("fiche seule:", list(r.keys())[:10] if isinstance(r, dict) else type(r).__name__)
except Exception as e:
    print("fiche seule ->", e)
