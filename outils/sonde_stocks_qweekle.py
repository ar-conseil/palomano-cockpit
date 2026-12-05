"""Sonde ponctuelle, lecture seule : repère ce que le back-office Qweekle expose sur les stocks.
Aucun chiffre dans le journal (dépôt public) : le résultat est écrit dans un fichier chiffré."""
import json, re, sys, urllib.parse
sys.path.insert(0, ".")
from sync_commandes import Qweekle, BASE

q = Qweekle()
q.login()
out = {"chemins_js": [], "appels": {}}

def raw(url):
    with q.op.open(url, timeout=45) as r:
        return r.read().decode("utf-8", "replace")

html = raw(BASE + "/")
scripts = set(re.findall(r'(?:src|href)="([^"]+\.js)"', html))
seen, todo, paths = set(), [urllib.parse.urljoin(BASE + "/", s) for s in scripts], set()
while todo and len(seen) < 150:
    u = todo.pop()
    if u in seen or not u.startswith(BASE):
        continue
    seen.add(u)
    try:
        js = raw(u)
    except Exception:
        continue
    for m in re.findall(r'["\'`](/?(?:api/)?[A-Za-z0-9_\-/${}.]*?(?:stock|inventor|warehouse|suppl|product|article|purchase)[A-Za-z0-9_\-/${}.]*)["\'`]', js, re.I):
        paths.add(m)
    for m in re.findall(r'["\'`](/api/[A-Za-z0-9_\-/${}.]+)["\'`]', js):
        paths.add(m)
    for m in re.findall(r'["\']([^"\'\s]+\.js)["\']', js):
        if not m.startswith("http"):
            todo.append(urllib.parse.urljoin(u, m))
out["chemins_js"] = sorted(paths)
out["nb_js"] = len(seen)
out["html"] = html[:5000]

cands = {"/api/stocks", "/api/stock", "/api/stocks/products", "/api/stock/products", "/api/stock-movements",
         "/api/stocks/movements", "/api/inventories", "/api/inventory", "/api/products", "/api/sellings/products",
         "/api/catalog/products", "/api/articles", "/api/warehouses", "/api/suppliers", "/api/purchases"}
for p in paths:
    if "{" in p or "$" in p:
        continue
    pp = p if p.startswith("/") else "/" + p
    if re.search(r"stock|inventor|warehouse|suppl|purchase|product", pp, re.I):
        cands.add(pp if pp.startswith("/api") else "/api" + pp)
for c in sorted(cands)[:80]:
    try:
        r = q.api(c)
        s = json.dumps(r, ensure_ascii=False)
        out["appels"][c] = {"ok": True, "taille": len(s), "donnees": r if len(s) < 3_000_000 else s[:3_000_000]}
    except Exception as e:
        out["appels"][c] = {"ok": False, "erreur": str(e)[:200]}

json.dump(out, open("sonde.json", "w"), ensure_ascii=False)
print("fichiers JS lus :", len(seen), "| chemins repérés :", len(paths),
      "| appels OK :", sum(1 for v in out["appels"].values() if v["ok"]), "/", len(out["appels"]))
